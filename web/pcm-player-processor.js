// Adapted from the reference app (Apache-2.0, Google LLC): ring buffer player for 24 kHz PCM16 from the model.
// Changes: resamples 24 kHz to the device rate; 'flush' clears the buffer when the user interrupts; and an ADAPTIVE
// jitter buffer. On library Wi-Fi the phone measured 11 breaks in one minute, 3 ms to 1.8 s long: the network stalls
// the agent's audio mid-sentence. Gemini sends speech ~7x faster than real time, so holding back a second of it costs
// little on a good link. Each break grows the hold-back by the gap it saw (up to 3 s), so the voice goes smooth after
// the first stall or two instead of breaking all session.
class PCMPlayer extends AudioWorkletProcessor {
  constructor() {
    super();
    this.size = 24000 * 180;
    this.buf = new Float32Array(this.size);
    this.w = 0;
    this.r = 0;
    this.step = 24000 / sampleRate;
    this.frac = 0;
    this.hold = 2.0;      // seconds queued before playback (re)starts
    this.replyDone = false; // the server said the whole reply has been sent
    this.playing = false;
    this.lastIn = 0;      // currentFrame when the last chunk arrived
    this.dryAt = -1;
    this.breaks = 0;
    this.port.onmessage = (e) => {
      if (e.data === "flush") { this.r = this.w; this.playing = false; this.dryAt = -1; return; }
      if (e.data === "end") { this.replyDone = true; return; }
      this.replyDone = false;
      if (this.dryAt >= 0 && currentFrame - this.dryAt < sampleRate * 3) {
        // ran dry mid-reply: count it and hold back more from now on
        const gap = (currentFrame - this.dryAt) / sampleRate;
        this.breaks++;
        this.hold = Math.min(3.0, this.hold + gap + 0.3);
        this.port.postMessage({ underruns: this.breaks, gap_ms: Math.round(1000 * gap), hold_ms: Math.round(1000 * this.hold) });
      }
      this.dryAt = -1;
      this.lastIn = currentFrame;
      const s = new Int16Array(e.data);
      for (let i = 0; i < s.length; i++) {
        this.buf[this.w] = s[i] / 32768;
        this.w = (this.w + 1) % this.size;
        if (this.w === this.r) this.r = (this.r + 1) % this.size;
      }
    };
  }
  queued() { return ((this.w - this.r + this.size) % this.size) / 24000; }
  process(_, outputs) {
    const out = outputs[0];
    if (!this.playing) {
      const q = this.queued();
      // play once enough is held back, or the whole reply is here (a short reply plays complete, no gaps), or
      // nothing has arrived for a second (end marker lost)
      if (q > 0 && (q >= this.hold || this.replyDone || currentFrame - this.lastIn > sampleRate * 1.0)) this.playing = true;
      else { for (const ch of out) ch.fill(0); return true; }
    }
    for (let i = 0; i < out[0].length; i++) {
      const v = this.r !== this.w ? this.buf[this.r] : 0;
      for (const ch of out) ch[i] = v;
      if (this.r !== this.w) {
        this.frac += this.step;
        while (this.frac >= 1 && this.r !== this.w) { this.r = (this.r + 1) % this.size; this.frac -= 1; }
      }
    }
    if (this.r === this.w) { this.playing = false; if (!this.replyDone) this.dryAt = currentFrame; }
    return true;
  }
}
registerProcessor("pcm-player", PCMPlayer);
