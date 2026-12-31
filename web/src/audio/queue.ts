/** Holds converted audio until it is played. Runs inside the audio thread. */
export class PlaybackQueue {
  private chunks: { samples: Float32Array; capturedMs: number; offset: number }[] = [];
  private queued = 0;
  private playing = false;
  private hold: number;
  underflows = 0;

  constructor(
    private readonly rate: number,
    startMs = 40,
    private readonly maxHoldMs = 200,
    /** Audio waiting beyond the hold by more than this is skipped, so delay cannot build up. */
    private readonly slackMs = 400,
  ) {
    this.hold = this.samples(startMs);
  }

  private samples(ms: number): number {
    return Math.round((ms * this.rate) / 1000);
  }

  get waitingMs(): number {
    return (this.queued * 1000) / this.rate;
  }

  push(samples: Float32Array, capturedMs: number): void {
    this.chunks.push({ samples, capturedMs, offset: 0 });
    this.queued += samples.length;
    while (this.chunks.length > 1 && this.queued > this.hold + this.samples(this.slackMs)) {
      const oldest = this.chunks.shift()!;
      this.queued -= oldest.samples.length - oldest.offset;
    }
  }

  clear(): void {
    this.chunks = [];
    this.queued = 0;
    this.playing = false;
  }

  /** Fill `out`. Returns the capture time of a chunk that starts playing now, if one does. */
  pull(out: Float32Array): number | null {
    out.fill(0);
    if (!this.playing) {
      if (this.queued === 0 || this.queued < this.hold) return null;
      this.playing = true;
    }
    let started: number | null = null;
    let written = 0;
    while (written < out.length) {
      const chunk = this.chunks[0];
      if (!chunk) {
        // Ran dry: wait for a little more next time, so the same hiccup is not heard again.
        this.playing = false;
        this.underflows += 1;
        this.hold = Math.min(this.hold + this.samples(20), this.samples(this.maxHoldMs));
        break;
      }
      if (chunk.offset === 0) started = chunk.capturedMs;
      const count = Math.min(out.length - written, chunk.samples.length - chunk.offset);
      out.set(chunk.samples.subarray(chunk.offset, chunk.offset + count), written);
      chunk.offset += count;
      written += count;
      this.queued -= count;
      if (chunk.offset === chunk.samples.length) this.chunks.shift();
    }
    return started;
  }
}
