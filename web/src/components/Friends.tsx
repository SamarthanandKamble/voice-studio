import { type FormEvent, useState } from "react";
import { api, type Invitation, type Invitations } from "../api";
import { meetingsSupported } from "../audio/meeting";
import { useAction, usePolled } from "../hooks";
import { useMeeting } from "../meeting";
import { Avatar, DangerButton, minutes, Problem, Progress } from "./bits";
import { Waveform } from "./Waveform";

const GUIDE = "https://github.com/SamarthanandKamble/voice-studio/blob/main/docs/friends.md";

export function Friends() {
  const { value, error, refresh } = usePolled(api.invitations, 4000);
  const action = useAction();
  if (!value) {
    return (
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-8">
        {error ? <Problem>{error}</Problem> : <p>Loading your friends</p>}
      </main>
    );
  }
  return (
    <main className="mx-auto max-w-3xl space-y-12 px-4 py-8 sm:px-8">
      <h1 className="text-4xl">Friends</h1>
      <Problem>{action.error ?? error}</Problem>
      <Meeting friends={value.items} />
      <Invite invitations={value} action={action} refresh={refresh} />
    </main>
  );
}

/** Friends the app can recognise in a call and still has to learn. */
const canLearn = (f: Invitation) =>
  f.agreed && f.known && !f.paused && !["ready", "failed"].includes(f.voice_status);

function Meeting({ friends }: { friends: Invitation[] }) {
  const { capture, starting, paused, problem, lastHeard, ignoredSeconds, ...meeting } = useMeeting();
  const learnable = friends.filter(canLearn);

  let state = "Listening. Nobody you invited has been heard yet";
  if (paused) state = "Paused. Nothing is being listened to";
  else if (meeting.friends.length === 0) state = "There is nobody to learn right now";
  else if (lastHeard) state = `Last heard: ${lastHeard}`;

  return (
    <section aria-labelledby="meeting" className="space-y-4">
      <h2 id="meeting">Learn from a meeting</h2>
      <Problem>{problem}</Problem>
      {capture ? (
        <div className="space-y-5 rounded-2xl bg-voice p-6 text-voice-ink">
          <Waveform source={paused ? null : capture.level} label="Sound of the meeting" />
          <p role="status" className="font-semibold">{state}</p>
          <ul className="space-y-3">
            {meeting.friends.map((friend) => (
              <li key={friend.id} className="flex justify-between gap-4 font-semibold tabular-nums">
                <span className="truncate">{friend.name}</span>
                <span className="shrink-0">{minutes(friend.speech_seconds)} minutes</span>
              </li>
            ))}
          </ul>
          <p>
            {minutes(ignoredSeconds)} minutes of other people, unclear or overlapping speech ignored
            and not saved.
          </p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className="button" onClick={() => meeting.setPaused(!paused)}>
              {paused ? "Resume" : "Pause"}
            </button>
            <button type="button" className="button button-main" onClick={meeting.stop}>Stop learning</button>
          </div>
        </div>
      ) : !meetingsSupported() ? (
        <p className="text-soft">Open this page in Chrome or Edge to learn from a meeting.</p>
      ) : (
        <>
          <p className="max-w-prose">
            Join the call as usual, then start here. The app keeps only speech of friends who agreed.
            Everyone else is ignored and never saved.
          </p>
          <button
            type="button" className="button button-main" disabled={starting || learnable.length === 0}
            onClick={() => void meeting.start()}
          >
            Learn from this meeting
          </button>
          {learnable.length === 0 ? (
            <p className="text-soft">Invite a friend below first. You can start once they have agreed.</p>
          ) : (
            <ul className="max-w-prose list-disc space-y-1 pl-5 text-soft">
              <li>Meet in Chrome: choose its <strong>tab</strong>, with tab sound on.</li>
              <li>Zoom, Teams or another app: choose <strong>Entire screen</strong>, with system sound on.</li>
              <li>Only the sound is used, never the picture. Tell the call that you have learning on.</li>
            </ul>
          )}
        </>
      )}
    </section>
  );
}

