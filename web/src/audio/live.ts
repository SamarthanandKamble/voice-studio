/** One live session: microphone, connection to the engine, and playback. Knows nothing of React. */
import { type CallHears, CallOutput, isVirtual, loadNotices, type NoticeLanguage } from "./call";
import captureUrl from "./capture.worklet.ts?worker&url";
import { readConvertedFrame, toWav, writeMicFrame } from "./frames";
import type { PlaybackMessage, PlaybackReport } from "./playback.worklet";
import playbackUrl from "./playback.worklet.ts?worker&url";

export type Connection = "connecting" | "connected" | "reconnecting" | "closed";
export type Monitor = "converted" | "original" | "off";
export interface Metrics {
  compute_ms: number | null;
  real_time_factor: number | null;
  buffer_ms: number;
  dropped_chunks: number;
  finding_pitch: boolean;
}
export interface Heard {
  verdict: string;
  seconds: number;
  total_seconds: number | null;
}
type EngineEvent =
  | { type: "ready"; session_id: string; resumed: boolean; profile_id: string | null; learning: boolean }
  | { type: "target_loading" | "target_ready"; profile_id: string | null }
  | { type: "voice_ended"; reason: string }
  | { type: "learning"; on: boolean }
  | { type: "error"; message: string }
  | ({ type: "metrics" } & Metrics)
  | ({ type: "heard" } & Heard);

export interface LiveHandlers {
  connection(state: Connection): void;
  target(state: { loading: boolean; profileId: string | null }): void;
  metrics(metrics: Metrics): void;
  latency(ms: number, underflows: number): void;
  learning(on: boolean): void;
  heard(heard: Heard): void;
  problem(message: string): void;
  ended(message: string | null): void;
  /** The call is hearing the AI notice, and not yet the converted voice. */
  notice(playing: boolean): void;
}
export interface Sample {
  original: Blob;
  converted: Blob;
}

interface Recording {
  original: Float32Array[];
  converted: Float32Array[];
  /** When the sample began and ended. Converted audio arrives later, so it is matched by time. */
  from: number;
  to: number;
  complete: () => void;
}

const RETRY_MS = [300, 700, 1500, 3000, 5000];
/** Refusals from the engine that trying again will not change. */
const FINAL_CODES = new Set([4400, 4401, 4403, 4409]);

/** Not in every browser, so not in the standard types either. */
type SwitchableContext = AudioContext & { setSinkId?: (deviceId: string) => Promise<void> };

export const callsSupported = () => "setSinkId" in AudioContext.prototype;

class VirtualMicrophoneError extends Error {}

export function microphoneProblem(error: unknown): string {
  if (error instanceof VirtualMicrophoneError) {
    return "The virtual microphone is for the meeting app. Choose your real microphone here.";
  }
  const name = error instanceof DOMException ? error.name : "";
  if (name === "NotAllowedError") {
    return "The microphone is blocked. Allow it for this page in your browser, then try again.";
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return "That microphone was not found. Connect one or choose another.";
  }
  if (name === "NotReadableError") return "Another app is using the microphone.";
  return "The microphone could not be started.";
}

export class LiveSession {
  private socket: WebSocket | null = null;
  private sessionId: string | null = null;
  private sequence = 0;
  private attempt = 0;
  private retry: number | undefined;
  private wanted: string | null = null;
  private current: string | null = null;
  private lastError: string | null = null;
  private stopped = false;
  private recording: Recording | null = null;
  private lastLatencySent = 0;
  private readonly began = performance.now();
  private call: { output: CallOutput; hears: CallHears; headphones: HTMLAudioElement } | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  /** Everything the wearer hears. Goes to the default device, also during a call. */
  private readonly headphones: GainNode;

  readonly input: AnalyserNode;
  readonly output: AnalyserNode;

  private constructor(
    private readonly context: AudioContext,
    private readonly stream: MediaStream,
    private readonly player: AudioWorkletNode,
    private readonly originalGain: GainNode,
    private readonly convertedGain: GainNode,
    private readonly on: LiveHandlers,
  ) {
    this.headphones = context.createGain();
    this.input = context.createAnalyser();
    this.output = context.createAnalyser();
    for (const analyser of [this.input, this.output]) analyser.fftSize = 1024;
  }

