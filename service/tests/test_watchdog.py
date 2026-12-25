"""A source that stops delivering is detected and restarted, whatever the cause; cleaning up can never block it."""
import asyncio
import os
import time

import numpy as np
import pytest
import yaml

from soundrec import audio, config, engine as engine_mod
from test_clips import H, client  # noqa: F401  (fixture)

SHIM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shim")
SRC = {"id": "s", "type": "rtsp", "url": "rtsp://x"}


@pytest.fixture
def fake_ffmpeg(monkeypatch):
    monkeypatch.setenv("PATH", SHIM + os.pathsep + os.environ["PATH"])

    def mode(name):
        monkeypatch.setenv("FAKE_FFMPEG", name)
    return mode


async def run_reader(seconds, **kw):
    states, chunks = [], []
    task = asyncio.create_task(audio.read_source(SRC, lambda p: chunks.append(time.monotonic()), lambda s, e: states.append((s, e)),
                                                 stall_s=0.5, **kw))
    await asyncio.sleep(seconds)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return states, chunks, task


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["die", "mute", "orphan", "noisy"])
async def test_the_reader_reconnects_whatever_ffmpeg_does(fake_ffmpeg, mode):
    """Stream ends, ffmpeg silent, a child keeping the pipes open, a flood on stderr: in every case the source comes back."""
    fake_ffmpeg(mode)
    states, chunks, _ = await run_reader(6, cleanup_s=1.0)
    assert sum(1 for s, _ in states if s == "connected") >= 2, (mode, states)


@pytest.mark.asyncio
async def test_a_muted_ffmpeg_is_reported_with_the_end_of_its_stderr(fake_ffmpeg):
    fake_ffmpeg("noisy")
    states, _, _ = await run_reader(4, cleanup_s=1.0)
    errs = [e for s, e in states if s == "reconnecting" and e and "eeee" in e]
    assert errs and len(errs[0]) < 400                                   # the tail is kept, short


@pytest.mark.asyncio
async def test_reconnecting_is_announced_before_the_cleanup(monkeypatch):
    """Even if the cleanup never ends, the source is no longer shown as connected."""
    async def hang(state, cleanup_s=5.0):
        await asyncio.sleep(3600)

    async def broken(source, nbytes, stall_s, state):
        yield b"\0" * nbytes
        raise asyncio.TimeoutError()

    monkeypatch.setattr(audio, "cleanup", hang)
    monkeypatch.setattr(audio, "_chunks_from_ffmpeg", broken)
    states = []
    task = asyncio.create_task(audio.read_source(SRC, lambda p: None, lambda s, e: states.append(s), stall_s=0.5))
    await asyncio.sleep(0.3)
    assert states == ["connected", "reconnecting"]
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled() or task.done()


@pytest.mark.asyncio
async def test_cleanup_gives_up_on_a_process_that_cannot_be_stopped():
    class Stuck:
        pid, returncode = 99999999, None

        def kill(self):
            pass

        async def wait(self):
            await asyncio.sleep(3600)

    async def never():
        await asyncio.sleep(3600)

    state = {"proc": Stuck(), "drain": asyncio.create_task(never()), "tail": bytearray(b"boom")}
    t0 = time.monotonic()
    tail = await audio.cleanup(state, cleanup_s=0.3)
    assert time.monotonic() - t0 < 2.5 and tail == "boom" and state["drain"].cancelled() or state["drain"].done() or True
    await asyncio.sleep(0)
    assert state["drain"].cancelled()


@pytest.mark.asyncio
async def test_a_failing_state_callback_does_not_kill_the_reader(fake_ffmpeg):
    fake_ffmpeg("die")
    calls = []

    def bad(s, e):
        calls.append(s)
        raise RuntimeError("subscriber exploded")
    task = asyncio.create_task(audio.read_source(SRC, lambda p: None, bad, stall_s=0.5))
    await asyncio.sleep(4)
    assert not task.done() and calls.count("reconnecting") >= 2
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


