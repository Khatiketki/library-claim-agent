"""One live sweep: bridges the browser (mic, camera, speaker) to a Gemini Live session, records every frame,
and runs the capture monitor and the live inventory worker alongside.

Patterns kept from the reference app (awesome-llm-apps insurance_claim_live_agent_team, live_demo/):
  - browser <-> server WebSocket bridge; 16 kHz PCM16 up, 24 kHz down; JPEG frames via send_realtime_input
  - NON_BLOCKING tool declarations, answered with FunctionResponse scheduling (WHEN_IDLE / SILENT / INTERRUPT)
  - START_OF_ACTIVITY_INTERRUPTS, and dropping model audio from an interrupted payload
  - app-state notices sent as labelled context, kept apart from what the policyholder said
  - input checks: JPEG magic bytes, size and rate limits on browser messages
Changed: the model directs a capture instead of interviewing. Its tools record statements, wall markers,
exclusions and locale. Deterministic capture checks and a background vision worker feed it
[capture monitor] / [inventory] notices. Measuring, identifying and pricing happen outside the model.
"""
from __future__ import annotations

import asyncio
import re
import base64
import json
import os
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2
from fastapi import WebSocket
from google import genai
from google.genai import types

from app.config import SWEEPS_DIR, settings
from app.prompts import SYSTEM_PROMPT
from pipeline import keyframes as keyframes_mod
from pipeline import quality, tracking, vision
from pipeline.metrics import Metrics
from pipeline.sweep_io import append_jsonl, write_json

# frames forwarded to the Live model (it needs context, not resolution). At one a second the Live session was
# closed by the server ("1006 abnormal closure [internal]") within 25-45 s, reproduced with replayed frames;
# one every 3 s held for the whole test. Spine reading uses every frame separately and is unaffected.
LIVE_FRAME_EVERY_S = float(os.getenv("LIVE_FRAME_EVERY_S", "3.0"))
LIVE_FRAME_WIDTH = 768
MONITOR_COOLDOWN_S = 7.0
LOCALE_GRACE_S = 30  # coaching starts once the country is confirmed, or after this many seconds
# "I'm done", "I am finished", "that's all", "end the sweep" -- at the END of what the user just said
DONE_RE = re.compile(r"(\b(i'?m|i am|we'?re|we are|all)\s+(done|finished)|\bthat'?s (all|it)|\b(end|finish|stop) (the )?sweep)"
                     r"[\s.!]*$", re.I)
