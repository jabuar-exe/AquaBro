# Kalman Fusion Prototype — Review Notes

Status: **prototype + shadow mode, on branch `research/ekf-fusion`.** The engine
still makes every control decision with `telemetry.verify` — the filter runs
alongside it for **logging only** (shadow mode, wired). No control behaviour has
changed. Replacing the heuristic remains a high-scrutiny fusion change needing
sign-off (rulebook).

- Filter: `backend/app/agents/fusion.py` (pure Python, no new deps)
- Shadow wiring: `engine._run_shadow_fusion` (read-only), logged to the
  `aquabro.fusion.shadow` logger + a best-effort `fusion_shadow_logs` row
- Toggle: `FUSION_SHADOW_ENABLED` (default on)
- Tests: `backend/tests/test_fusion.py`, `backend/tests/test_fusion_shadow.py`
- Head-to-head harness: `python -m tools.compare_fusion` (from `backend/`)

## What it is (and isn't)

A bank of scalar Kalman filters (DO, pH, temp), each a random-walk model. It
gates each reading by *normalized innovation squared* (how many σ off the
prediction it is), and on a detected regime change re-acquires with inflated
covariance so the estimate jumps. It is the **linear** KF, not the full
GPR+Extended-KF of the reference paper — the measurement model here is identity,
so the nonlinear/bias machinery buys nothing yet. That's the honest next step,
not this prototype.

## Head-to-head results (from the harness)

| Scenario | Heuristic | Filter | Verdict |
|---|---|---|---|
| Steady healthy | no fault, DO passthrough | no fault, est≈raw, **conf 0.97** | tie + confidence |
| Single-tick dropout (DO→0.2) | fault, holds 6.50 | fault, holds 6.50, **conf dips 0.90** | tie + confidence |
| Fast crash + vision (DO→1.0) | confirms hypoxia, DO=1.0 | confirms hypoxia, re-acquires to 1.01 | tie |
| **Sustained decline, NO vision (DO→1.2)** | **trusts 1.2 immediately, no fault** | **cautious 2 ticks (fault, holds), then tracks** | **trade-off** |
| Slow drift / fouling (0.1/tick) | passes raw through | tracks (est≈raw) | neither flags drift |

## Where the filter is strictly better

1. **Every reading carries a confidence** (0..1 from the variance). The
   heuristic emits only a value. This is the versionable score the
   data-architecture moat is built to capture — the filter produces it for free.
2. **Drift-aware "last-known-good".** On a rejected fault the held estimate is
   the filter's drift-tracking prediction, not a frozen sample, and its
   confidence visibly decays while blind (0.97 → 0.90 → 0.86 in the harness).
3. **A real decline the camera is slow to confirm still gets through.** Pure
   last-known-good substitutes forever once `DO ≤ 0.5`; the filter accepts a
   persisted low reading as a regime change (scenario 4, tick 6).

## Where it costs something (the honest trade-off)

- **Scenario 4 latency.** For a *fast* real drop with no vision, the filter is
  cautious for `_PERSISTENCE_TICKS` (≈2 ticks / ~4 s) before tracking, where
  the heuristic trusts the reading instantly. Given the ~180 s hypoxia
  mortality window and that vision usually corroborates within it, this is a
  safe trade for rejecting transient spikes — but it *is* a behaviour change,
  and the persistence window is a tuning knob to review.
- **More tunables** (process/measurement σ per channel, NIS gate, persistence,
  reacquire variance). More expressive, but more to calibrate — and calibration
  should come from real probe data, not the demo.

## Known limitation / next step

Neither path flags **slow fouling drift** (scenario 5): the filter tracks it so
smoothly that innovations stay small. Detecting a fouling probe needs a
*residual-sign / bias accumulator* (sustained one-directional innovation), which
this prototype doesn't have yet. That, plus the GPR bias model, is the bridge
from this linear prototype to the reference EKF.

## Integration decision

Options, in increasing scope:
1. **Shadow mode — DONE (this branch).** The fuser runs alongside
   `telemetry.verify` every tick; both verdicts + confidence are logged to
   `aquabro.fusion.shadow` and persisted best-effort to `fusion_shadow_logs`.
   Reversible via `FUSION_SHADOW_ENABLED`. Changes no control behaviour; starts
   the lineage dataset. Disagreement rows are logged at WARNING to stand out.
2. **Confidence-only** — keep the heuristic's decisions, but surface the
   filter's confidence in the UI/state. Additive schema change. *Needs sign-off.*
3. **Replace** — the fuser drives the sensor-fault / hypoxia decision. Highest
   scrutiny; do the drift detector and real-probe calibration first.
   *Needs sign-off.*

After shadow mode has run against real (or realistic) data for a while, review
the `fusion_shadow_logs` — especially `agree = false` rows — to decide whether
#2/#3 are justified. Don't promote on synthetic-demo data alone.
