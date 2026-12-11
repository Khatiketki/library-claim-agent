// Phone UI: streams mic (16 kHz PCM16) and camera (JPEG, 2 fps) to the server, plays the agent's voice,
// and shows the inventory as the server reports it.
import { startRecording } from "./recorder.js?v=3";
const $ = (id) => document.getElementById(id);
let rec = null, recDone = false;
const FRAME_FPS = 2;
const FRAME_MAX_W = 1920; // spine text needs resolution; the server downsizes what it sends to the live model
// On a slow uplink (mobile data) two 1920-px frames a second (~10 Mbit/s) jammed the socket: the server got one frame
// and 2 s of voice in 40 s. Frames are skipped while the socket is backed up, and size drops until it keeps up.
// Kept small: a saturated uplink also delays the agent's voice coming down (it broke up on library Wi-Fi).
const MAX_BUFFERED = 160 * 1024;
// A new frame goes out only once the previous one has left the phone. On a capped uplink (library Wi-Fi) a queue of
// frames starves everything else on the connection, including the agent's voice; smaller frames keep it clear.
const FRAME_SENT = 24 * 1024;
let frameW = 1280, skipped = 0, slowNoted = false;
// Mobile data (2026-12-10): photos filled the upload and the policyholder's voice waited behind them ("yes, US dollars"
// reached the agent 20 s late). Now: binary messages (no base64), voice always first, and each photo is sized to the
// upload speed the page measures itself, so a photo never holds the voice back.
let upRate = 120000, sentTotal = 0, lastSentTotal = 0, lastBuffered = 0, lastFrameAt = 0;
function wsSend(kind, bytes) {
  const msg = new Uint8Array(1 + bytes.byteLength); msg[0] = kind; msg.set(new Uint8Array(bytes), 1);
  ws.send(msg); sentTotal += msg.byteLength;
}

let ws, stream, recCtx, playCtx, player, frameTimer;
// Library Wi-Fi blinks for a few seconds every couple of minutes. The page reconnects by itself and the server
// carries on the same sweep; a connection that has gone quiet (no ping for 12 s) is treated as dead.
let sweepId = null, userEnded = false, lastMsg = 0, retries = 0, watchdog = null;

function openSocket(resumeId) {
  const s = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/sweep" + (resumeId ? "?resume=" + encodeURIComponent(resumeId) : ""));
  s.binaryType = "arraybuffer";
  // binary messages are the agent's voice (PCM16 24 kHz); text messages are JSON
  s.onmessage = (e) => {
    lastMsg = Date.now(); retries = 0;
    if (e.data instanceof ArrayBuffer) { player.port.postMessage(e.data, [e.data]); return; }
    onServer(JSON.parse(e.data));
  };
  s.onclose = () => { if (s === ws) dropped(); };
  s.onopen = () => { lastMsg = Date.now(); };
  ws = s;
  return s;
}

function dropped() {
  if (!sweeping || userEnded || !sweepId) { log("note", "connection closed"); stopCapture(); return; }
  if (++retries > 30) { log("note", "could not reconnect; tap Finish sweep or start again"); stopCapture(); finishRecording(); return; }
  if (retries === 1) log("note", "network dropped, reconnecting… keep filming");
  setTimeout(() => { if (sweeping && !userEnded) openSocket(sweepId); }, 2000);
}
let lastRole = null, lastLine = null;

function log(role, text) {
  // transcripts arrive in fragments: append to the current line while the speaker is the same
  if (role === lastRole && lastLine && role !== "note") { lastLine.textContent += text; }
  else { lastLine = document.createElement("div"); lastLine.className = role; lastLine.textContent = (role === "agent" ? "Agent: " : role === "user" ? "You: " : "• ") + text; $("log").prepend(lastLine); }
  lastRole = role;
}

function b64(buf) {
  let s = ""; const b = new Uint8Array(buf);
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
  return btoa(s);
}

