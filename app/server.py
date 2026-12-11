"""Web server: serves the phone UI, the live sweep WebSocket, and the saved sweeps (frames, packet, report).

    python -m app.server            # http://localhost:8443 (or https if SSL_CERTFILE/SSL_KEYFILE are set)
"""
from __future__ import annotations
import asyncio

import os
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import ROOT, SWEEPS_DIR
from app.live_session import LiveSweep
from pipeline.run import run as run_pipeline

app = FastAPI(title="Library contents claim agent")
SWEEPS_DIR.mkdir(exist_ok=True)


@app.middleware("http")
async def no_stale_ui(request: Request, call_next):
    """Phones kept running an old cached app.js after an update. The UI is tiny: never let it be cached."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/web/"):
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response


@app.get("/")
async def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.post("/client-log")
async def client_log(request: Request):
    """Errors from the phone before the sweep socket exists (camera/mic permission, audio start-up)."""
    body = (await request.body())[:2000].decode("utf-8", "replace")
    print(f"client: {body}", flush=True)
    return {"ok": True}


MAX_RECORDING_BYTES = 600 * 1024 * 1024
SWEEP_ID_RE = __import__("re").compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")


@app.post("/api/recording/{sweep_id}")
async def upload_recording(sweep_id: str, request: Request):
    """The phone's in-app recording of the take (camera + live inventory overlay + both voices), saved with the sweep."""
    if not SWEEP_ID_RE.match(sweep_id) or not (SWEEPS_DIR / sweep_id).is_dir():
        return JSONResponse({"ok": False, "error": "unknown sweep"}, status_code=404)
    path = SWEEPS_DIR / sweep_id / "recording.webm"
    size = 0
    with open(path, "wb") as f:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_RECORDING_BYTES:
                f.close(); path.unlink(missing_ok=True)
                return JSONResponse({"ok": False, "error": "too large"}, status_code=413)
            f.write(chunk)
    print(f"sweep {sweep_id}: recording saved ({size / 1048576:.1f} MB)", flush=True)
    return {"ok": True, "bytes": size, "url": f"/sweeps/{sweep_id}/recording.webm"}


LIVE_SWEEPS: dict[str, LiveSweep] = {}


@app.websocket("/ws/sweep")
async def sweep_ws(ws: WebSocket):
    await ws.accept()
    resume = ws.query_params.get("resume", "")
    old = LIVE_SWEEPS.get(resume)
    if old is not None and not old.closed:
        # the phone came back after a Wi-Fi drop: same sweep, new connection
        await old.attach(ws)
        while not old.done.is_set() and old.ws is ws:
            await asyncio.sleep(1)
        return
    sweep = LiveSweep(ws, run_pipeline)
    LIVE_SWEEPS[sweep.id] = sweep
    print(f"sweep {sweep.id} started -> {sweep.root}")
    try:
        await sweep.run()
    except WebSocketDisconnect:
        pass
    finally:
        sweep.closed = True
        sweep.done.set()
        LIVE_SWEEPS.pop(sweep.id, None)
        print(f"sweep {sweep.id} closed")


app.mount("/web", StaticFiles(directory=ROOT / "web"), name="web")
app.mount("/sweeps", StaticFiles(directory=SWEEPS_DIR, html=True), name="sweeps")


def main():
    import uvicorn

    cert, key = os.getenv("SSL_CERTFILE"), os.getenv("SSL_KEYFILE")
    kw = {"ssl_certfile": cert, "ssl_keyfile": key} if cert and key and Path(cert).exists() else {}
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8443")), ws_max_size=16 * 1024 * 1024, **kw)


if __name__ == "__main__":
    main()