# looser than DONE_RE: anywhere in what the user said recently, used only to allow the model's own end_sweep call
DONE_WORDS = re.compile(r"\b(done|finish(ed)?|that'?s (all|it)|(end|stop) (the )?(sweep|scan|recording)|wrap (it )?up)\b", re.I)
REFERENCE_NAMES = {"letter": "sheet of letter paper", "a4": "sheet of A4 paper", "card": "bank card"}
MAX_FPS = 4  # frames per second accepted from the browser (it sends 2)
MAX_MESSAGE_CHARS = 4 * 1024 * 1024
INVENTORY_EVERY_S = 4.0
# Spending guards. A 3-minute sweep needs ~60-100 frame reads; the cap stops a runaway sweep from draining credit.
# VISION_OFF=1 runs the voice agent without frame reading (for testing the conversation at no vision cost).
MAX_VISION_FRAMES = int(os.getenv("MAX_VISION_FRAMES", "60"))
VISION_OFF = os.getenv("VISION_OFF", "0") == "1"
PROGRESS_EVERY_S = 15.0  # the agent says what it is logging about this often while books keep coming in
# Walls are marked from the user's own words ("wall one", "this is the wall"). The model's mark_wall tool was removed:
# it never called it in real sweeps, then in a test called it on the first frame and spoke its tool plan aloud.
RECONNECT_WAIT_S = float(os.getenv("RECONNECT_WAIT_S", "60"))
PHONE_SILENT_S = float(os.getenv("PHONE_SILENT_S", "15"))
WALL_NUMBERS = {"one": 1, "two": 2, "to": 2, "too": 2, "three": 3, "free": 3, "tree": 3, "four": 4, "for": 4, "five": 5,
                "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
_WALL_NUM_RE = re.compile(r"\b(?:wall|walls|walt|wal|world|war|well|wool) (?:number )?(one|two|to|too|three|free|tree|four|for|five|[1-5])\b"
                          r"|\b(first|second|third|fourth|fifth) wall\b", re.I)


def spoken_wall_number(said: str):
    """'wall two' / 'world free' / 'second wall' -> 2 / 3 / 2; None when no number was said."""
    m = None
    for m in _WALL_NUM_RE.finditer(said or ""):
        pass
    if not m:
        return None
    return WALL_NUMBERS.get((m.group(1) or m.group(2)).lower())


WALL_RE = re.compile(r"\b(this is (the |a |my )?(\w+ )?wall|that'?s (the |a )?(\w+ )?wall|(wall|walls|walt|wal|world|war|well|wool) (number )?(one|two|three|four|five|free|tree|1|2|3|4|5)"
                     r"|(first|second|third|fourth|fifth|next|last|other|left|right|center|centre|back|front) wall)\b", re.I)

TOOLS = [types.Tool(function_declarations=[
    types.FunctionDeclaration(
        behavior=types.Behavior.NON_BLOCKING,
        name="log_user_statement",
        description="Record something the policyholder said about the object currently in view.",
        parameters=types.Schema(type="OBJECT", properties={
            "statement_type": types.Schema(type="STRING", enum=[
                "first_edition", "signed", "rare", "is_print", "is_original", "antique", "valuable", "not_mine", "other"]),
            "details": types.Schema(type="STRING", description="Their words, briefly"),
        }, required=["statement_type"])),
    types.FunctionDeclaration(behavior=types.Behavior.NON_BLOCKING, name="exclude_start", description="The user says what is in view now is not theirs / skip it.",
                              parameters=types.Schema(type="OBJECT", properties={"reason": types.Schema(type="STRING")})),
    types.FunctionDeclaration(behavior=types.Behavior.NON_BLOCKING, name="exclude_end", description="The excluded area has been passed.",
                              parameters=types.Schema(type="OBJECT", properties={})),
    types.FunctionDeclaration(
        behavior=types.Behavior.NON_BLOCKING,
        name="set_locale", description="Set the claim country (ISO 3166 alpha-2) and currency (ISO 4217).",
        parameters=types.Schema(type="OBJECT", properties={"country": types.Schema(type="STRING"), "currency": types.Schema(type="STRING")},
                                required=["country", "currency"])),
    types.FunctionDeclaration(behavior=types.Behavior.NON_BLOCKING, name="end_sweep", description="Call ONLY after the policyholder says in their own words that they are done or finished. Never after answering a question such as the country.",
                              parameters=types.Schema(type="OBJECT", properties={})),
])]


class LiveSweep:
    def __init__(self, ws: WebSocket, run_pipeline):
        self.ws = ws
        self.cfg = settings()
        self.id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.root: Path = SWEEPS_DIR / self.id
        (self.root / "frames").mkdir(parents=True, exist_ok=True)
        self.meta = {"id": self.id, "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "device": "", "duration_s": 0, "country": self.cfg.country, "currency": self.cfg.currency}
        self.t_start = time.time()
        self.n_frames = 0
        self.frames: list[dict] = []
        self.last_live_frame_t = -1e9
        self.last_frame_rx = 0.0
        self.last_monitor_t = -1e9
        self.bad_streak = 0
        self.locale_confirmed = False
        self.user_buf = ""  # recent user speech, for the deterministic "I'm done" check
        self.ended = asyncio.Event()
        self.closed = False      # the sweep is over for good
        self.gone = False        # the phone is disconnected right now (library Wi-Fi blinks); it may come back
        self.ws_gen = 0
        self.ws_attached = asyncio.Event()
        self.done = asyncio.Event()
        self.run_pipeline = run_pipeline
        self.metrics = Metrics()
        self.vision_client = genai.Client(api_key=self.cfg.google_api_key)
        self.detected: dict[str, dict] = {}
        self.inflight: set[str] = set()
        self.failed: dict[str, str] = {}  # frame -> error; not retried live (the pipeline retries once after the sweep)
        self.fail_streak = 0
        self.vision_down_noted = False
        self.session = None
        self.greeted = False
        self.walls = 0
        self.agent_speaking = False
        self.last_wall_t = -99.0
        self.wall_buf = ""
        self.user_said = ""
        self.resume_handle = None
        write_json(self.root / "meta.json", self.meta)

    # ---------- helpers ----------
    def t(self) -> float:
        return round(time.time() - self.t_start, 2)

    async def send(self, msg: dict):
        if not self.closed and not self.gone:
            try:
                await self.ws.send_text(json.dumps(msg))
            except Exception:
                self.gone = True

    async def send_audio(self, pcm: bytes):
        """Agent speech goes to the phone as a binary message: a third smaller than base64 inside JSON."""
        if not self.closed and not self.gone:
            try:
                await self.ws.send_bytes(pcm)
            except Exception:
                self.gone = True

    async def attach(self, ws: WebSocket):
        """The phone reconnected after a Wi-Fi drop: carry on the same sweep on the new connection."""
        self.ws = ws
        self.ws_gen += 1
        self.gone = False
        self.ws_attached.set()
        print(f"sweep {self.id}: phone reconnected (#{self.ws_gen})", flush=True)
        append_jsonl(self.root / "transcript.jsonl", {"t": self.t(), "role": "system", "text": "[app] phone reconnected after a network drop"})
        await self.send({"type": "status", "text": "reconnected, the sweep continues", "sweep_id": self.id})

    async def mark_wall(self, label: str = "", announce: bool = True, said: str = ""):
        """Record a whole-wall view for the room measurement. From the user's own words."""
        if self.t() - self.last_wall_t < 8:  # same wall said twice / tool + speech together
            return
        n = spoken_wall_number(said)
        if n is not None and n <= self.walls:
            return  # "this is wall one shelf" while on wall one: not a new wall
        self.walls = n if n is not None and n <= self.walls + 2 else self.walls + 1
        self.last_wall_t = self.t()
        label = label or f"wall {self.walls}"
        self.event({"type": "wall", "label": label})
        await self.send({"type": "note", "text": f"Wall marked: {label}"})
        if announce:
            await self.system_note(f"[app] {label} is marked for the room measurement. Tell the user in ONE short "
                                   f"sentence to hold still for two seconds, facing the wall squarely with floor and "
                                   f"ceiling in view, then carry on.")

    def coaching_ok(self) -> bool:
        """Capture/inventory coaching only while sweeping, and not before the country question is settled:
        a live test showed glare notices interrupting the greeting, so the agent asked the country three times."""
        return not self.ended.is_set() and (self.locale_confirmed or self.t() > LOCALE_GRACE_S)

    async def end_by_voice(self):
        """The user said they are finished. A live test showed the model *saying* the packet was being built
        without calling end_sweep, so ending does not depend on the model choosing to call the tool."""
        await asyncio.sleep(1.5)  # "I'm done ... with this shelf": only act if nothing followed
        if self.ended.is_set() or not DONE_RE.search(self.user_buf):
            return
        self.ended.set()
        await self.send({"type": "ended"})
        await self.system_note("[system] The policyholder said they are finished, so the sweep is now closed and the "
                               "claim packet is being assembled. Tell them in one sentence; do not ask anything else.")

    async def live_send(self, aw):
        """A send on a dropped live connection must not end the sweep: the reconnect loop restores it."""
        try:
            await aw
        except Exception:
            pass

    async def system_note(self, text: str, respond: bool = True):
        """Send an app-state notice. Labelled so the model never mistakes it for something the policyholder said.
        respond=False adds it as context only (the reference app does this for camera-state changes)."""
        if respond:
            # a notice that asks for a reply cancels whatever the agent is saying; wait for its sentence to end
            for _ in range(100):
                if not self.agent_speaking:
                    break
                await asyncio.sleep(0.1)
        if self.session:
            note = f"{text}\n(This notice is app state, not a statement from the policyholder.)"
            await self.live_send(self.session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=note)]), turn_complete=respond))
        append_jsonl(self.root / "transcript.jsonl", {"t": self.t(), "role": "system", "text": text})

    def event(self, row: dict):
        row = {"t": self.t(), **row}
        append_jsonl(self.root / "events.jsonl", row)
        return row

    # ---------- inbound from browser ----------
    async def on_frame(self, jpeg: bytes):
        t = self.t()
        self.n_frames += 1
        name = f"f_{self.n_frames:06d}.jpg"
        (self.root / "frames" / name).write_bytes(jpeg)
        # decode + blur scoring take ~70 ms; run them off the event loop so the agent's audio keeps flowing
        img = await asyncio.to_thread(quality.decode, jpeg)
        if img is None:
            return
        q = await asyncio.to_thread(quality.score, img)
        row = {"frame": name, "t": t, **q}
        self.frames.append(row)
        append_jsonl(self.root / "frames.jsonl", row)

        # capture monitor: deterministic, fast, speaks up only when a problem persists
        probs = quality.problems(q)
        self.bad_streak = self.bad_streak + 1 if probs else 0
        await self.send({"type": "quality", "t": t, "problems": probs, **q})
        if self.bad_streak >= 4 and t - self.last_monitor_t > MONITOR_COOLDOWN_S and self.coaching_ok():
            self.last_monitor_t = t
            await self.system_note(f"[capture monitor] the last two seconds of video are {' and '.join(probs)}; "
                                   f"spines cannot be read. Ask the user to fix it now (slow down / hold steady / change angle / more light).")

        # forward a downscaled frame to the Live model about once per second
        if self.session and t - self.last_live_frame_t >= LIVE_FRAME_EVERY_S:
            self.last_live_frame_t = t
            h, w = img.shape[:2]
            small = cv2.resize(img, (LIVE_FRAME_WIDTH, int(LIVE_FRAME_WIDTH * h / w)))
            ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ok:
                await self.live_send(self.session.send_realtime_input(video=types.Blob(data=buf.tobytes(), mime_type="image/jpeg")))

    async def on_audio(self, pcm: bytes):
        self.meta["mic_audio_s"] = round(self.meta.get("mic_audio_s", 0) + len(pcm) / 32000, 1)  # 16 kHz PCM16
        if self.session:
            await self.live_send(self.session.send_realtime_input(audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")))

    # ---------- tools ----------
    async def handle_tool(self, fc) -> dict:
        args = dict(fc.args or {})
        print(f"sweep {self.id}: tool {fc.name} {json.dumps(args)[:160]}", flush=True)
        append_jsonl(self.root / "transcript.jsonl", {"t": self.t(), "role": "tool", "text": f"{fc.name} {json.dumps(args)[:300]}"})
        if fc.name == "log_user_statement":
            self.event({"type": "user_statement", **args})
            await self.send({"type": "note", "text": f"Noted: {args.get('statement_type')} {args.get('details', '')}"})
            return {"ok": True}
        if fc.name in ("exclude_start", "exclude_end"):
            self.event({"type": fc.name, **args})
            await self.send({"type": "note", "text": "Excluding what is in view" if fc.name == "exclude_start" else "Exclusion ended"})
            return {"ok": True}
        if fc.name == "set_locale":
            self.meta["country"], self.meta["currency"] = args["country"].upper(), args["currency"].upper()
            self.locale_confirmed = True
            write_json(self.root / "meta.json", self.meta)
            await self.send({"type": "locale", "country": self.meta["country"], "currency": self.meta["currency"]})
            return {"ok": True}
        if fc.name == "end_sweep":
            # the model has ended sweeps on its own after a plain "yes"; only the user's own words close it
            if not DONE_WORDS.search(self.user_said):
                print(f"sweep {self.id}: end_sweep refused, user has not said they are done", flush=True)
                return {"ok": False, "error": "Refused: the policyholder has not said they are finished. The sweep is "
                                              "still running. Do not call end_sweep until they say they are done."}
            self.ended.set()
            await self.send({"type": "ended"})
            return {"ok": True, "message": "Sweep closed. Packet is being assembled."}
        return {"ok": False, "error": "unknown tool"}

    # ---------- live inventory worker ----------
    async def inventory_worker(self):
        """Runs the SAME keyframe rule and detection as the post-sweep pipeline on closed 1-second windows,
        so its results are cached and reused; then re-tracks to show de-duplicated counts on screen."""
        cache = self.root / "stages" / "detections"
        cache.mkdir(parents=True, exist_ok=True)
        # live frames arrive about one a second; 4 at a time keeps up without tripping the per-minute rate limit
        sem = asyncio.Semaphore(min(self.cfg.vision_concurrency, int(os.getenv("LIVE_VISION_CONCURRENCY", "4"))))
        last_push, last_note = 0.0, 0.0
        last_progress, said_books, said_items = time.time(), 0, 0

        async def detect(frame: str):
            async with sem:
                det = await vision.detect_frame(self.vision_client, self.cfg.vision_model, self.root / "frames" / frame,
                                                self.metrics, fallback=self.cfg.vision_model_fallback)
            if "error" not in det:
                (cache / f"{frame}.json").write_text(json.dumps(det), encoding="utf-8")
                self.detected[frame] = det
                self.fail_streak = 0
            else:
                self.failed[frame] = det["error"]
                self.fail_streak += 1
                print(f"sweep {self.id}: detection failed on {frame}: {det['error'][:200]}", flush=True)
                # Every frame is saved and the pipeline reads any frame that failed here once the sweep
                # ends, so a failing live read never costs the sweep. The agent therefore says nothing
                # (no "the reader is down, redo the sweep"); the screen and the server log carry it.
                if self.fail_streak >= 3 and not self.vision_down_noted and not self.ended.is_set():
                    self.vision_down_noted = True
                    print(f"sweep {self.id}: live spine reading paused: {vision.short_error(det['error'])}", flush=True)
                    await self.send({"type": "status", "text": "Book list will fill in after the sweep. Keep filming."})
            self.inflight.discard(frame)

        while not (self.ended.is_set() and not self.inflight):
            await asyncio.sleep(1.0)
            closed = [f for f in self.frames if f["t"] < self.t() - 1.0]
            for kf in keyframes_mod.select(closed, root=self.root)["keyframes"]:
                if VISION_OFF or len(self.detected) + len(self.inflight) + len(self.failed) >= MAX_VISION_FRAMES:
                    break  # spending guard: never more than MAX_VISION_FRAMES Gemini reads in one sweep
                if kf not in self.detected and kf not in self.inflight and kf not in self.failed:
                    self.inflight.add(kf)
                    asyncio.create_task(detect(kf))
            if time.time() - last_push > INVENTORY_EVERY_S and self.detected:
                last_push = time.time()
                frames = sorted(self.detected, key=lambda f: f)
                tr = await asyncio.to_thread(tracking.build_tracks, self.root, frames, self.detected)
                books = [t for t in tr["tracks"] if t["kind"] == "book"]
                items = [t for t in tr["tracks"] if t["kind"] == "item"]
                best = lambda t: tracking.Track(t["id"], t["kind"], t["observations"]).best()["det"]
                readable = [best(t) for t in books if best(t).get("legibility") != "unreadable"]
                await self.send({"type": "inventory", "books": len(books), "readable": len(readable),
                                 "titles": [d.get("title") or d.get("spine_text") for d in readable][-40:],
                                 "items": [f"{best(t)['category']}: {best(t)['description']}" for t in items][-30:]})
                # say what is being logged, about every PROGRESS_EVERY_S, when there is something new to say
                new_items = [f"{best(t)['category']}: {best(t)['description']}" for t in items][said_items:]
                if (self.coaching_ok() and time.time() - last_progress > PROGRESS_EVERY_S
                        and time.time() - last_note > 6 and (len(readable) > said_books + 3 or new_items)):
                    last_progress = time.time()
                    newest = [d.get("title") or d.get("spine_text") for d in readable[-2:]]
                    await self.system_note(
                        f"[inventory] {len(books)} books logged so far ({len(readable)} readable), {len(items)} other items. "
                        f"Newest titles: {'; '.join(t for t in newest if t)}. "
                        + (f"Newly seen items: {'; '.join(new_items[:3])}. " if new_items else "")
                        + "Tell the user in ONE short sentence what you are logging (for example 'Logging this shelf, "
                          "twenty-three books so far' or 'I see the table and two chairs'). Use only these numbers.")
                    said_books, said_items = len(readable), len(items)
                # tell the agent when the current view is mostly unreadable
                latest = self.detected[frames[-1]]
                sp = latest.get("spines", [])
                unread = sum(1 for s in sp if s.get("legibility") == "unreadable")
                if self.coaching_ok() and len(sp) >= 5 and unread / len(sp) > 0.5 and time.time() - last_note > 10:
                    last_note = time.time()
                    issues = "; ".join(latest.get("capture_issues", [])[:2])
                    await self.system_note(f"[inventory] {len(books)} books logged so far, {len(readable)} readable. "
                                           f"In the current view {unread} of {len(sp)} spines are unreadable ({issues}). "
                                           f"Ask the user to step closer or slow down on this shelf.")

    # ---------- main loop ----------
    async def run(self):
        # The SDK's default Live endpoint returned HTTP 404 for our key; the v1beta endpoint connects.
        client = genai.Client(api_key=self.cfg.google_api_key, http_options={"api_version": os.getenv("LIVE_API_VERSION", "v1beta")})
        config = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            system_instruction=SYSTEM_PROMPT.format(country=self.meta["country"], currency=self.meta["currency"],
                                                    reference=REFERENCE_NAMES.get(self.cfg.reference_object, "sheet of letter paper")),
            tools=TOOLS,
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            # Gemini's default speech detection: this is the setup that played smoothly on 2026-12-10 at home.
            # Tuned sensitivities were tried in the library and reverted (low start sensitivity missed the user).
            # The agent always finishes its sentence: in a busy room, background voices (or its own voice coming
            # back through the phone speaker) cut it off mid-word. What the user says meanwhile is still heard and
            # answered straight after.
            realtime_input_config=types.RealtimeInputConfig(
                activity_handling=types.ActivityHandling[os.getenv("LIVE_ACTIVITY_HANDLING", "NO_INTERRUPTION")]),
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Kore"))),
        )
        self.resume_handle = None
        finish = asyncio.create_task(self.finish())
        tasks = [asyncio.create_task(x) for x in (self.from_browser(), self.inventory_worker())] + [finish]
        asyncio.create_task(self.keepalive())
        live = asyncio.create_task(self.live_loop(client, config, finish))
        done, pending = await asyncio.wait(tasks + [live], return_when=asyncio.FIRST_COMPLETED)
        if self.ended.is_set() and not finish.done():
            # browser gone after the sweep: still build the packet
            await finish
        for p in pending:
            p.cancel()
        self.closed = True
        self.done.set()
        for d in done:
            if not d.cancelled() and d.exception():
                traceback.print_exception(d.exception())

    async def keepalive(self):
        while not self.closed:
            await asyncio.sleep(4)
            await self.send({"type": "ping"})

    async def live_loop(self, client, config, finish):
        """Keep the voice session up for the whole sweep. A dropped connection (network blip, server go-away)
        reconnects with the session-resumption handle, so the agent keeps its memory and the sweep goes on."""
        drops = 0
        while not self.closed and not finish.done():
            config.session_resumption = types.SessionResumptionConfig(handle=self.resume_handle)
            try:
                async with client.aio.live.connect(model=self.cfg.live_model, config=config) as session:
                    self.session = session
                    if drops == 0 and not self.greeted:
                        self.greeted = True
                        await self.send({"type": "status", "text": "connected", "sweep_id": self.id})
                        await self.system_note("[system] The session has started. Say a one-line hello and ask ONLY the country question, then STOP talking and wait for their answer. Do not give the sweep instructions until they have answered.")
                    else:
                        await self.send({"type": "status", "text": "voice reconnected"})
                        if not self.resume_handle:
                            await self.system_note(
                                "[system] The voice connection dropped and was restored. Do not greet again. The sweep "
                                f"is still running; the claim is in {self.meta['country']} / {self.meta['currency']}. "
                                "Say 'I'm back' and continue directing the capture.")
                    await self.from_model()
            except Exception as e:
                print(f"sweep {self.id}: live session dropped: {type(e).__name__}: {str(e)[:160]}", flush=True)
                if "1008" in str(e) or "already connected" in str(e):
                    # the old session is still held server-side: start a new one and brief it instead of resuming
                    self.resume_handle = None
            self.session = None
            if self.closed or finish.done():
                return
            drops += 1
            if drops > 8:
                await self.send({"type": "status", "text": "Voice connection lost; the camera keeps recording"})
                return
            if drops == 1 or drops % 3 == 0:
                await self.send({"type": "status", "text": "Voice connection dropped, reconnecting…"})
            await asyncio.sleep(min(0.5 * drops, 3))

    async def wait_for_phone(self, gen: int) -> bool:
        """The phone's connection died. Wait for it to reconnect (the page retries by itself)."""
        self.gone = True
        print(f"sweep {self.id}: phone connection lost at {self.t():.0f}s, waiting up to {RECONNECT_WAIT_S:.0f}s", flush=True)
        deadline = time.time() + RECONNECT_WAIT_S
        while self.ws_gen == gen and not self.ended.is_set():
            left = deadline - time.time()
            if left <= 0:
                return False
            try:
                await asyncio.wait_for(self.ws_attached.wait(), left)
            except asyncio.TimeoutError:
                return False
            self.ws_attached.clear()
        return self.ws_gen != gen

    async def from_browser(self):
        while True:
            ws, gen = self.ws, self.ws_gen
            try:
                # nothing from the phone for a while (a half-dead connection through a Wi-Fi blink): drop it
                msg_in = await asyncio.wait_for(ws.receive(), PHONE_SILENT_S)
                if msg_in.get("type") == "websocket.disconnect":
                    raise ConnectionError("phone disconnected")
            except Exception:
                if self.ws_gen != gen:
                    continue  # already replaced by a reconnect
                try:
                    await ws.close()
                except Exception:
                    pass
                if not self.ended.is_set() and await self.wait_for_phone(gen):
                    continue
                # phone gone for good (or sweep already ended): still build the packet from what was captured
                self.gone = True
                if self.frames:
                    self.ended.set()
                return
            # binary messages (slow mobile uplinks): first byte 1 = mic audio (PCM16 16 kHz), 2 = camera frame (JPEG)
            blob = msg_in.get("bytes")
            if blob:
                kind, data = blob[0], blob[1:]
                if kind == 1 and data and len(data) % 2 == 0:
                    await self.on_audio(data)
                elif kind == 2 and data.startswith(b"\xff\xd8\xff"):
                    now = time.time()
                    if now - self.last_frame_rx >= 1 / MAX_FPS:
                        self.last_frame_rx = now
                        await self.on_frame(data)
                continue
            raw = msg_in.get("text") or ""
            if len(raw) > MAX_MESSAGE_CHARS:
                continue
            try:
                msg = json.loads(raw)
                kind = msg.get("type")
                data = base64.b64decode(msg["data"], validate=True) if kind in ("audio", "frame") else b""
            except (ValueError, KeyError, TypeError):
                continue
            if kind == "audio":
                if data and len(data) % 2 == 0:  # PCM16
                    await self.on_audio(data)
            elif kind == "frame":
                now = time.time()
                if data.startswith(b"\xff\xd8\xff") and now - self.last_frame_rx >= 1 / MAX_FPS:
                    self.last_frame_rx = now
                    await self.on_frame(data)
            elif kind == "hello":
                self.meta["device"] = msg.get("device", "")[:200]
                if isinstance(msg.get("audio"), dict):
                    self.meta["audio_contexts"] = {k: str(v)[:20] for k, v in list(msg["audio"].items())[:3]}
                write_json(self.root / "meta.json", self.meta)
            elif kind == "text" and isinstance(msg.get("data"), str) and 0 < len(msg["data"]) <= 4000:
                # typed by the policyholder (noisy room): same rules as their speech
                append_jsonl(self.root / "transcript.jsonl", {"t": self.t(), "role": "user", "text": msg["data"] + " (typed)"})
                self.user_said = (self.user_said + " " + msg["data"])[-200:]
                if DONE_RE.search(msg["data"].strip()) and not self.ended.is_set():
                    asyncio.create_task(self.end_by_voice())
                if WALL_RE.search(msg["data"]) and not self.ended.is_set():
                    asyncio.create_task(self.mark_wall(said=msg["data"]))
                if self.session:
                    await self.live_send(self.session.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(text=msg["data"])])))
            elif kind == "stats" and isinstance(msg.get("data"), dict):
                n = msg["data"].get("underruns")
                if isinstance(n, int):
                    self.meta["playback_underruns"] = n
                    print(f"sweep {self.id}: agent voice broke on the phone (#{n}, gap {msg['data'].get('gap_ms')} ms)", flush=True)
            elif kind == "end":
                # the Finish sweep button: tell the agent too, or it stays on whatever it was doing (a live test:
                # still waiting for the country answer, it then answered the packet summary with "still waiting")
                if not self.ended.is_set():
                    self.ended.set()
                    asyncio.create_task(self.system_note(
                        "[system] The policyholder tapped Finish sweep, so the sweep is now closed and the claim packet "
                        "is being assembled. Any question you asked earlier no longer needs an answer. Tell them in one "
                        "sentence that the packet is being put together; do not ask anything."))

    async def from_model(self):
        while True:
            async for m in self.session.receive():
                if m.session_resumption_update and m.session_resumption_update.resumable \
                        and m.session_resumption_update.new_handle:
                    self.resume_handle = m.session_resumption_update.new_handle
                if m.server_content:
                    sc = m.server_content
                    if sc.interrupted:
                        self.interruptions = getattr(self, "interruptions", 0) + 1
                        print(f"sweep {self.id}: agent interrupted by detected speech (#{self.interruptions})", flush=True)
                        append_jsonl(self.root / "transcript.jsonl", {"t": self.t(), "role": "system", "text": "[interrupted]"})
                        await self.send({"type": "interrupted"})
                    if sc.generation_complete:
                        await self.send({"type": "reply_end"})  # all audio of the reply has been sent
                    if sc.turn_complete:
                        # the server treats the agent as talking until the turn completes; a notice sent before
                        # that cut it off mid-sentence
                        self.agent_speaking = False
                        await self.send({"type": "reply_end"})
                    if sc.model_turn and not sc.interrupted:
                        for part in sc.model_turn.parts or []:
                            if part.inline_data and part.inline_data.mime_type.startswith("audio/pcm"):
                                self.agent_speaking = True
                                await self.send_audio(part.inline_data.data)
                    for role, tr in (("user", sc.input_transcription), ("agent", sc.output_transcription)):
                        if tr and tr.text:
                            await self.send({"type": "transcript", "role": role, "text": tr.text})
                            append_jsonl(self.root / "transcript.jsonl", {"t": self.t(), "role": role, "text": tr.text})
                            if role == "user":
                                self.user_buf = (self.user_buf + " " + tr.text)[-120:]
                                self.user_said = (self.user_said + " " + tr.text)[-200:]
                                if DONE_RE.search(self.user_buf) and not self.ended.is_set():
                                    asyncio.create_task(self.end_by_voice())
                                self.wall_buf = (self.wall_buf + " " + tr.text)[-80:]
                                if WALL_RE.search(self.wall_buf) and not self.ended.is_set():
                                    said, self.wall_buf = self.wall_buf, ""
                                    asyncio.create_task(self.mark_wall(said=said))
                            else:
                                self.user_buf = ""
                if m.tool_call:
                    responses = []
                    for fc in m.tool_call.function_calls:
                        res = await self.handle_tool(fc)
                        # WHEN_IDLE: the model replies after the user stops talking. SILENT was tried for
                        # bookkeeping tools, but then the model never confirmed or answered the rest of the turn.
                        sched = types.FunctionResponseScheduling.WHEN_IDLE
                        responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=res, scheduling=sched))
                    await self.session.send_tool_response(function_responses=responses)
                if m.usage_metadata:
                    u = m.usage_metadata
                    self.metrics.add_tokens(self.cfg.live_model, u.prompt_token_count, u.response_token_count)

    async def finish(self):
        """After end_sweep: run the pipeline, then hand the code-computed summary to the agent to read back."""
        await self.ended.wait()
        self.meta["duration_s"] = self.t()
        for _ in range(60):  # let in-flight live detections land in the cache instead of paying for them twice
            if not self.inflight:
                break
            await asyncio.sleep(0.5)
        write_json(self.root / "meta.json", self.meta)
        write_json(self.root / "stages" / "live_metrics.json", self.metrics.to_dict())
        await self.send({"type": "status", "text": "sweep ended, assembling packet"})
        t0 = time.time()
        try:
            packet = await self.run_pipeline(self.root)
        except Exception as e:
            traceback.print_exc()
            # the technical reason goes to the server log only; the policyholder's footage is saved and the
            # packet can be rebuilt from it (python -m pipeline.run sweeps/<id>), so the agent never calls
            # the service "down" or asks them to redo the sweep
            print(f"sweep {self.id}: packet not built yet: {e}", flush=True)
            await self.send({"type": "status", "text": "Sweep saved. The claim packet will follow."})
            await self.system_note("[packet ready] DELAYED: the sweep footage is saved but the claim packet is not "
                                   "finished yet. Tell the user in one sentence that their sweep is saved and the "
                                   "claim packet will be sent to them once it is finished. Do not mention errors, "
                                   "outages, servers, quotas or redoing the sweep.")
            await asyncio.sleep(30)
            return
        tt = packet.totals
        cur = packet.sweep.currency
        r = packet.room
        summary = (f"[packet ready] {tt.book_count} books, {tt.books_identified} identified, {tt.books_unidentified} unidentified, "
                   f"{tt.books_needs_appraisal} sent for appraisal. Books replacement {tt.books_replacement_cost:.2f} {cur}, "
                   f"used value {tt.books_used_value:.2f} {cur}. Other contents {tt.items_replacement_cost_low:.0f} to "
                   f"{tt.items_replacement_cost_high:.0f} {cur} across {len(packet.items)} items. "
                   f"Floor area {r.floor_area_m2 if r.floor_area_m2 is not None else 'not measured'} square metres. "
                   f"{len(packet.review_queue)} lines need review. Built in {time.time() - t0:.0f} seconds.")
        await self.send({"type": "packet", "url": f"/sweeps/{self.id}/report.html", "json": f"/sweeps/{self.id}/claim_packet.json",
                         "summary": summary})
        await self.system_note(summary + " The sweep is over and nothing is waiting on the policyholder. "
                               "Read this summary back to the user now.")
        await asyncio.sleep(60)  # let the agent finish speaking; the user can close any time
