// Microphone capture -> 16 kHz mono Int16 PCM chunks (used for analysis upload and enrolment).
// Separate from the WebRTC call: WebRTC carries audio peer-to-peer; this copy goes to the laptop.
const WORKLET_SRC = `
class Tap extends AudioWorkletProcessor {
  process(inputs) { const ch = inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true; }
}
registerProcessor('tap', Tap);`;

class PcmCapture {
  constructor(stream, onChunk, chunkMs = 250) {
    this.stream = stream; this.onChunk = onChunk; this.chunkMs = chunkMs;
    this.pending = []; this.pendingLen = 0; this.carry = 0;
  }
  async start() {
    this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const url = URL.createObjectURL(new Blob([WORKLET_SRC], { type: 'application/javascript' }));
    await this.ctx.audioWorklet.addModule(url);
    this.src = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, 'tap');
    const ratio = this.ctx.sampleRate / 16000;
    const target = Math.round(16000 * this.chunkMs / 1000);
    this.node.port.onmessage = (e) => {
      const x = e.data;
      // simple anti-aliased decimation: average the input samples that fall into each output sample
      let pos = this.carry;
      while (pos + ratio <= x.length) {
        let s = 0; const a = Math.floor(pos), b = Math.floor(pos + ratio);
        for (let i = a; i < b; i++) s += x[i];
        this.pending.push(s / Math.max(1, b - a)); pos += ratio;
      }
      this.carry = pos - x.length;
      if (this.pending.length >= target) {
        const out = new Int16Array(this.pending.length);
        for (let i = 0; i < out.length; i++) out[i] = Math.max(-1, Math.min(1, this.pending[i])) * 32767;
        this.pending = [];
        this.onChunk(out);
      }
    };
    this.src.connect(this.node);
    // keep the graph alive without playing anything
    const mute = this.ctx.createGain(); mute.gain.value = 0; this.node.connect(mute).connect(this.ctx.destination);
    if (this.ctx.state === 'suspended') await this.ctx.resume();
  }
  stop() { try { this.src.disconnect(); this.node.disconnect(); this.ctx.close(); } catch (e) {} }
}

async function getMic() {
  if (!window.isSecureContext || !navigator.mediaDevices) {
    throw new Error('This page is not a secure context (HTTPS). Microphone access is blocked by the browser. Open the https:// address shown by the launcher.');
  }
  return navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
}

async function recordPcm(seconds) {
  const stream = await getMic();
  const chunks = [];
  const cap = new PcmCapture(stream, (c) => chunks.push(c));
  await cap.start();
  await new Promise((r) => setTimeout(r, seconds * 1000));
  cap.stop(); stream.getTracks().forEach((t) => t.stop());
  const n = chunks.reduce((a, c) => a + c.length, 0);
  const all = new Int16Array(n); let o = 0;
  for (const c of chunks) { all.set(c, o); o += c.length; }
  return all;
}