async function start() {
  $("start").disabled = true;
  // Create both audio contexts synchronously inside the tap. Created later (after the awaits below),
  // Android Chrome can leave them "suspended": the mic worklet then never runs and no speech is sent.
  playCtx = new AudioContext();
  recCtx = new AudioContext();
  const resumed = Promise.all([playCtx.resume(), recCtx.resume()]);
  keepAwake();
  stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } },
    audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
  });
  $("cam").srcObject = stream;

  await resumed;
  // audio out
  await playCtx.audioWorklet.addModule("/web/pcm-player-processor.js?v=7");
  player = new AudioWorkletNode(playCtx, "pcm-player", { outputChannelCount: [2] });
  player.connect(playCtx.destination);
  player.port.onmessage = (e) => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "stats", data: e.data })); };

  // websocket
  openSocket(null);
  await new Promise((r) => ws.addEventListener("open", r, { once: true }));
  watchdog = setInterval(() => {
    if (sweeping && !userEnded && ws && ws.readyState === 1 && Date.now() - lastMsg > 12000) {
      const dead = ws; dead.onclose = null; try { dead.close(); } catch (e) {}
      dropped();
    }
  }, 3000);
  ws.send(JSON.stringify({ type: "hello", device: navigator.userAgent,
                           audio: { rec: recCtx.state, play: playCtx.state, rate: recCtx.sampleRate } }));
  if (recCtx.state !== "running") log("note", "microphone audio is " + recCtx.state + "; tap the screen once");
  document.body.addEventListener("click", () => { recCtx.resume(); playCtx.resume(); });

  // audio in
  await recCtx.audioWorklet.addModule("/web/pcm-recorder-processor.js");
  const micNode = new AudioWorkletNode(recCtx, "pcm-recorder");
  recCtx.createMediaStreamSource(stream).connect(micNode);
  let pending = [];
  micNode.port.onmessage = (e) => {
    pending.push(e.data);
    const n = pending.reduce((a, x) => a + x.length, 0);
    if (n >= 1600) { // ~100 ms chunks
      const pcm = new Int16Array(n); let o = 0;
      for (const f of pending) for (let i = 0; i < f.length; i++) pcm[o++] = Math.max(-1, Math.min(1, f[i])) * 0x7fff;
      pending = [];
      if (ws.readyState === 1) wsSend(1, pcm.buffer);  // voice: always sent at once
    }
  };

  // upload speed: what actually left the phone each second (only trusted while the socket was backed up)
  setInterval(() => {
    if (!ws || ws.readyState !== 1) return;
    const buf = ws.bufferedAmount, drained = (sentTotal - lastSentTotal) - (buf - lastBuffered);
    if (buf > 0 || lastBuffered > 0) upRate = 0.6 * upRate + 0.4 * Math.max(drained, 4000);
    else upRate = Math.min(upRate * 1.15, 4e6);  // link idle: probe upwards
    lastSentTotal = sentTotal; lastBuffered = buf;
  }, 1000);

  // camera frames, sized to the upload: voice needs ~33 kB/s, photos get most of what is left
  const canvas = document.createElement("canvas");
  frameTimer = setInterval(() => {
    const v = $("cam");
    if (!v.videoWidth || ws.readyState !== 1) return;
    const budget = Math.max(8000, (upRate - 40000) * 0.8);     // bytes per second for photos
    const every = budget < 60000 ? 1000 : 1000 / FRAME_FPS;      // slow link: one photo a second at most
    if (performance.now() - lastFrameAt < every - 50) return;
    if (ws.bufferedAmount > 4096) {                              // something still waiting: voice goes first
      skipped++;
      if (skipped >= 6 && !slowNoted) { slowNoted = true; log("note", "slow upload: sending smaller photos so your voice gets through. Hold the phone closer to the books."); }
      return;
    }
    lastFrameAt = performance.now();
    const scale = Math.min(1, frameW / v.videoWidth);
    canvas.width = Math.round(v.videoWidth * scale); canvas.height = Math.round(v.videoHeight * scale);
    canvas.getContext("2d").drawImage(v, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(async (blob) => {
      if (!blob || ws.readyState !== 1 || ws.bufferedAmount > 4096) return;
      wsSend(2, await blob.arrayBuffer());
      // next photo's width: aim for a photo that leaves the phone within its time slot
      const target = budget * every / 1000;
      const k = Math.sqrt(target / blob.size);
      frameW = Math.round(Math.max(640, Math.min(FRAME_MAX_W, frameW * Math.min(1.15, Math.max(0.6, k)))));
    }, "image/jpeg", 0.72);
  }, 100);

  $("end").disabled = false;
  $("q").textContent = "live";
  // record the whole take (camera + live inventory + both voices) for the demo video
  // Off by default: on the test phone (Android 10) encoding the recording starved the sweep itself
  // (13:52: 3 photos and 9 s of voice reached the server in 36 s). Opt in with ?rec=1 on a faster phone.
  if (new URLSearchParams(location.search).get("rec") === "1")
  try { rec = startRecording({ video: $("cam"), stream, playCtx, player }); $("rec").hidden = false; }
  catch (e) { log("note", "recording not available on this phone: " + e.message); }
}

