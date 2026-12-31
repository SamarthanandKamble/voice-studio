import { PlaybackQueue } from "./queue";

export type PlaybackMessage =
  | { type: "audio"; samples: Float32Array; capturedMs: number }
  | { type: "clear" };
export type PlaybackReport = {
  playedCaptureMs: number | null;
  waitingMs: number;
  underflows: number;
};

class Playback extends AudioWorkletProcessor {
  private readonly queue = new PlaybackQueue(sampleRate);

  constructor() {
    super();
    this.port.onmessage = ({ data }: MessageEvent<PlaybackMessage>) => {
      if (data.type === "clear") this.queue.clear();
      else this.queue.push(data.samples, data.capturedMs);
    };
  }

  process(_inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
    const channels = outputs[0]!;
    const played = this.queue.pull(channels[0]!);
    for (const other of channels.slice(1)) other.set(channels[0]!);
    if (played !== null) {
      this.port.postMessage({
        playedCaptureMs: played,
        waitingMs: this.queue.waitingMs,
        underflows: this.queue.underflows,
      } satisfies PlaybackReport);
    }
    return true;
  }
}

registerProcessor("playback", Playback);
