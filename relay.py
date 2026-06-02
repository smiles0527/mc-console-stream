"""
Live Minecraft console relay.

Tails `logs/latest.log` on your PebbleHost server over SFTP, strips IPs from
every line, and streams the result to any browser over Server-Sent Events.

Run this on your always-on box (Pi / PC). It binds to localhost only; expose
it to the internet with a Cloudflare Tunnel (see README), never a port-forward.
"""

import asyncio
import logging
import os
import re
from collections import deque
from pathlib import Path

import asyncssh
from aiohttp import web

# --------------------------------------------------------------------------- #
# config (set these in a .env file next to this script — see .env.example)
# --------------------------------------------------------------------------- #
def load_env(path=".env"):
    p = Path(__file__).parent / path
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_env()

SFTP_HOST = os.environ.get("SFTP_HOST", "")
SFTP_PORT = int(os.environ.get("SFTP_PORT", "2022"))   # PebbleHost SFTP is usually 2022
SFTP_USER = os.environ.get("SFTP_USER", "")
SFTP_PASS = os.environ.get("SFTP_PASS", "")
REMOTE_LOG = os.environ.get("REMOTE_LOG", "logs/latest.log")
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", "1.0"))
BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
BIND_PORT = int(os.environ.get("BIND_PORT", "8080"))
BACKLOG_LINES = int(os.environ.get("BACKLOG_LINES", "200"))
SEED_BYTES = 16 * 1024   # how far back to read for first-load context

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("relay")

# --------------------------------------------------------------------------- #
# IP redaction — runs on the relay, BEFORE anything reaches a browser.
#   IPv4: a strict 4-octet match. Won't touch versions (1.20.1 = 3 octets),
#         timestamps (12:34:56 = no dots), or coords (123.5 = 2 numbers).
#   IPv6: only the Minecraft "/[....]" connection form, so log timestamps
#         like [12:34:56] are never mistaken for an address.
# --------------------------------------------------------------------------- #
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6_CONN = re.compile(r"/\[[0-9A-Fa-f:]+\]")

# Coordinate scrubbing — deliberately aggressive: catch EVERY x/y/z triple no
# matter who printed it (vanilla joins, /tp output, gravestone & other mods).
# Tradeoff: any unrelated run of three numbers gets scrubbed too. That's the
# safe direction — better an over-scrub than a leaked location.
_N = r"-?\d+(?:\.\d+)?"                        # a number: optional sign + decimal
# labeled axes: "x=123, y=64, z=-200" / "X: 1 Y: 2 Z: 3" / "x:1 y:2 z:3"
_COORDS_LABELED = re.compile(
    rf"[Xx]\s*[:=]?\s*{_N}[,;\s]+[Yy]\s*[:=]?\s*{_N}[,;\s]+[Zz]\s*[:=]?\s*{_N}"
)
# bare/parenthesised triple: "(-1073.5, 59.0, -275.9)" / "100, 64, 200" / "100 64 200"
# (leading space only eaten alongside an opening bracket, so "to 100 64 200" keeps its space)
_COORDS_TRIPLE = re.compile(
    rf"(?:[(\[]\s*)?{_N}\s*[,\s]\s*{_N}\s*[,\s]\s*{_N}(?:\s*[)\]])?"
)


def redact(text: str) -> str:
    text = _IPV4.sub("[redacted]", text)
    text = _IPV6_CONN.sub("/[redacted]", text)
    text = _COORDS_LABELED.sub("X, X, X", text)
    text = _COORDS_TRIPLE.sub("X, X, X", text)
    return text


# --------------------------------------------------------------------------- #
# Optional per-machine line hook. If a `localfilter.py` sits next to this
# script, its process(line) runs on each line and may return a modified line
# or None to skip it entirely. The file is gitignored, so any local-only rules
# live only on this machine, never in the repo. Absent by default → no-op.
# --------------------------------------------------------------------------- #
try:
    from localfilter import process as _local
except ImportError:
    def _local(line):
        return line


