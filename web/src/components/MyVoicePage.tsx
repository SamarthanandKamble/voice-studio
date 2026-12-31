import { useCallback, useEffect, useState } from "react";
import { api, type MyVoice, type Statement } from "../api";
import { useAction, usePolled } from "../hooks";
import { remembered, useStudio } from "../store";
import { Avatar, DangerButton, Problem, Progress } from "./bits";

export function MyVoicePage() {
  const load = useCallback(() => Promise.all([api.myVoice(), api.members()]), []);
  const { value, error, refresh } = usePolled(load, 4000);
  const action = useAction();
  const act = (work: () => Promise<unknown>) =>
    void action.run(async () => {
      await work();
      await refresh();
    });

  if (!value) {
    return (
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-8">
        {error ? <Problem>{error}</Problem> : <p>Loading your voice</p>}
      </main>
    );
  }
  const [voice, members] = value;
  return (
    <main className="mx-auto max-w-3xl space-y-12 px-4 py-8 sm:px-8">
      <div className="space-y-6">
        <h1 className="text-4xl">My voice</h1>
        <Problem>{action.error ?? error}</Problem>
        {voice.consent ? (
          <Status voice={voice} busy={action.busy} act={act} />
        ) : (
          <Agree busy={action.busy} act={act} />
        )}
      </div>

      {voice.consent && (
        <section className="space-y-4">
          <h2>Who may use your voice</h2>
          <p className="text-soft">
            They can speak with it here and in online calls. Calls always hear a notice that the
            voice is changed by AI.
          </p>
          {members.length === 0 ? (
            <p className="text-soft">Nobody else has a profile on this computer yet.</p>
          ) : (
            <ul>
              {members.map((member) => {
                const shared = voice.shared_with.includes(member.id);
                return (
                  <li key={member.id} className="flex items-center gap-3 border-t border-line py-3">
                    <Avatar name={member.name} />
                    <div className="min-w-0 grow">
                      <p className="truncate font-bold">{member.name}</p>
                      <p className="text-sm text-soft">{shared ? "May use your voice" : "No access"}</p>
                    </div>
                    <button
                      type="button" className="button" disabled={action.busy}
                      onClick={() => act(() => (shared ? api.unshare(member.id) : api.share(member.id)))}
                    >
                      {shared ? "Stop sharing" : "Allow"}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      )}

      <section className="space-y-4">
        <h2>Delete</h2>
        <div className="flex flex-wrap gap-3">
        {voice.consent && (
          <DangerButton
            label="Delete my voice" busy={action.busy}
            question="This deletes your recordings and your voice, and ends everyone’s access. It cannot be undone."
            confirm="Delete my voice for good" onConfirm={() => act(api.deleteVoice)}
          />
        )}
        <DangerButton
          label="Delete my profile" busy={action.busy}
          question="This deletes your profile, your recordings and your voice. It cannot be undone."
          confirm="Delete my profile for good"
          onConfirm={() =>
            void action.run(async () => {
              await api.deleteAccount();
              useStudio.getState().setMe(null);
            })
          }
        />
        </div>
      </section>
    </main>
  );
}

type Act = (work: () => Promise<unknown>) => void;

function Agree({ busy, act }: { busy: boolean; act: Act }) {
  const [statement, setStatement] = useState<Statement | null>(null);
  const [agreed, setAgreed] = useState(false);
  const { error, run } = useAction();
  useEffect(() => {
    void run(async () => setStatement(await api.statement()));
  }, []);
  return (
    <div className="space-y-5">
      <p className="max-w-prose text-lg">
        Agree once, and the app learns your voice while you talk. There is nothing to record or
        upload. You can use other people’s voices without this.
      </p>
      <Problem>{error}</Problem>
      {statement && (
        <>
          <label className="flex gap-3 rounded-xl bg-raised p-5">
            <input
              id="agree" type="checkbox" className="mt-1 size-5 shrink-0 accent-current"
              checked={agreed} onChange={(e) => setAgreed(e.target.checked)}
            />
            <span>{statement.text}</span>
          </label>
          <button
            type="button" className="button button-main" disabled={!agreed || busy}
            onClick={() => act(() => api.agree(statement.version))}
          >
            Start learning my voice
          </button>
        </>
      )}
    </div>
  );
}

const minutes = (seconds: number) => `${(Math.floor(seconds / 6) / 10).toFixed(1)}`;

function Status({ voice, busy, act }: { voice: MyVoice; busy: boolean; act: Act }) {
  const { session, starting, learning, startMicrophone } = useStudio();
  const [autostart, setAutostart] = useState(remembered.get("autostart") === "yes");
  const gathering = voice.status === "learning";
  const enough = voice.speech_seconds >= voice.needed_seconds;

  let title = "Learning your voice";
  let note = "Talk normally, in any language you use. The app keeps only speech that sounds like you.";
  if (voice.status === "ready") {
    title = "Your voice is ready";
    note = "Your recordings were deleted once it was built. A short preview clip is kept.";
  } else if (voice.status === "training") {
    title = "Building your voice";
    note = "This takes an hour or more. You can close this page, but leave the engine running.";
  } else if (voice.status === "failed") {
    title = "Your voice could not be built";
    note = voice.error ?? "Something went wrong.";
  } else if (enough) {
    title = "Your voice is about to be built";
    if (voice.waiting_for === "power") note = "Plug in the charger. Building starts only on mains power.";
    if (voice.waiting_for === "live_session") note = "Building starts when you stop the microphone.";
  } else if (voice.paused) {
    title = "Learning is paused";
    note = "Nothing you say is kept.";
  } else if (!session) {
    note = "Turn the microphone on to go on learning.";
  } else if (!learning) {
    note = "The microphone is on, but the app is not learning right now.";
  }

  return (
    <div className="space-y-5 rounded-2xl bg-voice p-6 text-voice-ink">
      <h2 className="text-2xl">{title}</h2>
      {gathering && (
        <>
          <Progress value={voice.speech_seconds / voice.needed_seconds} label="Speech learned" />
          <p className="font-semibold tabular-nums">
            {minutes(voice.speech_seconds)} of {minutes(voice.needed_seconds)} minutes of speech
          </p>
        </>
      )}
      {voice.status === "training" && (
        <>
          <Progress value={voice.training_progress} label="Voice built" />
          <p className="font-semibold tabular-nums">{Math.round(voice.training_progress * 100)}%</p>
        </>
      )}
      <p className="max-w-prose">{note}</p>
      <div className="flex flex-wrap gap-2 empty:hidden">
        {gathering && !enough && !voice.paused && !session && (
          <button
            type="button" className="button button-main" disabled={starting}
            onClick={() => void startMicrophone()}
          >
            Start microphone
          </button>
        )}
        {gathering && (
          <button
            type="button" className="button" disabled={busy}
            onClick={() => act(() => api.setPaused(!voice.paused))}
          >
            {voice.paused ? "Resume learning" : "Pause learning"}
          </button>
        )}
        {voice.status === "failed" && (
          <button type="button" className="button button-main" disabled={busy} onClick={() => act(api.retryTraining)}>
            Try again
          </button>
        )}
      </div>
      {gathering && (
        <label className="flex min-h-11 items-center gap-3">
          <input
            id="autostart" type="checkbox" className="size-5 accent-current" checked={autostart}
            onChange={(e) => {
              setAutostart(e.target.checked);
              remembered.set("autostart", e.target.checked ? "yes" : "no");
            }}
          />
          Turn the microphone on whenever I open the app
        </label>
      )}
    </div>
  );
}
