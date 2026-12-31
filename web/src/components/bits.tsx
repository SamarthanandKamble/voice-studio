import { type ReactNode, useState } from "react";
import { usePlayer } from "../player";

const TINTS = ["#ffd7a8", "#bfe0ff", "#f6c6dd", "#d9d0ff", "#c9eba6", "#ffe58a"];

export const minutes = (seconds: number) => (Math.floor(seconds / 6) / 10).toFixed(1);

export function Avatar({ name }: { name: string }) {
  const sum = [...name].reduce((total, letter) => total + letter.codePointAt(0)!, 0);
  const letters = name.trim().split(/\s+/).slice(0, 2).map((word) => [...word][0]);
  return (
    <span
      aria-hidden
      style={{ background: TINTS[sum % TINTS.length] }}
      className="grid size-11 shrink-0 place-items-center rounded-full font-bold text-black/80 uppercase"
    >
      {letters.join("")}
    </span>
  );
}

export function Problem({ children, onClose }: { children: ReactNode; onClose?: () => void }) {
  if (!children) return null;
  return (
    <div role="alert" className="flex items-center gap-3 rounded-lg border border-alert px-4 py-2 text-alert">
      <p className="grow">{children}</p>
      {onClose && (
        <button type="button" className="min-h-11 px-2 font-semibold" onClick={onClose}>
          Close
        </button>
      )}
    </div>
  );
}

export function Progress({ value, label }: { value: number; label: string }) {
  const percent = Math.round(Math.min(1, Math.max(0, value)) * 100);
  return (
    <div
      role="progressbar" aria-label={label} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}
      className="h-3 overflow-hidden rounded-full bg-line"
    >
      <div className="h-full rounded-full bg-voice-ink" style={{ width: `${percent}%` }} />
    </div>
  );
}

export function PlayButton({ url, children }: { url: string; children: string }) {
  const { playing, toggle } = usePlayer();
  const on = playing === url;
  return (
    <button type="button" className="button" aria-pressed={on} onClick={() => void toggle(url)}>
      <svg viewBox="0 0 12 12" className="size-3 fill-current" aria-hidden>
        <path d={on ? "M1 1h10v10H1z" : "M2 0l10 6-10 6z"} />
      </svg>
      {children}
    </button>
  );
}

/** Asks once more, in place, before something that cannot be undone. */
export function DangerButton(props: {
  label: string; question: string; confirm: string; busy: boolean; onConfirm: () => void;
}) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <button type="button" className="button button-alert" onClick={() => setAsking(true)}>
        {props.label}
      </button>
    );
  }
  return (
    <div className="space-y-3">
      <p>{props.question}</p>
      <div className="flex flex-wrap gap-2">
        <button
          type="button" className="button button-alert" disabled={props.busy}
          onClick={() => { setAsking(false); props.onConfirm(); }}
        >
          {props.confirm}
        </button>
        <button type="button" className="button" onClick={() => setAsking(false)}>Keep it</button>
      </div>
    </div>
  );
}
