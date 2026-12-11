// Adapted from the reference app (Apache-2.0, Google LLC). Change: resamples from the device rate
// (iOS Safari runs at 44.1/48 kHz and ignores requested rates) down to 16 kHz before posting.
class PCMRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.acc = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) {
      const out = [];
      for (; this.acc < ch.length; this.acc += this.ratio) out.push(ch[Math.floor(this.acc)]);
      this.acc -= ch.length;
      this.port.postMessage(new Float32Array(out));
    }
    return true;
  }
}
registerProcessor("pcm-recorder", PCMRecorder);
