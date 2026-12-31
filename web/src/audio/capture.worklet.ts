/** Collects the microphone into 20 ms chunks and hands them to the page. */
class Capture extends AudioWorkletProcessor {
  private readonly size = Math.round(sampleRate / 50);
  private chunk = new Float32Array(this.size);
  private filled = 0;

  process(inputs: Float32Array[][]): boolean {
    const input = inputs[0]?.[0];
    if (!input) return true;
    let read = 0;
    while (read < input.length) {
      const count = Math.min(this.size - this.filled, input.length - read);
      this.chunk.set(input.subarray(read, read + count), this.filled);
      this.filled += count;
      read += count;
      if (this.filled === this.size) {
        this.port.postMessage(this.chunk, [this.chunk.buffer]);
        this.chunk = new Float32Array(this.size);
        this.filled = 0;
      }
    }
    return true;
  }
}

registerProcessor("capture", Capture);
