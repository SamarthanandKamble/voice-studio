import { useEffect, useState } from "react";
import type { Voice } from "../api";
import { type CallHears, isVirtual, microphoneName, type NoticeLanguage } from "../audio/call";
import { callsSupported } from "../audio/live";
import { remembered, useStudio } from "../store";

const GUIDE = "https://github.com/SamarthanandKamble/voice-studio/blob/main/docs/calls.md";
const CHOICES: [CallHears, string][] = [
  ["converted", "Converted"], ["original", "My own voice"], ["nothing", "Nothing"],
];
const NOTICES: [NoticeLanguage, string][] = [["en", "English"], ["hi", "हिन्दी"]];

/** Offers the converted voice to Zoom, Meet, Teams or any other app as a microphone. */
export function CallPanel({ voice }: { voice: Voice | null }) {
  const { session, inCall, callHears, noticePlaying, connection, ...studio } = useStudio();
  const [device, setDevice] = useState<MediaDeviceInfo | null | undefined>();
  const [language, setLanguage] = useState<NoticeLanguage>(
    remembered.get("notice") === "hi" ? "hi" : "en",
  );
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const look = async () => {
      const all = await navigator.mediaDevices.enumerateDevices();
      setDevice(all.find((d) => d.kind === "audiooutput" && isVirtual(d.label)) ?? null);
    };
    void look();
    navigator.mediaDevices.addEventListener("devicechange", look);
    return () => navigator.mediaDevices.removeEventListener("devicechange", look);
  }, [session]);
  useEffect(() => {
    // The virtual microphone was removed: nothing must fall back to the loudspeaker.
    if (inCall && device === null) void useStudio.getState().stopCall();
  }, [inCall, device]);

  const name = device ? microphoneName(device.label) : "";
  let state = "";
  if (inCall) {
    if (noticePlaying) state = "The call is hearing the AI notice";
    else if (callHears === "nothing") state = "The call hears nothing";
    else if (callHears === "original") state = "The call hears your own voice";
    else if (!voice) state = "Choose a voice below. The call hears nothing until then";
    else if (connection !== "connected") state = "Reconnecting. The call hears nothing";
    else state = `The call hears ${voice.member_name}, AI-converted`;
  }

  const toggle = async () => {
    setBusy(true);
    await (inCall ? studio.stopCall() : studio.startCall(device!.deviceId, language));
    setBusy(false);
  };

  return (
    <section aria-labelledby="call" className="space-y-4">
      <h2 id="call">Speak in a call</h2>
      {!callsSupported() ? (
        <p className="text-soft">Open this page in Chrome or Edge to use it in calls.</p>
      ) : !session ? (
        <p className="text-soft">Start the microphone first. Works with any meeting app.</p>
      ) : !device ? (
        <p className="text-soft">
          Calls need a virtual microphone, installed once on this computer.{" "}
          <a className="text-ink underline" href={GUIDE} target="_blank" rel="noreferrer">
            See how to install it
          </a>
        </p>
      ) : (
        <>
          <p className="max-w-prose">
            In Zoom, Meet, Teams or any other app, choose <strong>{name}</strong> as the microphone.
          </p>
          <div className="flex flex-wrap items-end gap-x-6 gap-y-4">
            <button
              type="button" disabled={busy} onClick={() => void toggle()}
              className={`button min-w-44 ${inCall ? "" : "button-main"}`}
            >
              {inCall ? "Stop sending to call" : "Send to call"}
            </button>
            <fieldset>
              <legend className="mb-1 text-sm font-semibold">The call hears</legend>
              <div className="flex flex-wrap rounded-lg border border-line">
                {CHOICES.map(([value, label]) => (
                  <button
                    key={value} type="button" aria-pressed={callHears === value}
                    onClick={() => studio.setCallHears(value)}
                    className="min-h-11 rounded-[7px] px-3 font-semibold aria-pressed:bg-ink aria-pressed:text-page"
                  >
                    {label}
                  </button>
                ))}
              </div>
            </fieldset>
            <label>
              <span className="mb-1 block text-sm font-semibold">AI notice in</span>
              <select
                id="notice" className="field" value={language} disabled={inCall}
                onChange={(e) => {
                  setLanguage(e.target.value as NoticeLanguage);
                  remembered.set("notice", e.target.value);
                }}
              >
                {NOTICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
          </div>
          {inCall && <p role="status" className="font-semibold">{state}</p>}
        </>
      )}
      <p className="max-w-prose text-soft">
        Before a converted voice, the call always hears a short notice that it is changed by AI, and
        a reminder every ten minutes. Only voices whose owner allowed you can be used.
      </p>
    </section>
  );
}
