import { useCallback, useEffect, useRef, useState } from "react";
import { call } from "../api";
import { LiveSession, microphoneProblem } from "../audio/live";
import { DangerButton, minutes, Problem, Progress } from "../components/bits";
import { Waveform } from "../components/Waveform";
import { useAction, usePolled } from "../hooks";

interface State {
  name: string;
  inviter: string;
  agreed: boolean;
  statement: string;
  statement_version: string;
  status: "off" | "learning" | "training" | "ready" | "failed";
  paused: boolean;
  known: boolean;
  in_meeting: boolean;
  speech_seconds: number;
  needed_seconds: number;
}

const guest = {
  enter: (token: string) => call<void>("POST", "/session", { token }),
  state: () => call<State>("GET", "/state"),
  agree: (version: string) => call<void>("POST", "/consent", { version }),
  setPaused: (paused: boolean) => call<void>("PUT", "/paused", { paused }),
  remove: () => call<void>("DELETE", "/me"),
};

/** The secret is taken out of the address at once, so it does not stay in the history. */
const token = location.hash.slice(1);
if (token) history.replaceState(null, "", location.pathname);
let entered: Promise<void> | undefined;

/** Speech needed before the app can tell this person from others. Matches the engine. */
const NEEDED_S = 10;
const TEXTS: [string, string][] = [
  ["en", "Hello, this is my own voice, and I am happy to share it with my friend. Today I am speaking the way I always do, not too fast and not too slow. After work I usually drink some tea, talk with my family, and then go for a short walk outside."],
  ["hi", "नमस्ते, यह मेरी अपनी आवाज़ है, और इसे अपने दोस्त को देने में मुझे खुशी है। आज का दिन अच्छा है, और मौसम भी साफ़ है। काम के बाद चाय पीना, घरवालों से बातें करना, और थोड़ी देर बाहर टहलना मुझे बहुत पसंद है। छुट्टी के दिन घर पर कुछ अच्छा खाना बनता है।"],
];

export function Guest() {
  const [ready, setReady] = useState(!token);
  const [refused, setRefused] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    if (!token) return;
    entered ??= guest.enter(token);
    entered.then(() => setReady(true), (error: Error) => setRefused(error.message));
  }, []);
  return (
    <main className="mx-auto max-w-xl space-y-8 px-4 py-10 sm:py-16">
      {gone ? (
        <>
          <h1 className="text-4xl">Everything is deleted</h1>
          <p>Your recordings and your voice are gone, and this link no longer works.</p>
        </>
      ) : refused ? (
        <>
          <h1 className="text-4xl">This link does not work</h1>
          <p>{refused}</p>
        </>
      ) : ready && <Door onGone={() => setGone(true)} />}
    </main>
  );
}

function Door({ onGone }: { onGone: () => void }) {
  const load = useCallback(() => guest.state(), []);
  const { value: state, error, refresh } = usePolled(load, 4000);
  const action = useAction();
  const act = (work: () => Promise<unknown>) =>
    void action.run(async () => {
      await work();
      await refresh();
    });
  if (!state) return error ? <Problem>{error}</Problem> : <p>Loading</p>;
  return (
    <>
      <Problem>{action.error ?? error}</Problem>
      {!state.agreed ? (
        <Agree state={state} busy={action.busy} onAgree={() => act(() => guest.agree(state.statement_version))} />
      ) : !state.known && state.status === "learning" ? (
        <SaySomething state={state} onDone={refresh} />
      ) : (
        <Overview state={state} busy={action.busy} onPause={(paused) => act(() => guest.setPaused(paused))} />
      )}
      {state.agreed && (
        <section className="space-y-3 border-t border-line pt-6">
          <h2>Changed your mind?</h2>
          <DangerButton
            label="Delete everything" confirm="Delete for good" busy={action.busy}
            question={`This deletes your recordings and your voice from ${state.inviter}’s computer. It cannot be undone.`}
            onConfirm={() => void action.run(async () => { await guest.remove(); onGone(); })}
          />
        </section>
      )}
    </>
  );
}

function Agree({ state, busy, onAgree }: { state: State; busy: boolean; onAgree: () => void }) {
  const [checked, setChecked] = useState(false);
  return (
    <>
      <h1 className="text-4xl">{state.inviter} would like to use your voice</h1>
      <ul className="list-disc space-y-2 pl-5 text-lg">
        <li>You say a few words here, once.</li>
        <li>{state.inviter}’s app then learns your voice while you two talk in meetings.</li>
        <li>{state.inviter} can speak in calls with an AI version of your voice. Calls are told it is AI.</li>
        <li>You can pause it or delete everything with this link.</li>
      </ul>
      <label className="flex gap-3 rounded-xl bg-raised p-4">
        <input
          type="checkbox" className="mt-1 size-5 shrink-0 accent-current" checked={checked}
          onChange={(e) => setChecked(e.target.checked)}
        />
        <span>{state.statement}</span>
      </label>
      <button type="button" className="button button-main" disabled={!checked || busy} onClick={onAgree}>
        I agree
      </button>
      <p className="text-soft">If you do not want this, close the page. Nothing has been recorded.</p>
    </>
  );
}

