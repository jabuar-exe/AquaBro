"""Shadow-mode wiring: the fuser runs alongside the heuristic and produces a
comparison record, without touching any control state."""
import contextlib
from datetime import datetime, timezone

from app.causal.fsm import FSMState
from app.engine import Engine
from app.schemas import AmbientContext, HardwareState, Telemetry
from app.sse import SSEBus


class _FakeVision:
    def __init__(self):
        self.assessment = None

    def set_stress(self, on):
        pass


class _FakeWeather:
    async def get_ambient(self):
        return AmbientContext()


class _FakeTelegram:
    async def send(self, text):
        pass


@contextlib.asynccontextmanager
async def _no_session():
    raise RuntimeError("db unavailable in test")
    yield  # pragma: no cover


def _engine():
    return Engine(bus=SSEBus(), vision=_FakeVision(), session_factory=_no_session,
                  weather=_FakeWeather(), telegram=_FakeTelegram())


def _raw(do):
    return Telemetry(timestamp=datetime.now(timezone.utc), do_level=do, ph_level=7.2, temp_c=28.4)


def test_shadow_record_is_well_formed_and_agrees_on_healthy():
    eng = _engine()
    eng._run_shadow_fusion(_raw(6.5), None, heuristic_fault=False, heuristic_hypoxia=False)
    row = eng._run_shadow_fusion(_raw(6.5), None, heuristic_fault=False, heuristic_hypoxia=False)
    assert set(row) == {
        "tank_id", "raw_do", "heuristic_do", "heuristic_fault", "heuristic_hypoxia",
        "fusion_do", "fusion_conf", "fusion_fault", "fusion_hypoxia", "fusion_nis", "agree",
    }
    assert row["agree"] is True
    assert 0.0 <= row["fusion_conf"] <= 1.0


def test_shadow_run_does_not_touch_control_state():
    eng = _engine()
    # Snapshot control-relevant state.
    assert eng.fsm is FSMState.NORMAL
    assert eng.hardware == HardwareState()
    assert len(eng.nh3_history) == 0

    # Running the shadow fuser must not mutate any of it.
    for do in (6.5, 6.4, 0.2, 6.5):
        eng._run_shadow_fusion(_raw(do), None, heuristic_fault=False, heuristic_hypoxia=False)

    assert eng.fsm is FSMState.NORMAL
    assert eng.hardware == HardwareState()
    assert len(eng.nh3_history) == 0
    # But the fuser itself did advance (proving it actually ran).
    assert eng.fuser.do.initialized is True
