import { useEffect, useState } from "react";
import { api } from "./api";
import { Problem } from "./components/bits";
import { Friends } from "./components/Friends";
import { MyVoicePage } from "./components/MyVoicePage";
import { SignIn } from "./components/SignIn";
import { Studio } from "./components/Studio";
import { useAction } from "./hooks";
import { useMeeting } from "./meeting";
import { usePlayer } from "./player";
import { remembered, useStudio } from "./store";

export function App() {
  const { me, engineDown, loadMe } = useStudio();
  useEffect(() => void loadMe(), [loadMe]);
  useEffect(() => {
    if (!engineDown) return;
    const timer = window.setInterval(() => void loadMe(), 3000);
    return () => window.clearInterval(timer);
  }, [engineDown, loadMe]);

  if (engineDown) {
    return (
      <main className="mx-auto max-w-xl space-y-3 px-4 py-24">
        <h1 className="text-4xl">The engine is not running</h1>
        <p>Start Voice Studio on this computer. This page connects by itself once it is up.</p>
      </main>
    );
  }
  if (me === undefined) return null;
  return me === null ? <SignIn /> : <Home key={me.id} name={me.name} />;
}

function Home({ name }: { name: string }) {
  const [page, setPage] = useState<"studio" | "friends" | "voice">("studio");
  const { session, learning, problem, dismiss, setMe, startMicrophone } = useStudio();
  const meeting = useMeeting();
  const { error, run } = useAction();

  useEffect(() => {
    if (remembered.get("autostart") === "yes") void startMicrophone();
  }, [startMicrophone]);
  // Going to another page must not leave a preview playing with no button to stop it.
  useEffect(() => usePlayer.getState().stop(), [page]);

  return (
    <>
      <header className="sticky top-0 z-10 border-b border-line bg-page">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 px-4 py-2 sm:px-8">
          <nav aria-label="Pages" className="flex grow gap-5">
            {([["studio", "Studio"], ["friends", "Friends"], ["voice", "My voice"]] as const).map(([key, label]) => (
              <button
                key={key} type="button" aria-current={page === key ? "page" : undefined}
                onClick={() => setPage(key)}
                className="min-h-11 border-b-2 border-transparent font-bold aria-[current]:border-ink"
              >
                {label}
              </button>
            ))}
          </nav>
          {session && (
            <p role="status" className="flex items-center gap-2 font-semibold">
              <span aria-hidden className="size-2.5 rounded-full bg-alert" />
              {learning ? "Microphone on, learning your voice" : "Microphone on"}
            </p>
          )}
          {meeting.capture && (
            <p role="status" className="flex items-center gap-2 font-semibold">
              <span aria-hidden className={`size-2.5 rounded-full ${meeting.paused ? "bg-soft" : "bg-alert"}`} />
              {meeting.paused ? "Meeting learning paused" : "Learning from a meeting"}
            </p>
          )}
          <div className="flex min-w-0 items-center gap-4">
            <span className="max-w-40 truncate text-soft">{name}</span>
            <button
              type="button" className="min-h-11 underline"
              onClick={() => void run(async () => { await api.signOut(); setMe(null); })}
            >
              Sign out
            </button>
          </div>
        </div>
      </header>
      {(problem ?? error) && (
        <div className="mx-auto max-w-6xl px-4 pt-4 sm:px-8">
          <Problem {...(problem ? { onClose: dismiss } : {})}>{problem ?? error}</Problem>
        </div>
      )}
      {page === "studio" && <Studio />}
      {page === "friends" && <Friends />}
      {page === "voice" && <MyVoicePage />}
    </>
  );
}
