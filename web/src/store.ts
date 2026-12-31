import { create } from "zustand";
import { api, ApiError, type Me } from "./api";
import { type CallHears, type NoticeLanguage } from "./audio/call";
import {
  type Connection, type Heard, LiveSession, type Metrics, microphoneProblem, type Monitor,
} from "./audio/live";
import { useMeeting } from "./meeting";

interface State {
  /** undefined while it is not known yet. */
  me: Me | null | undefined;
  engineDown: boolean;
  session: LiveSession | null;
  starting: boolean;
  connection: Connection;
  target: string | null;
  loading: boolean;
  monitor: Monitor;
  metrics: Metrics | null;
  latencyMs: number | null;
  underflows: number;
  learning: boolean;
  heard: Heard | null;
  problem: string | null;
  inCall: boolean;
  callHears: CallHears;
  noticePlaying: boolean;
  startCall(deviceId: string, language: NoticeLanguage): Promise<void>;
  stopCall(): Promise<void>;
  setCallHears(hears: CallHears): void;
  loadMe(): Promise<void>;
  setMe(me: Me | null): void;
  startMicrophone(): Promise<void>;
  stopMicrophone(): void;
  choose(profileId: string | null): void;
  setMonitor(monitor: Monitor): void;
  dismiss(): void;
}

const idle = {
  session: null, starting: false, connection: "closed" as Connection, loading: false,
  metrics: null, latencyMs: null, underflows: 0, learning: false, heard: null,
  inCall: false, noticePlaying: false,
};

/** Small choices kept in this browser. */
export const remembered = {
  get: (key: "microphone" | "autostart" | "notice") => localStorage.getItem(`studio.${key}`),
  set: (key: "microphone" | "autostart" | "notice", value: string) =>
    localStorage.setItem(`studio.${key}`, value),
};

export const useStudio = create<State>()((set, get) => ({
  ...idle,
  me: undefined,
  engineDown: false,
  target: null,
  monitor: "converted",
  problem: null,
  callHears: "converted",

  async loadMe() {
    try {
      set({ me: await api.me(), engineDown: false });
    } catch (error) {
      const refused = error instanceof ApiError && error.status === 401;
      set(refused ? { me: null, engineDown: false } : { engineDown: true });
    }
  },

  setMe(me) {
    if (me === null) {
      get().stopMicrophone();
      useMeeting.getState().stop();
      set({ target: null, problem: null });
    }
    set({ me });
  },

  async startMicrophone() {
    if (get().session || get().starting) return;
    set({ starting: true, problem: null });
    const member = get().me?.id;
    try {
      const session = await LiveSession.start(remembered.get("microphone") || null, {
        connection: (connection) => set({ connection }),
        target: ({ loading, profileId }) =>
          set(loading ? { loading } : { loading, target: profileId, metrics: null, latencyMs: null }),
        metrics: (metrics) => set({ metrics }),
        latency: (latencyMs, underflows) => set({ latencyMs, underflows }),
        learning: (learning) => set({ learning }),
        heard: (heard) => set({ heard }),
        problem: (problem) => set({ problem }),
        notice: (noticePlaying) => set({ noticePlaying }),
        ended: (problem) => set({ ...idle, ...(problem ? { problem } : {}) }),
      });
      if (get().me?.id !== member) {
        session.stop(); // signed out while the browser was asking for permission
        return;
      }
      session.setMonitor(get().monitor);
      if (get().target) session.setTarget(get().target);
      set({ session, starting: false });
    } catch (error) {
      set({ ...idle, problem: microphoneProblem(error) });
    }
  },

  stopMicrophone: () => get().session?.stop(),

  choose(profileId) {
    const { session } = get();
    set({ problem: null });
    if (session) session.setTarget(profileId);
    else set({ target: profileId });
  },

  setMonitor(monitor) {
    get().session?.setMonitor(monitor);
    set({ monitor });
  },

  async startCall(deviceId, language) {
    const { session, callHears } = get();
    if (!session) return;
    set({ problem: null });
    try {
      await session.startCall(deviceId, callHears, language);
      set({ inCall: true });
    } catch (error) {
      set({ problem: `The call could not be connected. ${(error as Error).message}` });
    }
  },

  async stopCall() {
    await get().session?.stopCall();
    set({ inCall: false });
  },

  setCallHears(callHears) {
    get().session?.setCall(callHears);
    set({ callHears });
  },

  dismiss: () => set({ problem: null }),
}));