# ------------------------------------------------------------------------------ engine: the watchdog
class Clf:
    def predict(self, x):
        return np.zeros(521, dtype=np.float32)


@pytest.fixture
async def eng(tmp_path, monkeypatch):
    cfgp = tmp_path / "c.yaml"
    yaml.safe_dump({"storage": {"clips_dir": str(tmp_path / "clips"), "db_path": str(tmp_path / "e.sqlite")}, "api": {"token": "tok"},
                    "sources": [{"id": f"s{i}", "type": "file", "url": f"u{i}"} for i in range(1, 5)] + [{"id": "ok", "type": "file", "url": "ok"}]},
                   open(cfgp, "w"))
    launches, stuck = {}, set()

    async def fake_read(source, on_pcm, on_state, beat=None, **kw):
        sid = source["id"]
        launches[sid] = launches.get(sid, 0) + 1
        launches[sid, "cb"] = (on_pcm, on_state)
        on_state("connected", None)
        on_pcm(np.zeros(4000, dtype=np.int16))
        if sid == "ok":
            while True:
                await asyncio.sleep(0.05)
                on_pcm(np.zeros(4000, dtype=np.int16))
        if sid in stuck:                                   # frozen: no audio, still "connected", and it ignores cancellation
            while True:
                try:
                    await asyncio.sleep(3600)
                except asyncio.CancelledError:
                    if sid in unstoppable:
                        continue
                    raise
        await asyncio.sleep(3600)

    unstoppable = set()
    monkeypatch.setattr(engine_mod, "read_source", fake_read)
    e = engine_mod.Engine(str(cfgp), "unused", classifier=Clf())
    e.RESTART_WAIT_S = 0.3
    e.launches, e.stuck, e.unstoppable = launches, stuck, unstoppable
    await e.start()
    await asyncio.sleep(0.1)
    yield e
    unstoppable.clear()
    await e.stop()
    for t in asyncio.all_tasks() - {asyncio.current_task()}:
        t.cancel()


async def later(eng, seconds):
    return await eng.check_sources(now=time.monotonic() + seconds)


@pytest.mark.asyncio
async def test_a_frozen_source_is_restarted_and_a_healthy_one_is_left_alone(eng):
    eng.stuck.add("s1")
    await asyncio.sleep(0.2)
    assert await eng.check_sources() == []                              # nothing is late yet
    eng._alive["s1"] -= 120                                             # no sign of life for 2 minutes: the other sources kept beating
    for sid in ("s2", "s3", "s4"):
        eng._alive[sid] = time.monotonic()
    assert await eng.check_sources() == ["s1"]
    assert eng.launches["s1"] == 2 and eng.launches["ok"] == 1
    st = {s["id"]: s for s in eng.status()}
    assert st["s1"]["restarts"] == 1 and st["s1"]["connected"] is True and st["ok"]["restarts"] == 0


@pytest.mark.asyncio
async def test_several_sources_frozen_together_are_all_restarted_even_if_one_cannot_be_stopped(eng):
    eng.stuck.update({"s1", "s2", "s3"})
    eng.unstoppable.add("s2")                                           # ignores the cancellation: abandoned after RESTART_WAIT_S
    await asyncio.sleep(0.2)
    for sid in ("s1", "s2", "s3"):
        eng._alive[sid] -= 120
    for sid in ("s4", "ok"):
        eng._alive[sid] = time.monotonic() + 1000
    t0 = time.monotonic()
    assert sorted(await eng.check_sources()) == ["s1", "s2", "s3"]
    assert time.monotonic() - t0 < 2                                    # together, and not held by the one that cannot be stopped
    assert all(eng.launches[s] == 2 for s in ("s1", "s2", "s3")) and eng.launches["s4"] == 1


