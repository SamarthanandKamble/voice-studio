import { useEffect, useState } from "react";
import type { Voice } from "../api";
import { isVirtual } from "../audio/call";
import type { Connection, Monitor } from "../audio/live";
import { remembered, useStudio } from "../store";
import { CallPanel } from "./CallPanel";
import { Compare } from "./Compare";
import { useVoices, Voices } from "./Voices";
import { Waveform } from "./Waveform";

const MONITORS: [Monitor, string][] = [
  ["converted", "Converted"], ["original", "My own voice"], ["off", "Nothing"],
];
const CONNECTIONS: Record<Connection, string> = {
  connecting: "Connecting", connected: "Connected", reconnecting: "Reconnecting", closed: "Off",
};

export function Studio() {
  const voices = useVoices();
  const target = useStudio((s) => s.target);
  const voice = voices.value?.[0].find((v) => v.profile_id === target) ?? null;
  return (
    <main className="mx-auto max-w-6xl space-y-12 px-4 py-8 sm:px-8">
      <LivePanel voice={voice} />
      <CallPanel voice={voice} />
      <Voices list={voices} />
      <Compare voice={voice} />
      <Timings />
    </main>
  );
}

function LivePanel({ voice }: { voice: Voice | null }) {
  const { session, starting, connection, target, loading, monitor, metrics, ...studio } = useStudio();
  const converting = session !== null && target !== null;

  let state = "Microphone off";
  if (starting) state = "Starting the microphone";
  else if (session && connection !== "connected") state = `${CONNECTIONS[connection]} to the engine`;
  else if (loading) state = "Loading the voice. The first time can take a minute";
  else if (converting && metrics?.finding_pitch !== false) state = "Say something to begin";
  else if (converting) state = "Converting live";
  else if (session) state = "Microphone on. Choose a voice below";

  return (
    <section aria-label="Live conversion" className="overflow-hidden rounded-2xl border border-line">
      <div className="grid md:grid-cols-2">
        <div className="space-y-4 p-5 sm:p-6">
          <h2>You</h2>
          <Waveform source={session?.input ?? null} label="Sound from your microphone" />
        </div>
        <div className="space-y-4 bg-voice p-5 text-voice-ink sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-x-4">
            <h2 className="truncate">{voice?.member_name ?? "No voice chosen"}</h2>
            {target && <p className="font-semibold">AI-converted voice</p>}
          </div>
          <Waveform source={converting ? session.output : null} label="Converted sound" />
        </div>
      </div>
      <div className="flex flex-wrap items-end gap-x-6 gap-y-4 border-t border-line p-5 sm:p-6">
        <button
          type="button" disabled={starting}
          className="button button-main min-w-44"
          onClick={() => (session ? studio.stopMicrophone() : void studio.startMicrophone())}
        >
          {session ? "Stop microphone" : "Start microphone"}
        </button>
        <MicrophonePicker />
        <fieldset>
          <legend className="mb-1 text-sm font-semibold">You hear</legend>
          <div className="flex flex-wrap rounded-lg border border-line">
            {MONITORS.map(([value, label]) => (
              <button
                key={value} type="button" aria-pressed={monitor === value}
                onClick={() => studio.setMonitor(value)}
                className="min-h-11 rounded-[7px] px-3 font-semibold aria-pressed:bg-ink aria-pressed:text-page"
              >
                {label}
              </button>
            ))}
          </div>
        </fieldset>
        <p role="status" className="basis-full font-semibold">{state}</p>
        <p className="basis-full text-soft">
          Wear headphones. From a speaker, the converted voice would go back into your microphone.
        </p>
      </div>
    </section>
  );
}

function MicrophonePicker() {
  const session = useStudio((s) => s.session);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [chosen, setChosen] = useState(remembered.get("microphone") ?? "");

  useEffect(() => {
    // Browsers name the microphones only once one has been allowed, hence the look per session.
    const look = async () => {
      const all = await navigator.mediaDevices.enumerateDevices();
      setDevices(all.filter((d) => d.kind === "audioinput" && d.deviceId && d.deviceId !== "default" && !isVirtual(d.label)));
    };
    void look();
    navigator.mediaDevices.addEventListener("devicechange", look);
    return () => navigator.mediaDevices.removeEventListener("devicechange", look);
  }, [session]);

  return (
    <label className="min-w-0 basis-56">
      <span className="mb-1 block text-sm font-semibold">Microphone</span>
      <select
        id="microphone" className="field" value={chosen} disabled={session !== null}
        onChange={(e) => {
          setChosen(e.target.value);
          remembered.set("microphone", e.target.value);
        }}
      >
        <option value="">This computer’s default</option>
        {devices.map((d) => (
          <option key={d.deviceId} value={d.deviceId}>{d.label || "Microphone"}</option>
        ))}
      </select>
    </label>
  );
}

function Timings() {
  const { metrics, latencyMs, underflows, connection, session } = useStudio();
  const ms = (value: number | null | undefined) => (value == null ? "–" : `${Math.round(value)} ms`);
  const factor = metrics?.real_time_factor;
  const rows: [string, string, string][] = [
    ["Total delay", ms(latencyMs), "From your mouth to your headphones. The goal is 300 to 500 ms."],
    ["Conversion time", ms(metrics?.compute_ms), "Spent on each piece of sound."],
    [
      "Load", factor == null ? "–" : `${Math.round(factor * 100)}%`,
      factor != null && factor > 0.9
        ? "This computer cannot keep up, so sound is skipped. Close other apps."
        : "Conversion time as a share of the sound’s length. It must stay under 100%.",
    ],
    ["Waiting sound", ms(metrics?.buffer_ms), "Recorded but not converted yet."],
    ["Skipped pieces", session ? String(metrics?.dropped_chunks ?? 0) : "–", "Left out to keep the delay short."],
    ["Gaps heard", session ? String(underflows) : "–", "Times the converted sound ran out."],
    ["Engine", CONNECTIONS[connection], "The part of the app that converts your voice."],
    ["Method", "RVC v2", "The model behind each voice."],
  ];
  return (
    <section aria-labelledby="timings" className="space-y-4">
      <h2 id="timings">Speed and delay</h2>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-6 md:grid-cols-4">
        {rows.map(([name, value, note]) => (
          <div key={name} className="border-t border-line pt-3">
            <dt className="font-semibold">{name}</dt>
            <dd className="text-2xl font-bold tabular-nums">{value}</dd>
            <dd className="text-sm text-soft">{note}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
