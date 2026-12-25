"""Audio capture: ffmpeg subprocess per source (any URL ffmpeg can read), ring buffer, reconnection."""
import asyncio
import logging
import os
import signal

import numpy as np

from .classifier import SAMPLE_RATE
from . import espstream

log = logging.getLogger("soundrec.audio")


class RingBuffer:
    """Circular int16 buffer addressed by absolute sample index."""

    def __init__(self, seconds):
        self.size = int(seconds * SAMPLE_RATE)
        self.buf = np.zeros(self.size, dtype=np.int16)
        self.total = 0  # absolute index of the next sample to be written

    def write(self, pcm):
        n = len(pcm)
        if n >= self.size:
            raise ValueError("chunk larger than the ring buffer")
        start = self.total % self.size
        first = min(n, self.size - start)
        self.buf[start:start + first] = pcm[:first]
        if first < n:
            self.buf[:n - first] = pcm[first:]
        self.total += n

    def oldest(self):
        return max(0, self.total - self.size)

    def get(self, start, end):
        """Samples [start, end) clamped to what is still available; None if empty."""
        start = max(start, self.oldest())
        end = min(end, self.total)
        if end <= start:
            return None
        idx = np.arange(start, end) % self.size
        return self.buf[idx]


def ffmpeg_args(source):
    url, typ = source["url"], source["type"]
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-threads", "1"]
    if typ in ("rtsp", "go2rtc", "alsa_rpi") and url.startswith("rtsp"):
        args += ["-rtsp_transport", "tcp", "-allowed_media_types", "audio"]
    if typ == "file":
        args += ["-re", "-stream_loop", "-1"]
    args += ["-i", url, "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"]
    return args


CLEANUP_S = 5.0          # longest we wait for a process to disappear or a stream to close: cleaning up must never block the source
STDERR_KEEP = 2000       # bytes of ffmpeg's last words kept for the error message



async def _chunks_from_ffmpeg(source, nbytes, stall_s, state):
    # own process group: killing the group also kills anything ffmpeg started and keeps the pipes open
    proc = await asyncio.create_subprocess_exec(*ffmpeg_args(source), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                stdin=asyncio.subprocess.DEVNULL, start_new_session=True)
    state["proc"] = proc
    state["tail"] = bytearray()

    async def drain():
        try:
            while True:
                data = await proc.stderr.read(4096)
                if not data:
                    return
                state["tail"] += data
                del state["tail"][:-STDERR_KEEP]
        except Exception:  # noqa: BLE001
            return

    state["drain"] = asyncio.create_task(drain())
    while True:
        yield await asyncio.wait_for(proc.stdout.readexactly(nbytes), timeout=stall_s)


async def _chunks_from_esphome(source, nbytes, stall_s, state):
    reader, writer = await espstream.connect(source["url"], source.get("password") or "")
    state["writer"] = writer
    while True:
        yield await asyncio.wait_for(reader.readexactly(nbytes), timeout=stall_s)


def _kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


async def cleanup(state, cleanup_s=CLEANUP_S):
    """Stops what a connection left behind. Every wait has a limit: returns the text ffmpeg said last, never blocks longer than about cleanup_s."""
    proc, drain = state.get("proc"), state.get("drain")
    if state.get("writer"):
        try:
            state["writer"].close()
        except Exception:  # noqa: BLE001
            pass
    if proc is not None:
        if proc.returncode is None:
            _kill_group(proc)
        try:
            await asyncio.wait_for(proc.wait(), cleanup_s)
        except asyncio.TimeoutError:
            log.warning("a stopped ffmpeg (pid %s) did not exit within %.0f s; abandoned", proc.pid, cleanup_s)
        except Exception:  # noqa: BLE001
            pass
    if drain is not None:
        if not drain.done():
            await asyncio.wait({drain}, timeout=1.0)      # EOF follows the kill at once; do not wait for it longer than this
            if not drain.done():
                drain.cancel()
    tail = bytes(state.get("tail") or b"")
    return tail[-300:].decode(errors="replace").strip()


async def read_source(source, on_pcm, on_state, chunk_samples=SAMPLE_RATE // 4, stall_s=15.0, cleanup_s=CLEANUP_S, beat=None):
    """Runs until cancelled. Calls on_pcm(int16 array) for each chunk and on_state('connected'|'reconnecting', error).
    'reconnecting' is announced as soon as the stream is lost, before the cleanup, which can therefore never hide it.
    beat() (optional) says the task is alive: at each attempt and every second of the waits between attempts."""
    backoff = 1.0
    nbytes = chunk_samples * 2
    chunks = _chunks_from_esphome if source["type"] == "esphome" else _chunks_from_ffmpeg
    while True:
        state = {}
        if beat:
            _safe(beat)
        try:
            try:
                got_any = False
                async for data in chunks(source, nbytes, stall_s, state):
                    if not got_any:
                        got_any = True
                        backoff = 1.0
                        on_state("connected", None)
                    on_pcm(np.frombuffer(data, dtype=np.int16))
                err = "stream ended"
            except asyncio.CancelledError:
                raise
            except asyncio.IncompleteReadError:
                err = "stream ended"
            except asyncio.TimeoutError:
                err = f"no audio for {stall_s:.0f} s"
            except Exception as e:  # noqa: BLE001
                err = str(e) or type(e).__name__
            _safe(on_state, "reconnecting", err)
        finally:
            tail = await _shield_cleanup(state, cleanup_s)
        if tail:
            err = f"{err}: {tail}"
            _safe(on_state, "reconnecting", err)
        log.warning("source %s: %s; retry in %.0f s", source["id"], err, backoff)
        waited = 0.0
        while waited < backoff:
            await asyncio.sleep(min(1.0, backoff - waited))
            waited += 1.0
            if beat:
                _safe(beat)
        backoff = min(backoff * 2, 30.0)


def _safe(fn, *args):
    try:
        fn(*args)
    except Exception:  # noqa: BLE001
        log.exception("a state callback failed")


async def _shield_cleanup(state, cleanup_s):
    try:
        return await cleanup(state, cleanup_s)
    except asyncio.CancelledError:
        # cancelled while cleaning: still make sure the process is gone, without waiting
        proc = state.get("proc")
        if proc is not None and proc.returncode is None:
            _kill_group(proc)
        raise
    except Exception:  # noqa: BLE001
        return ""