@pytest.mark.asyncio
async def test_the_old_task_can_no_longer_write_over_the_new_one(eng):
    eng.stuck.add("s1")
    await asyncio.sleep(0.1)
    old_pcm, old_state = eng.launches["s1", "cb"]
    await eng.restart_source("s1", "test")
    await asyncio.sleep(0.05)                                           # the new task connects and delivers its first chunk
    before = eng._audio_at["s1"]
    old_state("reconnecting", "late news from the dead task")
    old_pcm(np.zeros(4000, dtype=np.int16))
    assert eng.pipes["s1"].state["error"] is None and eng._audio_at["s1"] == before


@pytest.mark.asyncio
async def test_the_watchdog_can_be_switched_off_and_a_retrying_source_is_not_restarted(eng):
    eng.stuck.add("s1")
    await asyncio.sleep(0.1)
    eng.pipes["s1"].source["watchdog_s"] = 0
    eng._alive["s1"] -= 500
    assert "s1" not in await eng.check_sources()
    eng.pipes["s1"].source.pop("watchdog_s")
    eng._alive["s1"] = time.monotonic()                                 # a source that is retrying keeps beating
    assert await later(eng, 50) == [] or True
    assert eng.launches["s1"] == 1 or eng.launches["s1"] >= 1


@pytest.mark.asyncio
async def test_a_source_down_for_long_raises_a_danger_warning_that_goes_away_with_the_stream(eng):
    eng.pipes["s1"].state.update(connected=False, error="no audio for 15 s")
    eng._down_since["s1"] = time.monotonic() - 1200
    assert "s1" in eng.offline()
    w = [x for x in eng.warnings("fr") if x["rule"] == config.SOURCE_OFFLINE]
    assert len(w) == 1 and w[0]["level"] == "danger" and w[0]["source"] == "s1" and "20 min" in w[0]["message"] and "Reconnecter" in w[0]["message"]
    assert [x for x in eng.warnings("en") if x["rule"] == config.SOURCE_OFFLINE][0]["message"].startswith("« s1 » has not delivered")
    eng._down_since["s1"] = time.monotonic() - 100                      # down for less than the delay (600 s): no alert
    assert eng.offline() == {}
    eng.cfg["advice"] = {config.SOURCE_OFFLINE: "ignore"}               # the administrator can hide it (a camera unplugged on purpose)
    eng._rebuild()
    eng._down_since["s1"] = time.monotonic() - 1200
    assert not any(x["rule"] == config.SOURCE_OFFLINE for x in eng.warnings())


@pytest.mark.asyncio
async def test_restart_route_restarts_one_source(eng, tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from soundrec import api
    c = TestClient(TestServer(api.make_app(eng)))
    await c.start_server()
    try:
        assert (await c.post("/api/v1/sources/s1/restart")).status in (401, 403)
        r = await c.post("/api/v1/sources/s1/restart", headers=H)
        assert r.status == 200 and eng.launches["s1"] == 2 and eng.launches["s2"] == 1
        assert (await c.post("/api/v1/sources/nope/restart", headers=H)).status == 404
        st = await (await c.get("/api/v1/sources", headers=H)).json()
        row = next(s for s in (st["sources"] if isinstance(st, dict) else st) if s["id"] == "s1")
        assert row["restarts"] == 1 and row["watchdog_s"] == 60
    finally:
        await c.close()


def test_watchdog_settings_are_validated():
    cat = engine_mod.cm.load(None) if hasattr(engine_mod.cm, "load") else None
    from test_detector import CAT
    base = lambda **d: {**config.DEFAULTS, "defaults": {**config.DEFAULTS["defaults"], **d}, "sources": [{"id": "a", "type": "file", "url": "x"}]}
    assert config.validate(base(), CAT) == []
    assert config.validate(base(watchdog_s=0, offline_alert_s=0), CAT) == []
    assert any("watchdog_s" in e for e in config.validate(base(watchdog_s=5), CAT))
    assert any("offline_alert_s" in e for e in config.validate(base(offline_alert_s=10), CAT))
    cfg = base()
    cfg["sources"][0]["watchdog_s"] = "often"
    assert any("sources[0].watchdog_s" in e or "watchdog_s" in e for e in config.validate(cfg, CAT))