# --------------------------------------------------------------------------- #
# fan-out: one history ring buffer + a queue per connected browser
# --------------------------------------------------------------------------- #
class Broadcaster:
    def __init__(self, backlog):
        self.clients: set[asyncio.Queue] = set()
        self.history = deque(maxlen=backlog)

    def register(self) -> asyncio.Queue:
        q = asyncio.Queue()
        self.clients.add(q)
        return q

    def unregister(self, q):
        self.clients.discard(q)

    def publish(self, line: str):
        self.history.append(line)
        for q in list(self.clients):
            q.put_nowait(line)   # unbounded; fine for a hobby feed


# --------------------------------------------------------------------------- #
# SFTP tail
# --------------------------------------------------------------------------- #
async def _size(sftp) -> int:
    return (await sftp.stat(REMOTE_LOG)).size


async def _seed_history(sftp, bcast: Broadcaster) -> int:
    """Populate history with the tail of the file so first viewers see context.
    Returns the offset (end of file) for the live loop to start from."""
    size = await _size(sftp)
    start = max(0, size - SEED_BYTES)
    async with sftp.open(REMOTE_LOG, "rb") as f:
        data = await f.read(size - start, start)
    lines = data.decode("utf-8", "replace").split("\n")
    if start > 0 and lines:
        lines = lines[1:]                 # first slice is a partial line — drop it
    for line in lines:
        line = _local(line.rstrip("\r"))
        if line:
            bcast.history.append(redact(line))
    return size


async def tail_log(bcast: Broadcaster):
    while True:
        try:
            async with asyncssh.connect(
                SFTP_HOST, port=SFTP_PORT, username=SFTP_USER,
                password=SFTP_PASS, known_hosts=None,
            ) as conn:
                async with conn.start_sftp_client() as sftp:
                    log.info("connected to %s:%s", SFTP_HOST, SFTP_PORT)
                    offset = await _seed_history(sftp, bcast)
                    partial = b""
                    while True:
                        size = await _size(sftp)

                        # GOTCHA 1 — rotation: server restart recreates the
                        # file smaller. If it shrank, start over from the top.
                        if size < offset:
                            log.info("log rotated (%d < %d) — resetting", size, offset)
                            offset, partial = 0, b""

                        if size > offset:
                            async with sftp.open(REMOTE_LOG, "rb") as f:
                                chunk = await f.read(size - offset, offset)
                            offset = size

                            # GOTCHA 2 — partial last line: a read can stop
                            # mid-line. Keep the tail after the last newline
                            # and prepend it next time.
                            partial += chunk
                            *lines, partial = partial.split(b"\n")
                            for raw in lines:
                                line = _local(raw.rstrip(b"\r").decode("utf-8", "replace"))
                                if line is None:
                                    continue                       # suppressed by local hook
                                bcast.publish(redact(line))       # GOTCHA 3: redact before publish

                        await asyncio.sleep(POLL_SECONDS)
        except (OSError, asyncssh.Error) as e:
            log.warning("sftp error: %s — reconnecting in 5s", e)
            await asyncio.sleep(5)


# --------------------------------------------------------------------------- #
# HTTP / SSE
# --------------------------------------------------------------------------- #
def _sse(line: str) -> bytes:
    return f"data: {line}\n\n".encode("utf-8")


async def index(request):
    return web.FileResponse(Path(__file__).parent / "static" / "index.html")


async def stream(request):
    bcast: Broadcaster = request.app["bcast"]
    resp = web.StreamResponse(headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })
    await resp.prepare(request)
    q = bcast.register()
    try:
        for line in list(bcast.history):      # replay backlog on connect
            await resp.write(_sse(line))
        while True:
            try:
                line = await asyncio.wait_for(q.get(), timeout=15)
                await resp.write(_sse(line))
            except asyncio.TimeoutError:
                await resp.write(b": ping\n\n")  # heartbeat keeps the tunnel open
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    finally:
        bcast.unregister(q)
    return resp


async def main():
    if not (SFTP_HOST and SFTP_USER):
        raise SystemExit("Set SFTP_HOST / SFTP_USER / SFTP_PASS in .env (see .env.example)")
    bcast = Broadcaster(BACKLOG_LINES)
    app = web.Application()
    app["bcast"] = bcast
    app.router.add_get("/", index)
    app.router.add_get("/stream", stream)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, BIND_HOST, BIND_PORT).start()
    log.info("serving on http://%s:%s", BIND_HOST, BIND_PORT)
    await tail_log(bcast)   # runs forever


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