// Keep the screen on for the whole sweep: if it turns off, Android stops the camera and mic,
// and Gemini closes the session for "client inactivity" (seen 12:32 at 100 s).
let wakeLock = null, sweeping = false;
async function keepAwake() {
  sweeping = true;
  try { if ("wakeLock" in navigator) wakeLock = await navigator.wakeLock.request("screen"); }
  catch (e) { log("note", "could not keep the screen on: " + e.message); }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && sweeping) keepAwake();
  else if (document.visibilityState === "hidden" && sweeping) log("note", "page went to the background: keep this page open during the sweep");
});

function stopCapture() {
  sweeping = false;
  if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; }
  clearInterval(frameTimer); clearInterval(watchdog);
  if (stream) stream.getVideoTracks().forEach((t) => t.stop());
  $("end").disabled = true;
}

async function finishRecording() {
  if (!rec || recDone) return;
  recDone = true; $("recstop").hidden = true;
  $("recmsg").textContent = "saving recording…";
  const blob = await rec.stop();
  const name = "sweep-" + (sweepId || "take") + ".webm";
  const a = $("recdl"); a.href = URL.createObjectURL(blob); a.download = name; a.hidden = false;
  a.textContent = `Save recording to phone (${(blob.size / 1048576).toFixed(0)} MB)`;
  if (!sweepId) { $("recmsg").textContent = ""; return; }
  // also keep a copy on the server next to the sweep, so nothing depends on the phone
  const x = new XMLHttpRequest();
  x.open("POST", "/api/recording/" + encodeURIComponent(sweepId));
  x.upload.onprogress = (e) => { if (e.lengthComputable) $("recmsg").textContent = `uploading recording ${Math.round(100 * e.loaded / e.total)}%`; };
  x.onload = () => { $("recmsg").textContent = x.status === 200 ? "recording saved on the server too" : "upload failed (" + x.status + "): use Save recording"; };
  x.onerror = () => { $("recmsg").textContent = "upload failed: use Save recording"; };
  x.send(blob);
}

function onServer(m) {
  if (rec) rec.on(m);
  switch (m.type) {
    case "audio": {
      const bin = atob(m.data); const buf = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
      player.port.postMessage(buf.buffer, [buf.buffer]);
      break;
    }
    case "interrupted": player.port.postMessage("flush"); break;
    case "reply_end": player.port.postMessage("end"); break;
    case "transcript": log(m.role, m.text); break;
    case "note": log("note", m.text); break;
    case "status": if (m.sweep_id) sweepId = m.sweep_id; log("note", m.text); break;
    case "ping": break;
    case "ended": userEnded = true; log("note", "sweep closed, building the packet…"); stopCapture(); break;
    case "locale": log("note", `Locale set: ${m.country} / ${m.currency}`); break;
    case "quality": {
      const q = $("q");
      q.className = m.problems.length ? "bad" : "ok";
      q.textContent = m.problems.length ? m.problems.join(", ") : `sharp ${Math.round(m.blur)}`;
      break;
    }
    case "inventory": {
      $("nb").textContent = m.books; $("nr").textContent = m.readable; $("ni").textContent = m.items.length;
      $("titles").innerHTML = ""; m.titles.slice().reverse().forEach((t) => { const li = document.createElement("li"); li.textContent = t; $("titles").append(li); });
      $("items").innerHTML = ""; m.items.slice().reverse().forEach((t) => { const li = document.createElement("li"); li.textContent = t; $("items").append(li); });
      break;
    }
    case "packet": {
      $("packet").hidden = false; $("psum").textContent = m.summary.replace("[packet ready] ", "");
      $("plink").href = m.url; $("pjson").href = m.json; stopCapture();
      // keep recording while the agent reads the summary out, then stop by itself
      if (rec && !recDone) { $("recstop").hidden = false; setTimeout(finishRecording, 30000); }
      break;
    }
  }
}

$("start").onclick = () => start().catch((e) => { log("note", "could not start: " + e.name + ": " + e.message); if (window.reportErr) window.reportErr("start failed: " + e.name + ": " + e.message); $("start").disabled = false; });
// typed fallback for a noisy room: goes to the agent as the policyholder's words
$("say").onsubmit = (e) => {
  e.preventDefault();
  const v = $("sayt").value.trim();
  if (!v || !ws || ws.readyState !== 1) return;
  ws.send(JSON.stringify({ type: "text", data: v }));
  log("user", v + " (typed)"); $("sayt").value = "";
};
$("end").onclick = () => { userEnded = true; if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "end" })); log("note", "finishing sweep…"); stopCapture(); };
$("recstop").onclick = (e) => { e.preventDefault(); finishRecording(); };
