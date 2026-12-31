import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Voice } from "../api";
import type { LiveSession } from "../audio/live";
import { usePlayer } from "../player";
import { useStudio } from "../store";
import { PlayButton } from "./bits";

const MAX_SECONDS = 15;

interface Take {
  original: string;
  converted: string;
  voice: Voice;
}

/** Record a short sample, then hear it as you, as converted, and the real person beside it. */
export function Compare({ voice }: { voice: Voice | null }) {
  const { session, target, loading, connection } = useStudio();
  const [recorder, setRecorder] = useState<{ session: LiveSession; voice: Voice } | null>(null);
  const [saving, setSaving] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [take, setTake] = useState<Take | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const kept = useRef<Take | null>(null);

  const keep = useCallback((next: Take | null) => {
    if (kept.current) {
      usePlayer.getState().stop();
      URL.revokeObjectURL(kept.current.original);
      URL.revokeObjectURL(kept.current.converted);
    }
    kept.current = next;
    setTake(next);
  }, []);
  useEffect(() => () => keep(null), [keep]);

  const start = () => {
    if (!session || !voice) return;
    usePlayer.getState().stop();
    keep(null);
    setNote(null);
    setSeconds(0);
    session.startSample();
    setRecorder({ session, voice });
  };

  const finish = useCallback(async () => {
    if (!recorder) return;
    setRecorder(null);
    setSaving(true);
    const sample = await recorder.session.finishSample();
    setSaving(false);
    if (!sample) {
      setNote("Nothing was converted. Try again and speak for a few seconds.");
      return;
    }
    keep({
      original: URL.createObjectURL(sample.original),
      converted: URL.createObjectURL(sample.converted),
      voice: recorder.voice,
    });
  }, [recorder, keep]);

  useEffect(() => {
    if (!recorder) return;
    const timer = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(timer);
  }, [recorder]);

  // Also ends when the time is up, the voice changes or the microphone stops.
  useEffect(() => {
    if (!recorder) return;
    const same = session === recorder.session && target === recorder.voice.profile_id;
    if (seconds >= MAX_SECONDS || !same) void finish();
  }, [recorder, seconds, session, target, finish]);

  const able = session !== null && voice !== null && !loading && connection === "connected";
  return (
    <section aria-labelledby="compare" className="space-y-4">
      <h2 id="compare">Compare a short recording</h2>
      <p className="max-w-prose text-soft">
        Record up to {MAX_SECONDS} seconds, then play your voice, the converted one and the real
        person one after another. The recording is kept only until you leave this page.
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button" disabled={saving || (!recorder && !able)}
          className="button" onClick={() => (recorder ? void finish() : start())}
        >
          {recorder ? `Stop recording (${seconds} s)` : "Record a sample"}
        </button>
        {!recorder && !saving && !able && (
          <p className="text-soft">Start the microphone and choose a voice first.</p>
        )}
        {saving && <p role="status">Finishing the conversion</p>}
        {note && <p role="status">{note}</p>}
      </div>
      {take && (
        <div className="flex flex-wrap gap-3">
          <PlayButton url={take.original}>You</PlayButton>
          <PlayButton url={take.converted}>{`${take.voice.member_name}, AI-converted`}</PlayButton>
          {take.voice.has_reference && (
            <PlayButton url={api.referenceUrl(take.voice.profile_id)}>
              {`${take.voice.member_name}, real recording`}
            </PlayButton>
          )}
        </div>
      )}
    </section>
  );
}