function SaySomething({ state, onDone }: { state: State; onDone: () => Promise<void> }) {
  const [session, setSession] = useState<LiveSession | null>(null);
  const [starting, setStarting] = useState(false);
  const [heard, setHeard] = useState(0);
  const [hint, setHint] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [language, setLanguage] = useState(navigator.language.startsWith("hi") ? "hi" : "en");
  const running = useRef<LiveSession | null>(null);
  useEffect(() => () => running.current?.stop(), []);

  const start = async () => {
    setStarting(true);
    setProblem(null);
    const nothing = () => undefined;
    try {
      const started = await LiveSession.start(null, {
        connection: nothing, target: nothing, metrics: nothing, latency: nothing, learning: nothing,
        notice: nothing, problem: setProblem,
        ended: (message) => {
          running.current = null;
          setSession(null);
          setHeard(0);
          if (message) setProblem(message);
        },
        heard: ({ verdict, seconds, total_seconds }) => {
          setHint(HINTS[verdict] ?? null);
          if (verdict === "inconsistent") setHeard(0);
          if (verdict === "kept") setHeard((sum) => sum + seconds);
          if (total_seconds !== null) {
            running.current?.stop(); // enough: the microphone goes off by itself
            void onDone();
          }
        },
      });
      running.current = started;
      setSession(started);
    } catch (error) {
      setProblem(microphoneProblem(error));
    } finally {
      setStarting(false);
    }
  };

  return (
    <>
      <h1 className="text-4xl">Say a few words</h1>
      <p className="text-lg">
        About 20 seconds, alone and somewhere quiet. {state.inviter}’s app needs this to know which
        voice in a meeting is yours.
      </p>
      <div className="space-y-4 rounded-2xl bg-voice p-6 text-voice-ink">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2>Read this, or say anything</h2>
          <div className="flex">
            {TEXTS.map(([key]) => (
              <button
                key={key} type="button" aria-pressed={language === key} onClick={() => setLanguage(key)}
                className="min-h-11 border-b-2 border-transparent px-3 font-semibold aria-pressed:border-voice-ink"
              >
                {key === "hi" ? "हिन्दी" : "English"}
              </button>
            ))}
          </div>
        </div>
        <p lang={language} className="text-xl leading-relaxed">{TEXTS.find(([key]) => key === language)![1]}</p>
        {session && (
          <>
            <Waveform source={session.input} label="Sound from your microphone" />
            <Progress value={heard / NEEDED_S} label="Heard so far" />
          </>
        )}
        <p role="status" className="font-semibold">
          {session ? (hint ?? "Listening. Pause for a moment between sentences") : "Microphone off"}
        </p>
      </div>
      <Problem>{problem}</Problem>
      <button
        type="button" className="button button-main" disabled={starting}
        onClick={() => (session ? session.stop() : void start())}
      >
        {session ? "Stop" : "Turn on microphone"}
      </button>
    </>
  );
}

const HINTS: Record<string, string> = {
  too_short: "Go on, a little longer at a time",
  too_quiet: "A bit louder, please",
  distorted: "Too loud. Move back from the microphone a little",
  noisy: "It is noisy there. Try a quieter place",
  inconsistent: "Heard more than one voice. Start again, with only you speaking",
};

function Overview({ state, busy, onPause }: {
  state: State; busy: boolean; onPause: (paused: boolean) => void;
}) {
  const learning = state.status === "learning" || state.status === "training";
  let title = "All done. Thank you!";
  let note = `${state.inviter}’s app now knows your voice when you meet, and learns it while you talk. You can close this page.`;
  if (state.status === "ready") {
    title = "Your voice is ready";
    note = `${state.inviter} can now speak with an AI version of it. Your recordings are deleted; only a short preview clip is kept.`;
  } else if (state.paused) {
    title = "Learning is paused";
    note = "Nothing you say in meetings is kept.";
  } else if (state.in_meeting) {
    title = `${state.inviter} is learning from a meeting now`;
    note = "If you are in it, your speech is kept. Pause it here at any time.";
  }
  return (
    <>
      <h1 className="text-4xl">{title}</h1>
      <p className="text-lg">{note}</p>
      {learning && (
        <div className="space-y-4">
          <Progress value={state.speech_seconds / state.needed_seconds} label="Speech learned" />
          <p className="font-semibold tabular-nums">
            {minutes(state.speech_seconds)} of {minutes(state.needed_seconds)} minutes of speech learned
          </p>
          <button type="button" className="button" disabled={busy} onClick={() => onPause(!state.paused)}>
            {state.paused ? "Resume learning" : "Pause learning"}
          </button>
        </div>
      )}
      <p className="text-soft">Keep the link, so that you can come back to pause or delete.</p>
    </>
  );
}
