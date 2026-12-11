// In-app recording of the whole take, for the demo video: the camera view with the live inventory drawn on top,
// the policyholder's microphone and the agent's voice mixed together, ending on the claim-packet summary.
// Recorded on the phone (no upload during the sweep, so it never competes with the agent's voice on weak Wi-Fi);
// afterwards it can be saved on the phone and is uploaded to the server next to the sweep.

const W = 720;            // layout width; the video itself is encoded at OUT_W
const OUT_W = 540;        // kept small: encoding on an older phone made the agent voice stutter
const FPS = 12;

function pickMime() {
  for (const t of ["video/webm;codecs=vp8,opus", "video/webm;codecs=vp9,opus", "video/webm", "video/mp4"]) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(t)) return t;
  }
  return "";
}

function wrap(ctx, text, maxW) {
  const words = String(text).split(/\s+/); const lines = []; let line = "";
  for (const w of words) {
    const t = line ? line + " " + w : w;
    if (ctx.measureText(t).width > maxW && line) { lines.push(line); line = w; } else line = t;
  }
  if (line) lines.push(line);
  return lines;
}

export function startRecording({ video, stream, playCtx, player }) {
  const state = { books: 0, readable: 0, items: 0, titles: [], itemNames: [], agent: "", user: "", note: "", noteAt: 0,
                  wall: "", wallAt: 0, packet: "", status: "", lastRole: "" };
  const t0 = performance.now();
  const canvas = document.createElement("canvas");
  const vw = video.videoWidth || 1280, vh = video.videoHeight || 720;
  const layoutH = Math.round(W * vh / vw / 2) * 2;
  canvas.width = OUT_W; canvas.height = Math.round(OUT_W * vh / vw / 2) * 2;
  const ctx = canvas.getContext("2d");
  ctx.scale(OUT_W / W, canvas.height / layoutH);  // draw in 720-wide layout units

  // audio: agent voice (player output) + microphone, mixed in the playback context
  const dest = playCtx.createMediaStreamDestination();
  player.connect(dest);
  const mic = playCtx.createMediaStreamSource(new MediaStream(stream.getAudioTracks()));
  const micGain = playCtx.createGain(); micGain.gain.value = 1.0;
  mic.connect(micGain).connect(dest);

  const out = new MediaStream([...canvas.captureStream(FPS).getVideoTracks(), ...dest.stream.getAudioTracks()]);
  const mime = pickMime();
  const rec = new MediaRecorder(out, { mimeType: mime || undefined, videoBitsPerSecond: 1_000_000, audioBitsPerSecond: 64_000 });
  const chunks = [];
  rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
  rec.start(1000);

  let frozen = null;  // last camera image, kept on screen after the camera is switched off at the end
  let running = true;
  function draw() {
    if (!running) return;
    const H = layoutH, now = performance.now();
    if (video.readyState >= 2 && video.videoWidth) { ctx.drawImage(video, 0, 0, W, H); }
    else if (frozen) ctx.putImageData(frozen, 0, 0);
    else { ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, H); }
    if (video.readyState >= 2 && video.videoWidth && (now | 0) % 10 === 0) { try { frozen = ctx.getImageData(0, 0, canvas.width, canvas.height); } catch (e) {} }

    // top bar: REC + clock + wall flash
    const s = Math.floor((now - t0) / 1000);
    ctx.fillStyle = "#000a"; ctx.fillRect(0, 0, W, 40);
    ctx.fillStyle = "#f0525a"; ctx.beginPath(); ctx.arc(20, 20, 8, 0, 7); ctx.fill();
    ctx.fillStyle = "#fff"; ctx.font = "bold 20px system-ui,sans-serif";
    ctx.fillText(`REC ${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`, 36, 27);
    ctx.font = "16px system-ui,sans-serif"; ctx.fillStyle = "#cfd6de";
    ctx.fillText("Library contents claim — live sweep", 170, 27);
    if (state.wall && now - state.wallAt < 4000) {
      ctx.fillStyle = "#3ecf8e"; ctx.fillRect(W / 2 - 150, 54, 300, 44);
      ctx.fillStyle = "#06210f"; ctx.font = "bold 24px system-ui,sans-serif";
      ctx.textAlign = "center"; ctx.fillText(state.wall.toUpperCase() + " MARKED", W / 2, 84); ctx.textAlign = "left";
    }

    // bottom panel: live inventory + conversation
    const ph = Math.min(Math.round(H * 0.45), 400), y0 = H - ph;
    ctx.fillStyle = "#000c"; ctx.fillRect(0, y0, W, ph);
    let y = y0 + 28;
    ctx.fillStyle = "#3ecf8e"; ctx.font = "bold 26px system-ui,sans-serif";
    ctx.fillText(`Inventory (live): ${state.books} books · ${state.readable} readable · ${state.items} other items`, 12, y);
    y += 30; ctx.font = "20px system-ui,sans-serif"; ctx.fillStyle = "#eef0f3";
    const latest = state.titles.slice(-4).reverse();
    if (latest.length) { for (const t of wrap(ctx, "Books: " + latest.join(" · "), W - 24).slice(0, 2)) { ctx.fillText(t, 12, y); y += 25; } }
    const its = state.itemNames.slice(-3).reverse();
    if (its.length) { for (const t of wrap(ctx, "Items: " + its.join(" · "), W - 24).slice(0, 1)) { ctx.fillText(t, 12, y); y += 25; } }
    y += 6;
    if (state.packet) {
      ctx.fillStyle = "#f5a524"; ctx.font = "bold 22px system-ui,sans-serif";
      for (const t of wrap(ctx, "CLAIM PACKET READY: " + state.packet, W - 24).slice(0, 6)) { ctx.fillText(t, 12, y); y += 27; }
    } else {
      ctx.font = "21px system-ui,sans-serif";
      if (state.agent) { ctx.fillStyle = "#9ecbff"; for (const t of wrap(ctx, "Agent: " + state.agent, W - 24).slice(-3)) { ctx.fillText(t, 12, y); y += 26; } }
      if (state.user) { ctx.fillStyle = "#e8e8e8"; for (const t of wrap(ctx, "You: " + state.user, W - 24).slice(-1)) { ctx.fillText(t, 12, y); y += 26; } }
      if (state.status) { ctx.fillStyle = "#f5a524"; ctx.fillText(state.status, 12, Math.min(y + 4, H - 10)); }
    }
    setTimeout(() => requestAnimationFrame(draw), 1000 / FPS - 5);
  }
  requestAnimationFrame(draw);

  return {
    // fed every server message
    on(m) {
      switch (m.type) {
        case "inventory": state.books = m.books; state.readable = m.readable; state.items = m.items.length;
          state.titles = m.titles.slice(); state.itemNames = m.items.slice(); break;
        case "transcript":
          if (m.role === "agent") { state.agent = state.lastRole === "agent" ? (state.agent + m.text).slice(-240) : m.text; }
          else if (m.role === "user") { state.user = state.lastRole === "user" ? (state.user + m.text).slice(-120) : m.text; }
          state.lastRole = m.role; break;
        case "note": if (/^Wall marked: /.test(m.text)) { state.wall = m.text.replace("Wall marked: ", ""); state.wallAt = performance.now(); } break;
        case "status": state.status = m.text === "connected" ? "" : m.text; break;
        case "packet": state.packet = (m.summary || "").replace("[packet ready] ", ""); state.status = ""; break;
      }
    },
    get recording() { return rec.state === "recording"; },
    canvas,
    stop() {
      return new Promise((resolve) => {
        if (rec.state === "inactive") { running = false; resolve(new Blob(chunks, { type: mime || "video/webm" })); return; }
        rec.onstop = () => { running = false; try { player.disconnect(dest); } catch (e) {} resolve(new Blob(chunks, { type: mime || "video/webm" })); };
        rec.stop();
      });
    },
  };
}
