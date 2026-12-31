import { create } from "zustand";
import { useStudio } from "./store";

/** Plays one recording at a time. The live sound is muted meanwhile, so nothing overlaps. */
interface Player {
  playing: string | null;
  toggle(url: string): Promise<void>;
  stop(): void;
}

const audio = new Audio();

export const usePlayer = create<Player>()((set, get) => {
  audio.onended = () => get().stop();
  return {
    playing: null,
    async toggle(url) {
      const same = get().playing === url;
      get().stop();
      if (same) return;
      set({ playing: url });
      useStudio.getState().session?.setMonitor("off");
      audio.src = url;
      try {
        await audio.play();
      } catch (error) {
        if ((error as Error).name === "AbortError") return; // another recording was started
        get().stop();
        useStudio.setState({ problem: "That recording could not be played." });
      }
    },
    stop() {
      audio.pause();
      set({ playing: null });
      const { session, monitor } = useStudio.getState();
      session?.setMonitor(monitor);
    },
  };
});