function status(f: Invitation): string {
  if (!f.agreed) return f.expired ? "The link has ended" : "Waiting for them to agree";
  if (f.voice_status === "ready") return "Voice ready. Choose it in Studio";
  if (f.voice_status === "training") return `Building the voice, ${Math.round(f.training_progress * 100)}%`;
  if (f.voice_status === "failed") return "The voice could not be built";
  if (f.paused) return "They paused learning";
  if (!f.known) return "Agreed. They still have to say a few words";
  if (f.speech_seconds >= f.needed_seconds) return "Building starts when no microphone or meeting is on";
  return `${minutes(f.speech_seconds)} of ${minutes(f.needed_seconds)} minutes of speech`;
}

function Invite({ invitations, action, refresh }: {
  invitations: Invitations; action: ReturnType<typeof useAction>; refresh: () => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [made, setMade] = useState<{ name: string; link: string } | null>(null);
  const act = (work: () => Promise<unknown>) =>
    void action.run(async () => {
      await work();
      await refresh();
    });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    act(async () => {
      setMade({ name: name.trim(), ...(await api.invite(name)) });
      setName("");
    });
  };

  return (
    <section aria-labelledby="invite" className="space-y-4">
      <h2 id="invite">Ask a friend for their voice</h2>
      {invitations.enabled ? (
        <>
          <p className="max-w-prose">
            Send them a private link. They read what they agree to, and say a few words once. There
            is nothing to install.
          </p>
          <form className="flex flex-wrap items-end gap-3" onSubmit={submit}>
            <label className="min-w-0 basis-64">
              <span className="mb-1 block text-sm font-semibold">Friend’s name</span>
              <input
                id="friend" className="field" value={name} required maxLength={100} autoComplete="off"
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <button type="submit" className="button" disabled={action.busy}>Create link</button>
          </form>
        </>
      ) : (
        <p className="max-w-prose text-soft">
          Private links are not turned on for this computer yet.{" "}
          <a className="text-ink underline" href={GUIDE} target="_blank" rel="noreferrer">See how to turn them on</a>
        </p>
      )}
      {made && invitations.items.some((f) => f.name === made.name) && <NewLink key={made.link} {...made} />}
      <ul>
        {invitations.items.map((friend) => (
          <li key={friend.id} className="space-y-3 border-t border-line py-4">
            <div className="flex items-center gap-3">
              <Avatar name={friend.name} />
              <div className="min-w-0 grow">
                <p className="truncate font-bold">{friend.name}</p>
                <p className="text-sm text-soft">{status(friend)}</p>
              </div>
            </div>
            {friend.agreed && friend.voice_status === "learning" && (
              <Progress value={friend.speech_seconds / friend.needed_seconds} label={`Speech learned from ${friend.name}`} />
            )}
            <div className="flex flex-wrap gap-2">
              {invitations.enabled && (
                <button
                  type="button" className="button" disabled={action.busy}
                  onClick={() => act(async () => setMade({ name: friend.name, ...(await api.newLink(friend.id)) }))}
                >
                  New link
                </button>
              )}
              <DangerButton
                label="Remove" busy={action.busy} confirm="Remove for good"
                question={`This ends ${friend.name}’s link and deletes their recordings and voice. It cannot be undone.`}
                onConfirm={() => act(async () => { await api.uninvite(friend.id); setMade(null); })}
              />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function NewLink({ name, link }: { name: string; link: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="space-y-3 rounded-xl bg-raised p-4">
      <p className="font-semibold">Send this link only to {name}. Whoever opens it can agree in their name.</p>
      <div className="flex flex-wrap gap-2">
        <input
          readOnly aria-label={`Link for ${name}`} className="field min-w-0 grow basis-64" value={link}
          onFocus={(e) => e.target.select()}
        />
        <button
          type="button" className="button button-main"
          onClick={() => void navigator.clipboard.writeText(link).then(() => setCopied(true))}
        >
          {copied ? "Copied" : "Copy link"}
        </button>
      </div>
      <p className="text-sm text-soft">It is shown only now. A new link ends the one before it.</p>
    </div>
  );
}
