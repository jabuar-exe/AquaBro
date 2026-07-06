"""Side-by-side: last-known-good heuristic (telemetry.verify) vs. the Kalman
fusion prototype (SensorFuser.fuse), on identical signals.

Run:  python -m tools.compare_fusion   (from backend/, with app on the path)

Prints, per tick: raw DO, then each path's fault flag / verified-or-estimated
DO / confirmed-hypoxia — plus the filter's confidence, which the heuristic has
no equivalent of. This is a review aid, not a test.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.agents import telemetry
from app.agents.fusion import SensorFuser
from app.schemas import Telemetry, VisionAssessment

CALM = VisionAssessment(activity_index=0.45, lethargy=False, surface_piping=False,
                        fish_count=24, mean_depth_norm=0.55)
LETHARGIC = VisionAssessment(activity_index=0.04, lethargy=True, surface_piping=True,
                             fish_count=24, mean_depth_norm=0.12)


def _t(do, ph=7.2, temp=28.4):
    return Telemetry(timestamp=datetime.now(timezone.utc), do_level=do, ph_level=ph, temp_c=temp)


def run(title, samples):
    """samples: list of (do, vision) pairs."""
    print(f"\n=== {title} ===")
    print(f"{'tick':>4} {'rawDO':>6} | {'HEURISTIC fault/verifiedDO/hyp':>34} | "
          f"{'FUSION fault/estDO/conf/hyp':>34}")
    fuser = SensorFuser()
    prev = None
    for i, (do, vis) in enumerate(samples):
        raw = _t(do)
        v = telemetry.verify(raw, prev, vis)
        f = fuser.fuse(raw, vis)
        prev = v.telemetry
        h = f"{str(v.sensor_fault):5} {v.telemetry.do_level:5.2f}  hyp={int(v.hypoxia_confirmed)}"
        g = (f"{str(f.sensor_fault):5} {f.do_estimate:5.2f} c={f.do_confidence:.2f} "
             f"hyp={int(f.hypoxia_confirmed)}")
        print(f"{i:>4} {do:6.2f} | {h:>34} | {g:>34}")


if __name__ == "__main__":
    run("1. steady healthy", [(6.5, CALM)] * 5)

    run("2. single-tick electrical dropout, then recovers",
        [(6.5, CALM)] * 4 + [(0.2, CALM)] + [(6.5, CALM)] * 3)

    run("3. fast real crash, vision corroborates",
        [(6.5, CALM)] * 4 + [(1.0, LETHARGIC)] * 4)

    run("4. sustained real decline, NO vision confirmation",
        [(6.5, CALM)] * 4 + [(1.2, CALM)] * 6)

    run("5. slow probe drift / fouling (0.1 mg/L per tick)",
        [(6.5, CALM)] * 4 + [(6.5 - 0.1 * k, CALM) for k in range(1, 16)])
