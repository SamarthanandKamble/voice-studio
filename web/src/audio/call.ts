/**
 * Sends sound to a virtual microphone, which any meeting app can select.
 *
 * The rule kept here: people in the call never hear a converted voice before they have heard that
 * it is changed by AI. The notice plays first, again at every change of voice, and as a short
 * reminder every ten minutes for those who joined later.
 */
export type CallHears = "converted" | "original" | "nothing";
export type NoticeLanguage = "en" | "hi";
export interface Notices {
  start: AudioBuffer;
  reminder: AudioBuffer;
}

export const REMINDER_MS = 10 * 60_000;
const VIRTUAL = /blackhole|cable input|vb-audio|voicemeeter input/i;

/** Virtual devices carry sound to other apps. Anything else is a speaker, which must not get it. */
export function isVirtual(label: string): boolean {
  return VIRTUAL.test(label) || /cable output/i.test(label);
}

/** The name the meeting app shows for the same device. */
export function microphoneName(label: string): string {
  return label.replace(/cable input/i, "CABLE Output").replace(/\s*\((virtual)\)$/i, "");
}

export async function loadNotices(
  context: BaseAudioContext,
  language: NoticeLanguage,
): Promise<Notices> {
  const load = async (name: string) => {
    const response = await fetch(`/notice/${language}-${name}.wav`);
    if (!response.ok) throw new Error("The AI notice could not be loaded.");
    return context.decodeAudioData(await response.arrayBuffer());
  };
  const [start, reminder] = await Promise.all([load("start"), load("reminder")]);
  return { start, reminder };
}

export class CallOutput {
  /** Connect this to the device. */
  readonly bus: GainNode;
  private readonly converted: GainNode;
  private readonly original: GainNode;
  private notice: AudioBufferSourceNode | null = null;
  private timer: ReturnType<typeof setInterval> | undefined;
  private hears: CallHears = "nothing";
  private voice: string | null = null;
  /** The voice whose notice is playing now. */
  private pending: string | null = null;
  /** The voice the call has been told about. */
  private announced: string | null = null;

  constructor(
    private readonly context: BaseAudioContext,
    private readonly notices: Notices,
    private readonly onNotice: (playing: boolean) => void,
  ) {
    this.bus = context.createGain();
    this.converted = context.createGain();
    this.original = context.createGain();
    this.converted.gain.value = 0;
    this.original.gain.value = 0;
    this.converted.connect(this.bus);
    this.original.connect(this.bus);
  }

  connect(converted: AudioNode, original: AudioNode): void {
    converted.connect(this.converted);
    original.connect(this.original);
  }

  set(hears: CallHears, voice: string | null): void {
    this.hears = hears;
    this.voice = voice;
    this.original.gain.value = hears === "original" ? 1 : 0;
    if (hears !== "converted" || voice === null) {
      this.silenceConverted();
      this.announced = null;
      return;
    }
    if (this.announced === voice || (this.notice && this.pending === voice)) return;
    this.silenceConverted();
    this.pending = voice;
    this.play(this.notices.start, () => {
      this.announced = voice;
      this.converted.gain.value = 1;
      this.timer = setInterval(() => this.remind(), REMINDER_MS);
    });
  }

  close(): void {
    this.set("nothing", null);
    this.bus.disconnect();
  }

  private silenceConverted(): void {
    this.converted.gain.value = 0;
    clearInterval(this.timer);
    this.pending = null;
    if (this.notice) {
      this.notice.onended = null;
      this.notice.stop();
      this.notice = null;
      this.onNotice(false);
    }
  }

  private remind(): void {
    if (this.hears !== "converted" || this.voice === null || this.notice) return;
    this.converted.gain.value = 0.2; // quieter, so that the reminder is understood
    this.play(this.notices.reminder, () => {
      this.converted.gain.value = 1;
    });
  }

  private play(buffer: AudioBuffer, then: () => void): void {
    const source = this.context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.bus);
    this.notice = source;
    this.onNotice(true);
    source.onended = () => {
      if (this.notice !== source) return;
      this.notice = null;
      this.onNotice(false);
      then();
    };
    source.start();
  }
}
