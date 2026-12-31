/** Takes the sound of a meeting that is open on this computer and sends it to the engine. */
import captureUrl from "./capture.worklet.ts?worker&url";
import { writeMicFrame } from "./frames";

export interface MeetingFriend {
  id: string;
  name: string;
  speech_seconds: number;
}
type MeetingEvent =
  | { type: "friends"; friends: MeetingFriend[] }
  | { type: "heard"; friend: string; seconds: number; speech_seconds: number }
  | { type: "ignored"; total_seconds: number }
  | { type: "error"; message: string };

export interface MeetingHandlers {
  friends(friends: MeetingFriend[]): void;
  heard(friend: string, speechSeconds: number): void;
  ignored(totalSeconds: number): void;
  ended(problem: string | null): void;
}

/** Chrome's own additions, which the standard types do not have yet. */
type ShareOptions = DisplayMediaStreamOptions & {
  systemAudio?: "include";
  selfBrowserSurface?: "exclude";
  audio: MediaTrackConstraints & { restrictOwnAudio?: boolean };
};

export class NoSoundError extends Error {}

export function shareProblem(error: unknown): string | null {
  if (error instanceof NoSoundError) {
    return "No sound was shared. Try again, and turn on the sound switch in the window where you choose what to share.";
  }
  if (error instanceof DOMException && error.name === "NotAllowedError") {
    // Closing the window without choosing is not a problem; the system refusing is.
    return /system/i.test(error.message)
      ? "This computer does not let the browser share. On a Mac, allow it in System Settings, Privacy & Security, Screen & System Audio Recording."
      : null;
  }
  return "The meeting’s sound could not be shared.";
}

export const meetingsSupported = () =>
  typeof navigator.mediaDevices?.getDisplayMedia === "function" && "setSinkId" in AudioContext.prototype;

export class MeetingCapture {
  private sequence = 0;
  private listening = false;
  private stopped = false;
  private problem: string | null = null;
  private readonly began = performance.now();
  paused = false;

  private constructor(
    private readonly stream: MediaStream,
    private readonly context: AudioContext,
    private readonly socket: WebSocket,
    readonly level: AnalyserNode,
    private readonly on: MeetingHandlers,
  ) {}

  static async start(on: MeetingHandlers): Promise<MeetingCapture> {
    const options: ShareOptions = {
      video: { frameRate: 1 }, // browsers share sound only together with a picture, dropped below
      audio: {
        echoCancellation: false, noiseSuppression: false, autoGainControl: false,
        restrictOwnAudio: true, // never learn from the voices this page itself plays
      },
      systemAudio: "include",
      selfBrowserSurface: "exclude",
    };
    const stream = await navigator.mediaDevices.getDisplayMedia(options);
    const context = new AudioContext({ sampleRate: 48_000 });
    try {
      const track = stream.getAudioTracks()[0];
      if (!track) throw new NoSoundError();
      for (const picture of stream.getVideoTracks()) picture.enabled = false;
      await context.audioWorklet.addModule(captureUrl);
      await context.resume();
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      const socket = new WebSocket(`${scheme}://${location.host}/api/meeting`);
      const capture = new MeetingCapture(
        stream, context, socket, new AnalyserNode(context, { fftSize: 1024 }), on,
      );
      const node = new AudioWorkletNode(context, "capture", {
        numberOfOutputs: 0, channelCount: 1, channelCountMode: "explicit",
      });
      context.createMediaStreamSource(new MediaStream([track])).connect(capture.level).connect(node);
      node.port.onmessage = ({ data }: MessageEvent<Float32Array>) => capture.send(data);
      for (const shared of stream.getTracks()) shared.addEventListener("ended", () => capture.stop());
      socket.onopen = () =>
        socket.send(JSON.stringify({ type: "start", sample_rate: context.sampleRate }));
      socket.onmessage = ({ data }: MessageEvent<string>) =>
        capture.handle(JSON.parse(data) as MeetingEvent);
      socket.onclose = ({ code }) => {
        const lost = code === 4401
          ? "You were signed out. Sign in again."
          : "The connection to the engine was lost, so learning stopped. Start it again.";
        capture.stop(capture.problem ?? (code === 1000 ? null : lost));
      };
      return capture;
    } catch (error) {
      stream.getTracks().forEach((track) => track.stop());
      void context.close();
      throw error;
    }
  }

  private handle(event: MeetingEvent): void {
    if (event.type === "friends") {
      this.listening = true;
      this.on.friends(event.friends);
    } else if (event.type === "heard") this.on.heard(event.friend, event.speech_seconds);
    else if (event.type === "ignored") this.on.ignored(event.total_seconds);
    else this.problem = event.message;
  }

  private send(samples: Float32Array): void {
    if (!this.listening || this.paused || this.socket.readyState !== WebSocket.OPEN) return;
    if (this.socket.bufferedAmount > 1_000_000) return;
    this.socket.send(writeMicFrame(this.sequence++, performance.now() - this.began, samples));
  }

  stop(problem: string | null = null): void {
    if (this.stopped) return;
    this.stopped = true;
    this.stream.getTracks().forEach((track) => track.stop());
    this.socket.close();
    void this.context.close();
    this.on.ended(problem);
  }
}
