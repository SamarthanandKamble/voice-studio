/**
 * The private link and learning from a meeting, in a real browser with recorded speech.
 *
 *   node e2e/try_friends.mjs FRIEND.wav MEETING.wav [address] [folder for screenshots]
 *
 * Start the engine with PUBLIC_ADDRESS pointing at its own GUEST_PORT on this computer. The meeting
 * is a page that plays MEETING.wav, in which the friend and other people talk. Both profiles are
 * deleted at the end.
 */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { chromium } from "playwright";

const [friend, meeting, address = "http://127.0.0.1:8765", shots] = process.argv.slice(2);
const mark = Math.random().toString(36).slice(2, 6);
const problems = [];

const sound = await readFile(meeting);
const server = createServer((request, response) => {
  const wav = request.url === "/sound.wav";
  response.setHeader("Content-Type", wav ? "audio/wav" : "text/html");
  response.end(wav ? sound : "<title>Made-up meeting</title><audio src=/sound.wav autoplay loop></audio>");
}).listen(0, "127.0.0.1");
await new Promise((done) => server.once("listening", done));

const browser = await chromium.launch({
  args: [
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    `--use-file-for-fake-audio-capture=${friend}`,
    "--autoplay-policy=no-user-gesture-required",
    "--auto-select-tab-capture-source-by-title=Made-up meeting",
  ],
});

async function open(url, size = { width: 1280, height: 900 }) {
  const context = await browser.newContext({ viewport: size, deviceScaleFactor: 2 });
  const page = await context.newPage();
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (line) => {
    if (line.type() === "error" && !line.text().includes("401")) problems.push(line.text());
  });
  await page.goto(url);
  return page;
}
const click = (page, name) => page.getByRole("button", { name, exact: true }).click();
const see = (page, text, timeout = 15_000) =>
  page.getByText(text).first().waitFor({ state: "visible", timeout });
const shot = async (page, name) => {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
};

const asha = await open(address);
await click(asha, "Create a profile on this computer");
await asha.getByLabel("Name").fill(`Asha ${mark}`);
await asha.getByLabel("Password").fill("a trial password");
await click(asha, "Create profile");
await click(asha, "Friends");
assert.ok(await asha.getByRole("button", { name: "Learn from this meeting" }).isDisabled());
await asha.getByLabel("Friend’s name").fill(`Meera ${mark}`);
await click(asha, "Create link");
const link = await asha.getByLabel(`Link for Meera ${mark}`).inputValue();
await shot(asha, "link");

const meera = await open(link, { width: 390, height: 844 });
await see(meera, `Asha ${mark} would like to use your voice`);
assert.ok(!meera.url().includes("#"), "the secret stays in the address");
assert.ok(await meera.getByRole("button", { name: "I agree" }).isDisabled());
await shot(meera, "guest-agree");
await meera.getByRole("checkbox").check();
await click(meera, "I agree");
await see(meera, "Say a few words");
await click(meera, "Turn on microphone");
await meera.waitForTimeout(6000);
await shot(meera, "guest-speak");
await see(meera, "All done. Thank you!", 60_000);
await shot(meera, "guest-done");
assert.equal(await meera.evaluate(() => document.documentElement.scrollWidth), 390, "scrolls sideways");

await open(`http://127.0.0.1:${server.address().port}`);
await asha.bringToFront();
await click(asha, "Learn from this meeting");
await see(asha, "Learning from a meeting");
await see(asha, `Last heard: Meera ${mark}`, 60_000);
await see(meera, "is learning from a meeting now"); // the friend can see it
await asha.waitForTimeout(8000);
await shot(asha, "meeting");
console.log(await asha.locator("section[aria-labelledby=meeting]").innerText());

await click(meera, "Pause learning"); // stops it at once on the other computer
await see(asha, "There is nobody to learn right now");
await click(meera, "Resume learning");
await see(asha, /Listening|Last heard/);
await click(asha, "Stop learning");
await see(asha, "Learn from this meeting");

await click(meera, "Delete everything");
await click(meera, "Delete for good");
await see(meera, "Everything is deleted");
await asha.getByText(`Meera ${mark}`).first().waitFor({ state: "detached", timeout: 10_000 });
await click(asha, "My voice");
await click(asha, "Delete my profile");
await click(asha, "Delete my profile for good");
await see(asha, "Create a profile on this computer");
await browser.close();
server.close();
assert.deepEqual(problems, []);
console.log("Everything worked");
