/**
 * Minimal AudioWorkletProcessor that captures mono Float32 PCM frames off the
 * main UI thread so React re-renders and VU metering never cause dropouts or clicks.
 */
class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._active = true;
    this.port.onmessage = (event) => {
      if (event.data && event.data.type === 'stop') {
        this._active = false;
      }
    };
  }

  process(inputs) {
    if (!this._active) {
      return false;
    }
    const input = inputs[0];
    if (input && input[0] && input[0].length > 0) {
      // Transfer a copy so the audio thread never shares mutable memory with JS.
      const copy = new Float32Array(input[0]);
      this.port.postMessage(copy.buffer, [copy.buffer]);
    }
    return true;
  }
}

registerProcessor('pcm-capture-processor', PcmCaptureProcessor);
