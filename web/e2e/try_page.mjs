/**
 * Uses the built page in a real browser, with recorded speech in place of the microphone.
 *
 *   node e2e/try_page.mjs OWNER.wav SPEAKER.wav [address] [folder for screenshots]
 *
 * One member teaches the app their voice and shares it; another speaks with it. Both profiles are
 * deleted at the end. Start the engine with TRAINING_SPEECH_S and TRAIN_EPOCHS set very low.
 */
import assert from "node:assert/strict";
import { chromium } from "playwright";

const [owner, speaker, address = "http://127.0.0.1:8765", shots] = process.argv.slice(2);
const mark = Math.random().toString(36).slice(2, 6);
const problems = [];

async function open(recording) {
  const browser = await chromium.launch({
    args: [
      "--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream",
      `--use-file-for-fake-audio-capture=${recording}`,
      "--autoplay-policy=no-user-gesture-required",
    ],
  });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  // The page may not fetch its own recordings, so keep them here to look at later.
  await page.addInitScript(() => {
    window.recordings = {};
    // The test browser has pretend speakers. Present one as the virtual microphone for calls.
    const list = navigator.mediaDevices.enumerateDevices.bind(navigator.mediaDevices);
    navigator.mediaDevices.enumerateDevices = async () => {
      const devices = await list();
      const output = devices.findLast((d) => d.kind === "audiooutput" && d.label);
      return devices.map((d) => d === output
        ? { kind: d.kind, deviceId: d.deviceId, groupId: d.groupId, label: "BlackHole 2ch (Virtual)" }
        : d);
    };
    // Listen in on whatever is sent straight to the device.
    const connect = AudioNode.prototype.connect;
    AudioNode.prototype.connect = function (to, ...rest) {
      if (to instanceof AudioDestinationNode) {
        window.device ??= Object.assign(to.context.createAnalyser(), { fftSize: 32768 });
        connect.call(this, window.device);
      }
      return connect.call(this, to, ...rest);
    };
    window.level = () => {
      const data = new Float32Array(window.device.fftSize);
      window.device.getFloatTimeDomainData(data);
      return Math.sqrt(data.reduce((sum, v) => sum + v * v, 0) / data.length);
    };
    const create = URL.createObjectURL;
    URL.createObjectURL = (blob) => {
      const url = create.call(URL, blob);
      window.recordings[url] = blob;
      return url;
    };
  });
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (line) => {
    // The first look at who is signed in answers 401, which the browser reports as an error.
    if (line.type() === "error" && !line.text().includes("401")) problems.push(line.text());
  });
  await page.goto(address);
  return page;
}

const click = (page, name) => page.getByRole("button", { name, exact: true }).click();
const see = (page, text, timeout = 15_000) =>
  page.getByText(text).first().waitFor({ state: "visible", timeout });
const shot = async (page, name) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
};

async function join(page, name) {
  await click(page, "Create a profile on this computer");
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Password").fill("a trial password");
  await shot(page, "1-sign-in");
  await click(page, "Create profile");
  await see(page, "Voices you can use");
}

async function leave(page) {
  await click(page, "My voice");
  await click(page, "Delete my profile");
  await click(page, "Delete my profile for good");
  await see(page, "Create a profile on this computer");
  await page.context().browser().close();
}

const asha = await open(owner);
const ravi = await open(speaker);
await join(asha, `Asha ${mark}`);
await join(ravi, `Ravi ${mark}`);

await click(asha, "My voice");
await shot(asha, "2-consent");
await asha.getByRole("checkbox").check();
await click(asha, "Start learning my voice");
await click(asha, "Start microphone");
await see(asha, "Microphone on, learning your voice");
await see(asha, /about to be built/, 90_000);
await shot(asha, "3-learned");
await click(asha, "Studio");
await click(asha, "Stop microphone");
await click(asha, "My voice");
await see(asha, "Building your voice", 60_000);
await see(asha, "Your voice is ready", 900_000);
await click(asha, "Allow");
await see(asha, "May use your voice");
await shot(asha, "4-ready");

await click(ravi, "Use this voice");
await click(ravi, "Start microphone");
await see(ravi, "Converting live", 90_000);

await ravi.getByRole("button", { name: "My own voice" }).first().click(); // for the headphones only
await click(ravi, "Send to call");
await see(ravi, "The call is hearing the AI notice");
await ravi.waitForTimeout(1500);
assert.ok(await ravi.evaluate(() => window.level()) > 0.01, "the notice is silent");
await see(ravi, /The call hears Asha .*, AI-converted/);
await ravi.waitForFunction(() => window.level() > 0.01, null, { timeout: 15_000 });
assert.match(
  await ravi.evaluate(async () => {
    const devices = await navigator.mediaDevices.enumerateDevices();
    return devices.find((d) => d.deviceId === window.device.context.sinkId)?.label ?? "default";
  }),
  /BlackHole/,
);
await shot(ravi, "call");
await click(ravi, "Record a sample");
await ravi.waitForTimeout(6000);
await ravi.getByRole("button", { name: /Stop recording/ }).click();
await ravi.getByRole("button", { name: /, AI-converted$/ }).waitFor();
await shot(ravi, "5-studio");
await ravi.setViewportSize({ width: 390, height: 844 });
await shot(ravi, "6-phone");
assert.equal(await ravi.evaluate(() => document.documentElement.scrollWidth), 390, "scrolls sideways");

const lengths = await ravi.evaluate(async () => {
  const sounds = [];
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () { sounds.push(this.src); return play.call(this); };
  for (const button of document.querySelectorAll("section[aria-labelledby=compare] .flex.gap-3:last-child button")) {
    button.click();
    await new Promise((done) => setTimeout(done, 400));
  }
  HTMLMediaElement.prototype.play = play;
  return Promise.all(sounds.map(async (url) => {
    const audio = await new AudioContext().decodeAudioData(await (window.recordings[url] ?? (await fetch(url))).arrayBuffer());
    const data = audio.getChannelData(0);
    return { seconds: audio.duration, level: Math.sqrt(data.reduce((s, v) => s + v * v, 0) / data.length) };
  }));
});
console.log("Original, converted, reference:", lengths);
assert.equal(lengths.length, 3);
assert.ok(lengths.every(({ seconds, level }) => seconds > 2 && level > 0.001), "a recording is empty");
console.log("Timings:", (await ravi.locator("dl > div").allInnerTexts()).map((t) => t.split("\n").slice(0, 2).join(": ")));

// Taking permission back must end the conversion at once.
await click(asha, "Stop sharing");
await see(ravi, "This voice is no longer available.");
await see(ravi, "No voice chosen");
await see(ravi, "The call hears nothing until then");
await ravi.waitForTimeout(1500);
assert.equal(await ravi.evaluate(() => window.level()), 0, "the call still hears something");
await click(ravi, "Stop sending to call");
await see(ravi, "Send to call");

await ravi.setViewportSize({ width: 1280, height: 900 });
await leave(ravi);
await leave(asha);
assert.deepEqual(problems, []);
console.log("Everything worked");
