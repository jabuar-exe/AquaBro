"""Engine orchestration tests — the stateful tick loop.

Unlike the pure-function agent tests, these exercise ``Engine._tick`` for its
side effects: state mutation under concurrency and the energy meter. The tick
loop is where the loop-vs-nudge race and the energy over-count lived.
"""
import asyncio
import contextlib

from app.engine import Engine
from app.schemas import AmbientContext
from app.sse import SSEBus


class _FakeVision:
    """Stands in for VisionRuntime — the engine only reads .assessment and
    calls .set_stress()."""

    def __init__(self) -> None:
        self.assessment = None

    def set_stress(self, on: bool) -> None:  # noqa: D401 - stub
        pass


class _FakeWeather:
    async def get_ambient(self) -> AmbientContext:
        return AmbientContext()


class _FakeTelegram:
    async def send(self, text: str) -> None:
        pass


@contextlib.asynccontextmanager
async def _no_session():
    # Persistence is best-effort; the engine swallows DB errors. This no-op
    # session keeps _persist a clean no-write instead of exercising asyncpg.
    raise RuntimeError("db unavailable in test")
    yield  # pragma: no cover


def _make_engine() -> Engine:
    return Engine(
        bus=SSEBus(),
        vision=_FakeVision(),
        session_factory=_no_session,
        weather=_FakeWeather(),
        telegram=_FakeTelegram(),
    )


def test_concurrent_nudges_do_not_corrupt_state():
    """Fire many nudges concurrently (as overlapping API calls would). The
    tick lock must serialize them so each runs exactly one full tick: the NH3
    history gains exactly one entry per nudge, and no tick raises."""
    K = 10

    async def run() -> Engine:
        eng = _make_engine()
        # Do NOT start the background loop — we drive ticks purely via nudge so
        # the count is deterministic; the lock is what's under test.
        await asyncio.gather(*(eng.nudge() for _ in range(K)))
        return eng

    eng = asyncio.run(run())

    # Each tick appends exactly one NH3 sample. Under the old unlocked code,
    # interleaved ticks could lose or double appends; with the lock we get
    # exactly K (bounded by the deque maxlen, which is >= K here).
    assert len(eng.nh3_history) == K
    # FSM stayed in a valid state throughout.
    assert eng.fsm.value in {
        "NORMAL", "AT_RISK", "CRITICAL", "MITIGATING", "RECOVERING",
    }
    # A snapshot was produced.
    assert eng.snapshot().updated_at is not None


def test_energy_meter_tracks_real_elapsed_not_per_tick():
    """The energy meter integrates over real elapsed time. Ten back-to-back
    ticks happen in well under a second, so cumulative energy must stay near a
    single interval's worth — not ten times it (the pre-fix over-count)."""
    K = 10

    async def run() -> Engine:
        eng = _make_engine()
        await asyncio.gather(*(eng.nudge() for _ in range(K)))
        return eng

    eng = asyncio.run(run())

    # Baseline load is 40 W; the default interval is 2 s. One interval's worth
    # is 40 * 2 / 3600 ≈ 0.0222 Wh. The buggy per-tick meter would bill K× that
    # (≈ 0.222 Wh) regardless of wall-clock time. Real elapsed across 10 serial
    # in-process ticks is milliseconds, so only the seeded first tick counts.
    assert 0.0 < eng.energy_wh < 0.1