  static async start(deviceId: string | null, on: LiveHandlers): Promise<LiveSession> {
    // The browser's own clean-up changes the voice, which hurts both learning and conversion.
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
        channelCount: 1,
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
      },
    });
    let context = new AudioContext({ sampleRate: 48_000, latencyHint: "interactive" });
    try {
      let source: MediaStreamAudioSourceNode;
      try {
        source = context.createMediaStreamSource(stream);
      } catch {
        // Firefox only accepts a microphone at the rate the device itself uses.
        void context.close();
        context = new AudioContext({ latencyHint: "interactive" });
        source = context.createMediaStreamSource(stream);
      }
      await Promise.all([
        context.audioWorklet.addModule(captureUrl),
        context.audioWorklet.addModule(playbackUrl),
      ]);
      await context.resume();
      const label = stream.getAudioTracks()[0]?.label ?? "";
      if (isVirtual(label)) throw new VirtualMicrophoneError();
      const player = new AudioWorkletNode(context, "playback", {
        numberOfInputs: 0,
        outputChannelCount: [2],
      });
      const session = new LiveSession(
        context, stream, player, new GainNode(context, { gain: 0 }), new GainNode(context), on,
      );
      session.connectAudio(source);
      session.connect();
      return session;
    } catch (error) {
      stream.getTracks().forEach((track) => track.stop());
      void context.close();
      throw error;
    }
  }

  private connectAudio(source: MediaStreamAudioSourceNode): void {
    const capture = new AudioWorkletNode(this.context, "capture", { numberOfOutputs: 0 });
    this.source = source;
    source.connect(this.input).connect(capture);
    source.connect(this.originalGain).connect(this.headphones);
    this.player.connect(this.output).connect(this.convertedGain).connect(this.headphones);
    this.headphones.connect(this.context.destination);
    capture.port.onmessage = ({ data }: MessageEvent<Float32Array>) => this.send(data);
    this.player.port.onmessage = ({ data }: MessageEvent<PlaybackReport>) => this.played(data);
    this.stream.getAudioTracks()[0]?.addEventListener("ended", () => {
      this.stop("The microphone was disconnected.");
    });
  }

  private now(): number {
    return performance.now() - this.began;
  }

  // -- connection ----------------------------------------------------------------------------

  private connect(): void {
    this.on.connection(this.sessionId ? "reconnecting" : "connecting");
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}/api/live`);
    socket.binaryType = "arraybuffer";
    this.socket = socket;
    socket.onopen = () =>
      this.tell({ type: "start", sample_rate: this.context.sampleRate, resume: this.sessionId });
    socket.onmessage = ({ data }: MessageEvent<string | ArrayBuffer>) => {
      if (typeof data === "string") this.handle(JSON.parse(data) as EngineEvent);
      else this.receive(data);
    };
    socket.onclose = ({ code }) => {
      if (this.stopped || this.socket !== socket) return;
      if (FINAL_CODES.has(code) || this.attempt >= RETRY_MS.length) {
        this.stop(
          code === 4401
            ? "You were signed out. Sign in again."
            : (this.lastError ?? "The connection to the engine was lost. Check that it is running."),
        );
        return;
      }
      this.on.connection("reconnecting");
      this.retry = window.setTimeout(() => this.connect(), RETRY_MS[this.attempt++]);
    };
  }

  private tell(message: object): void {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify(message));
  }

  private handle(event: EngineEvent): void {
    switch (event.type) {
      case "ready":
        this.sessionId = event.session_id;
        this.attempt = 0;
        this.lastError = null;
        this.current = event.profile_id;
        this.on.connection("connected");
        this.on.learning(event.learning);
        // After a lost session, or a choice made while offline, ask for the voice again.
        if (event.profile_id !== this.wanted) this.setTarget(this.wanted);
        break;
      case "target_loading":
        // The new voice may be heard a moment before `target_ready`, so the call is muted now.
        if (event.profile_id !== this.current) this.call?.output.set(this.call.hears, null);
        this.on.target({ loading: true, profileId: event.profile_id });
        break;
      case "target_ready":
        this.current = event.profile_id;
        if (event.profile_id === null) this.silence();
        this.updateCall();
        this.on.target({ loading: false, profileId: event.profile_id });
        break;
      case "voice_ended":
        this.wanted = this.current = null;
        this.silence();
        this.updateCall();
        this.on.target({ loading: false, profileId: null });
        this.on.problem(event.reason);
        break;
      case "metrics":
        this.on.metrics(event);
        break;
      case "learning":
        this.on.learning(event.on);
        break;
      case "heard":
        this.on.heard(event);
        break;
      case "error":
        // A voice that could not be loaded leaves the one before it running.
        this.lastError = event.message;
        this.wanted = this.current;
        this.updateCall();
        this.on.target({ loading: false, profileId: this.current });
        this.on.problem(event.message);
        break;
    }
  }

  // -- audio ---------------------------------------------------------------------------------

  private send(samples: Float32Array): void {
    if (this.recording && this.now() < this.recording.to) this.recording.original.push(samples);
    const socket = this.socket;
    if (socket?.readyState !== WebSocket.OPEN || !this.sessionId) return;
    // The sequence still counts skipped chunks, so the engine knows audio is missing.
    const sequence = this.sequence++;
    if (socket.bufferedAmount > 200_000) return;
    socket.send(writeMicFrame(sequence, this.now(), samples));
  }

  private receive(data: ArrayBuffer): void {
    const frame = readConvertedFrame(data);
    const recording = this.recording;
    if (recording && frame.capturedMs >= recording.from) {
      if (frame.capturedMs < recording.to) recording.converted.push(frame.samples.slice());
      else recording.complete();
    }
    const message: PlaybackMessage = {
      type: "audio",
      samples: frame.samples,
      capturedMs: frame.capturedMs,
    };
    this.player.port.postMessage(message, [frame.samples.buffer]);
  }

  private played(report: PlaybackReport): void {
    if (report.playedCaptureMs === null) return;
    const device = (this.context.outputLatency || this.context.baseLatency || 0) * 1000;
    const latency = this.now() - report.playedCaptureMs + device;
    this.on.latency(latency, report.underflows);
    if (this.now() - this.lastLatencySent > 1000) {
      this.lastLatencySent = this.now();
      this.tell({ type: "latency", ms: Math.min(Math.max(latency, 0), 60_000) });
    }
  }

  // -- controls ------------------------------------------------------------------------------

  private silence(): void {
    this.player.port.postMessage({ type: "clear" } satisfies PlaybackMessage);
  }

  setTarget(profileId: string | null): void {
    this.wanted = profileId;
    this.tell({ type: "target", profile_id: profileId });
  }

  /** What is heard in the headphones. Original and converted never play together. */
  setMonitor(monitor: Monitor): void {
    const at = this.context.currentTime;
    this.originalGain.gain.setTargetAtTime(monitor === "original" ? 1 : 0, at, 0.01);
    this.convertedGain.gain.setTargetAtTime(monitor === "converted" ? 1 : 0, at, 0.01);
  }

  /**
   * Point the sound at a virtual microphone. The browser gives one page context one device, so the
   * call gets the direct path, with the least delay, and the headphones a second player.
   */
  async startCall(deviceId: string, hears: CallHears, language: NoticeLanguage): Promise<void> {
    if (this.call || !this.source) return;
    const context = this.context as SwitchableContext;
    if (!context.setSinkId) throw new Error("Open this page in Chrome or Edge to use it in calls.");
    const output = new CallOutput(context, await loadNotices(context, language), this.on.notice);
    const headphones = new Audio();
    const bridge = context.createMediaStreamDestination();
    headphones.srcObject = bridge.stream;
    this.headphones.disconnect();
    try {
      await context.setSinkId(deviceId);
      this.headphones.connect(bridge);
      await headphones.play();
    } catch (error) {
      this.headphones.disconnect();
      await context.setSinkId("");
      this.headphones.connect(context.destination);
      throw error;
    }
    output.connect(this.output, this.source);
    output.bus.connect(context.destination);
    this.call = { output, hears, headphones };
    this.updateCall();
  }

  setCall(hears: CallHears): void {
    if (!this.call) return;
    this.call.hears = hears;
    this.updateCall();
  }

  async stopCall(): Promise<void> {
    const call = this.call;
    if (!call) return;
    this.call = null;
    call.output.close();
    call.headphones.srcObject = null;
    this.headphones.disconnect();
    await (this.context as SwitchableContext).setSinkId?.("");
    this.headphones.connect(this.context.destination);
  }

  private updateCall(): void {
    this.call?.output.set(this.call.hears, this.current);
  }

  startSample(): void {
    this.recording = {
      original: [], converted: [], from: this.now(), to: Infinity, complete: () => undefined,
    };
  }

  /** Ends the sample, and waits a moment for the last of it to come back converted. */
  async finishSample(): Promise<Sample | null> {
    const recording = this.recording;
    if (!recording) return null;
    recording.to = this.now();
    await new Promise<void>((resolve) => {
      recording.complete = resolve;
      window.setTimeout(resolve, 3000);
    });
    this.recording = null;
    if (!recording.original.length || !recording.converted.length) return null;
    const rate = this.context.sampleRate;
    return {
      original: toWav(recording.original, rate),
      converted: toWav(recording.converted, rate, "AI-converted voice (Voice Studio)"),
    };
  }

  stop(message: string | null = null): void {
    if (this.stopped) return;
    this.stopped = true;
    window.clearTimeout(this.retry);
    this.call?.output.close();
    this.call = null;
    this.tell({ type: "stop" });
    this.socket?.close();
    this.stream.getTracks().forEach((track) => track.stop());
    void this.context.close();
    this.on.connection("closed");
    this.on.ended(message);
  }
}
