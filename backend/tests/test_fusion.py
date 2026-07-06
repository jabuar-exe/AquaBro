"""Kalman fusion prototype vs. the last-known-good heuristic.

These tests exercise the discriminations the step-function heuristic in
telemetry.verify cannot make, and pin the behaviour so it can be reviewed
against the current logic before any integration decision.
"""
from datetime import datetime, timezone

from app.agents import telemetry
from app.agents.fusion import SensorFuser
from app.schemas import Telemetry, VisionAssessment


def _tel(do, ph=7.2, temp=28.4):
    return Telemetry(timestamp=datetime.now(timezone.utc), do_level=do, ph_level=ph, temp_c=temp)


_CALM = VisionAssessment(activity_index=0.45, lethargy=False, surface_piping=False,
                         fish_count=24, mean_depth_norm=0.55)
_LETHARGIC = VisionAssessment(activity_index=0.04, lethargy=True, surface_piping=True,
                              fish_count=24, mean_depth_norm=0.12)


def _warm(fuser: SensorFuser, n=6, do=6.5):
    """Seed + settle the filters at a healthy baseline."""
    for _ in range(n):
        fuser.fuse(_tel(do), _CALM)


# ── the fault case both agree on ─────────────────────────────────────
def test_single_tick_dropout_flagged_and_estimate_held():
    fuser = SensorFuser()
    _warm(fuser)
    r = fuser.fuse(_tel(0.2), _CALM)  # probe shorts to ~0, pH fine, fish calm
    assert r.sensor_fault is True
    # Estimate is *held* near the last good value, not dragged to 0.2.
    assert r.do_estimate > 5.0
    # And the heuristic agrees on this obvious case.
    v = telemetry.verify(_tel(0.2), _tel(6.5), _CALM)
    assert v.sensor_fault is True


def test_confidence_decays_while_blind():
    fuser = SensorFuser()
    _warm(fuser)
    c0 = fuser.do.confidence
    # Two rejected outlier ticks in a row (still under the persistence gate).
    fuser.fuse(_tel(0.2), _CALM)
    c1 = fuser.do.confidence
    fuser.fuse(_tel(0.2), _CALM)
    c2 = fuser.do.confidence
    # Coasting on prediction only ⇒ variance grows ⇒ confidence falls.
    assert c0 > c1 > c2


# ── discriminations the heuristic can't make ─────────────────────────
def test_corroborated_crash_accepted_immediately():
    fuser = SensorFuser()
    _warm(fuser)
    r = fuser.fuse(_tel(1.0), _LETHARGIC)  # big drop, but vision corroborates
    assert r.sensor_fault is False
    assert r.hypoxia_confirmed is True
    assert r.do_estimate < 3.0  # filter follows the real event


def test_sustained_decline_accepted_after_persistence():
    """A real crash the camera is slow to confirm: pure last-known-good would
    reject it forever; the filter accepts it once it persists."""
    fuser = SensorFuser()
    _warm(fuser)
    faults = []
    for _ in range(8):
        r = fuser.fuse(_tel(1.2), _CALM)  # low DO, no lethargy, held steady
        faults.append(r.sensor_fault)
    # Cautious at first (treated as a possible glitch)...
    assert faults[0] is True
    # ...but it stops being called a fault and the estimate converges down.
    assert faults[-1] is False
    assert fuser.do.x < 2.0


def test_slow_drift_tracked_without_false_fault():
    """A fouling probe drifting 0.1 mg/L/tick: never a hard fault, estimate
    follows. The step-function heuristic has no notion of drift at all."""
    fuser = SensorFuser()
    _warm(fuser)
    do = 6.5
    last = None
    for _ in range(20):
        do -= 0.1
        last = fuser.fuse(_tel(do), _CALM)
    assert last.sensor_fault is False
    assert abs(last.do_estimate - do) < 0.4  # tracks the true (drifted) value


def test_healthy_readings_pass_through_with_high_confidence():
    fuser = SensorFuser()
    _warm(fuser)
    r = fuser.fuse(_tel(6.5), _CALM)
    assert r.sensor_fault is False
    assert r.hypoxia_confirmed is False
    assert r.do_confidence > 0.7
    assert abs(r.do_estimate - 6.5) < 0.2
