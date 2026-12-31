import { type FormEvent, useState } from "react";
import { api } from "../api";
import { useAction } from "../hooks";
import { useStudio } from "../store";
import { Problem } from "./bits";

export function SignIn() {
  const [joining, setJoining] = useState(false);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const setMe = useStudio((s) => s.setMe);
  const { busy, error, run } = useAction();

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void run(async () => setMe(await (joining ? api.register : api.signIn)(name, password)));
  };

  return (
    <main className="grid min-h-dvh lg:grid-cols-2">
      <div className="flex flex-col justify-end bg-voice p-6 text-voice-ink sm:p-12">
        <h1 className="max-w-lg text-4xl leading-[1.05] sm:text-5xl">
          Speak in a friend’s voice, with their permission
        </h1>
        <p className="mt-4 max-w-md text-lg">
          Your words, your accent and your timing stay yours. Everything runs on this computer.
        </p>
      </div>
      <form onSubmit={submit} className="mx-auto w-full max-w-sm space-y-5 self-center p-6">
        <h2 className="text-2xl">{joining ? "Create your profile" : "Sign in"}</h2>
        <label className="block space-y-1">
          <span className="font-semibold">Name</span>
          <input
            id="name" className="field" autoComplete="username" required maxLength={80}
            value={name} onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label className="block space-y-1">
          <span className="font-semibold">Password</span>
          <input
            id="password" className="field" type="password" required minLength={joining ? 8 : 1}
            autoComplete={joining ? "new-password" : "current-password"}
            value={password} onChange={(e) => setPassword(e.target.value)}
          />
          {joining && <span className="text-sm text-soft">At least 8 characters.</span>}
        </label>
        <Problem>{error}</Problem>
        <button type="submit" className="button button-main w-full" disabled={busy}>
          {joining ? "Create profile" : "Sign in"}
        </button>
        <button type="button" className="min-h-11 underline" onClick={() => setJoining(!joining)}>
          {joining ? "I already have a profile" : "Create a profile on this computer"}
        </button>
      </form>
    </main>
  );
}
