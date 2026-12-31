import { create } from "zustand";
import { MeetingCapture, type MeetingFriend, shareProblem } from "./audio/meeting";

interface MeetingState {
  capture: MeetingCapture | null;
  starting: boolean;
  paused: boolean;
  friends: MeetingFriend[];
  /** The friend heard last. */
  lastHeard: string | null;
  ignoredSeconds: number;
  problem: string | null;
  start(): Promise<void>;
  setPaused(paused: boolean): void;
  stop(): void;
}

const idle = {
  capture: null, starting: false, paused: false, friends: [], lastHeard: null, ignoredSeconds: 0,
};

export const useMeeting = create<MeetingState>()((set, get) => ({
  ...idle,
  problem: null,

  async start() {
    if (get().capture || get().starting) return;
    set({ starting: true, problem: null });
    try {
      const capture = await MeetingCapture.start({
        friends: (friends) => set({ friends }),
        heard: (id, speechSeconds) =>
          set(({ friends }) => ({
            lastHeard: friends.find((f) => f.id === id)?.name ?? null,
            friends: friends.map((f) => (f.id === id ? { ...f, speech_seconds: speechSeconds } : f)),
          })),
        ignored: (ignoredSeconds) => set({ ignoredSeconds }),
        ended: (problem) => set({ ...idle, problem }),
      });
      set({ capture, starting: false });
    } catch (error) {
      set({ ...idle, problem: shareProblem(error) });
    }
  },

  setPaused(paused) {
    const { capture } = get();
    if (!capture) return;
    capture.paused = paused;
    set({ paused });
  },

  stop: () => get().capture?.stop(),
}));
