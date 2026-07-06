"""Kalman sensor-fusion prototype — a drift-aware alternative to the
last-known-good substitution in ``telemetry.verify``.

WHAT THIS IS
------------
A bank of scalar Kalman filters (one per probe: DO, pH, temp), each modelling
its parameter as a slowly-drifting random walk. Every tick the filter predicts,
then compares the new reading against its prediction via the *normalized
innovation squared* (NIS) — a Mahalanobis distance that says "how many sigma is
this reading from what I expected?". That single number, plus vision
corroboration, drives a richer fault decision than a fixed threshold, and the
filter's variance becomes a per-reading **confidence score** (the versionable
asset the data-architecture doc is built around).

This is deliberately the *linear* KF, not the full GPR+EKF of the reference
paper (see RESEARCH_ROADMAP.md). The measurement model here is identity (each
probe measures its own state directly), so the nonlinear/bias-model machinery
buys nothing yet; the innovation-gated fault logic is the part worth prototyping
first. Pure Python, no numpy — same lean, auditable footprint as the rest of
the reasoning core.

WHY IT'S BETTER THAN THE STEP-FUNCTION HEURISTIC
------------------------------------------------
``telemetry.verify`` classifies a DO crash with a fixed floor: ``DO ≤ 0.5`` +
stable pH + no lethargy ⇒ fault, substitute the last-known-good value. That
works, but:

  * "last-known-good" is a step function — it ignores slow drift, so a probe
    that has fouled 0.3 mg/L over a week is still trusted at full weight until
    it falls off a cliff.
  * it can only tell an electrical dropout from a real crash via the vision
    gate; it has no *temporal-dynamics* discriminator. A sudden dropout and a
    genuine decline both just look like "DO is low".

The filter adds that discriminator. An electrical dropout is a single enormous
innovation with no corroboration → rejected, estimate held (and its confidence
visibly decays while blind). A genuine crash is either corroborated by vision
(accepted immediately) or *persists* across ticks as a stable new level
(accepted as a regime change) — which pure last-known-good would suppress
forever. And every reading now carries a confidence, not just a value.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..schemas import Telemetry, VisionAssessment
from .telemetry import DO_FAULT_FLOOR, DO_HYPOXIA_CRITICAL

# ── Filter tuning (per channel) ──────────────────────────────────────
# process_std: how much the true value can drift per tick (random-walk sigma).
# meas_std:    probe measurement noise (optical DO ≈ 0.05 mg/L; pH/temp tighter).
# reject_nis:  chi-square gate — NIS above this (~3σ for 1 dof ≈ 9) is an outlier.
# std_max:     std at which confidence hits 0 (the "flying blind" scale).
_DO_PROCESS_STD = 0.15
_DO_MEAS_STD = 0.05
_PH_PROCESS_STD = 0.04
_PH_MEAS_STD = 0.02
_TEMP_PROCESS_STD = 0.05
_TEMP_MEAS_STD = 0.05
_REJECT_NIS = 9.0
# A rejected reading that keeps showing up is a real regime change, not a
# glitch: accept it after this many consecutive corroborating ticks so a true
# crash the camera is slow to confirm still gets through (pure LKG never would).
_PERSISTENCE_TICKS = 3
# When a large innovation is judged *real* (vision-corroborated or persisted),
# the steady-state gain is far too small to move the estimate. Reset the channel
# variance to this before folding the reading in, so the filter re-acquires the
# new regime in one step instead of crawling — standard adaptive-KF behaviour on
# a detected change.
_REACQUIRE_VAR = 1.0


@dataclass(slots=True)
class KalmanChannel:
    """Scalar Kalman filter over a random-walk state (x, variance P)."""

    process_var: float
    meas_var: float
    std_max: float
    x: float = 0.0
    P: float = 1.0
    initialized: bool = False

    def seed(self, z: float) -> None:
        self.x, self.P, self.initialized = z, self.meas_var, True

    def predict(self) -> None:
        # Random walk: state unchanged, uncertainty grows by process noise.
        self.P += self.process_var

    def innovation(self, z: float) -> tuple[float, float]:
        """Return (innovation, NIS) for a candidate measurement without
        committing the update. NIS = y² / S is the Mahalanobis distance."""
        y = z - self.x
        S = self.P + self.meas_var
        return y, (y * y / S if S > 0 else 0.0)

    def update(self, z: float) -> None:
        """Fold an accepted measurement into the estimate."""
        S = self.P + self.meas_var
        K = self.P / S if S > 0 else 0.0
        self.x += K * (z - self.x)
        self.P = (1.0 - K) * self.P

    @property
    def std(self) -> float:
        return math.sqrt(max(0.0, self.P))

    @property
    def confidence(self) -> float:
        """0..1 — 1 when the estimate is tight, decaying to 0 as variance grows
        (e.g. while a fault forces the filter to coast on prediction only)."""
        return max(0.0, min(1.0, 1.0 - self.std / self.std_max))


@dataclass(slots=True)
class FusionResult:
    """Mirror of telemetry.VerificationResult so the two are drop-in
    comparable, plus the confidence/estimate diagnostics the heuristic lacks."""

    telemetry: Telemetry           # verified stream (DO = filter estimate)
    sensor_fault: bool
    hypoxia_confirmed: bool
    do_estimate: float
    do_confidence: float           # 0..1 — the versionable score
    do_nis: float                  # how many sigma² the DO reading was off
    notes: list[str] = field(default_factory=list)


class SensorFuser:
    """Stateful fusion across ticks. Owns the per-channel filters and the
    persistence counter that lets a sustained real change override the
    fault gate. One instance per tank."""

    def __init__(self) -> None:
        self.do = KalmanChannel(_DO_PROCESS_STD**2, _DO_MEAS_STD**2, std_max=1.5)
        self.ph = KalmanChannel(_PH_PROCESS_STD**2, _PH_MEAS_STD**2, std_max=0.5)
        self.temp = KalmanChannel(_TEMP_PROCESS_STD**2, _TEMP_MEAS_STD**2, std_max=1.5)
        self._do_suspect_streak = 0

    def fuse(self, raw: Telemetry, vision: VisionAssessment | None) -> FusionResult:
        notes: list[str] = []
        lethargic = bool(vision and (vision.lethargy or vision.surface_piping))

        # First reading seeds the filters — nothing to compare against yet.
        if not self.do.initialized:
            self.do.seed(raw.do_level)
            self.ph.seed(raw.ph_level)
            self.temp.seed(raw.temp_c)
            return FusionResult(
                telemetry=raw, sensor_fault=False, hypoxia_confirmed=False,
                do_estimate=raw.do_level, do_confidence=self.do.confidence,
                do_nis=0.0, notes=["[FUSION] filters seeded on first sample."],
            )

        # Predict all channels forward, then score the DO reading.
        self.do.predict(); self.ph.predict(); self.temp.predict()
        _, do_nis = self.do.innovation(raw.do_level)
        ph_y, ph_nis = self.ph.innovation(raw.ph_level)
        do_outlier = do_nis > _REJECT_NIS
        ph_stable = ph_nis <= _REJECT_NIS  # pH didn't co-move ⇒ isolated DO event

        sensor_fault = False
        if not do_outlier:
            # In-family reading: accept and track. Reset suspicion.
            self.do.update(raw.do_level)
            self._do_suspect_streak = 0
        elif lethargic:
            # Big DO drop the camera corroborates → real event; re-acquire so
            # the estimate jumps to it rather than crawling at steady-state gain.
            self.do.P = _REACQUIRE_VAR
            self.do.update(raw.do_level)
            self._do_suspect_streak = 0
            notes.append(
                f"[FUSION] DO reading {raw.do_level:.2f} is {math.sqrt(do_nis):.1f}σ "
                f"off but vision corroborates → accepted as real."
            )
        else:
            # Outlier with no corroboration. Isolated + pH stable = the classic
            # electrical short-circuit signature → reject, coast on the estimate.
            self._do_suspect_streak += 1
            if self._do_suspect_streak >= _PERSISTENCE_TICKS:
                # ...but it keeps happening at a consistent level → regime change.
                self.do.P = _REACQUIRE_VAR
                self.do.update(raw.do_level)
                self._do_suspect_streak = 0
                notes.append(
                    f"[FUSION] DO {raw.do_level:.2f} persisted {_PERSISTENCE_TICKS} "
                    f"ticks → accepted as real decline (not a glitch)."
                )
            else:
                sensor_fault = ph_stable
                notes.append(
                    f"[FUSION] DO {raw.do_level:.2f} is {math.sqrt(do_nis):.1f}σ off, "
                    f"pH {'stable' if ph_stable else 'co-moving'}, no lethargy → "
                    f"{'SENSOR FAULT, holding' if ph_stable else 'suspect,'} "
                    f"estimate {self.do.x:.2f} (conf {self.do.confidence:.2f})."
                )

        # pH / temp: fold in for drift+confidence diagnostics, but pass the
        # *measured* values through to downstream chemistry — a real operator
        # pH excursion must not be smoothed away (that's a control input, not a
        # fault). Only DO is fault-substituted here.
        if ph_nis <= _REJECT_NIS:
            self.ph.update(raw.ph_level)
        if self.temp.innovation(raw.temp_c)[1] <= _REJECT_NIS:
            self.temp.update(raw.temp_c)

        do_est = self.do.x
        hypoxia_confirmed = do_est <= DO_HYPOXIA_CRITICAL and lethargic

        verified = raw.model_copy(update={"do_level": do_est}) \
            if abs(do_est - raw.do_level) > 1e-9 else raw
        return FusionResult(
            telemetry=verified,
            sensor_fault=sensor_fault,
            hypoxia_confirmed=hypoxia_confirmed,
            do_estimate=do_est,
            do_confidence=self.do.confidence,
            do_nis=do_nis,
            notes=notes,
        )
