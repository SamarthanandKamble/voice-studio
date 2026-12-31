import { useCallback } from "react";
import { api, type OtherMember } from "../api";
import { usePolled } from "../hooks";
import { useStudio } from "../store";
import { Avatar, PlayButton, Problem } from "./bits";

const WHY_NOT: Record<string, string> = {
  off: "Has not added a voice",
  learning: "Still learning this voice",
  training: "Building this voice",
  failed: "Voice not ready",
  ready: "Not shared with you",
};

export function useVoices() {
  const load = useCallback(() => Promise.all([api.voices(), api.members()]), []);
  return usePolled(load, 8000);
}

export function Voices({ list }: { list: ReturnType<typeof useVoices> }) {
  const { target, loading, choose } = useStudio();
  const [voices, members] = list.value ?? [null, [] as OtherMember[]];
  // A member's name is unique, so it tells which members have no voice to offer yet.
  const others = members.filter((m) => !voices?.some((v) => v.member_name === m.name));

  return (
    <section aria-labelledby="voices" className="space-y-4">
      <h2 id="voices">Voices you can use</h2>
      <Problem>{list.error}</Problem>
      {voices?.length === 0 && (
        <p className="text-soft">
          No voice is ready yet. A voice appears here once a member’s voice is built and they share
          it with you, or once your own is built.
        </p>
      )}
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {voices?.map((voice) => {
          const chosen = target === voice.profile_id;
          return (
            <li
              key={voice.profile_id}
              className={`space-y-4 rounded-xl p-4 ${chosen ? "bg-voice text-voice-ink" : "bg-raised"}`}
            >
              <div className="flex items-center gap-3">
                <Avatar name={voice.member_name} />
                <div className="min-w-0">
                  <p className="truncate font-bold">{voice.member_name}</p>
                  <p className="text-sm">
                    {voice.licence ?? (voice.mine ? "Your own voice" : "Ready")}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button" aria-pressed={chosen} disabled={loading}
                  className={`button ${chosen ? "" : "button-main"}`}
                  onClick={() => choose(chosen ? null : voice.profile_id)}
                >
                  {chosen ? "Stop using" : "Use this voice"}
                </button>
                {voice.has_reference && (
                  <PlayButton url={api.referenceUrl(voice.profile_id)}>Preview</PlayButton>
                )}
              </div>
            </li>
          );
        })}
        {others.map((member) => (
          <li key={member.id} className="flex items-center gap-3 rounded-xl border border-line p-4">
            <Avatar name={member.name} />
            <div className="min-w-0">
              <p className="truncate font-bold">{member.name}</p>
              <p className="text-sm text-soft">{WHY_NOT[member.voice_status] ?? "Not available"}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
