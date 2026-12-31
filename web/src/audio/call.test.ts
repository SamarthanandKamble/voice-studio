import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CallOutput, isVirtual, microphoneName, type Notices, REMINDER_MS } from "./call";

class FakeSource {
  buffer: unknown = null;
  onended: (() => void) | null = null;
  playing = false;
  connect() {}
  start() { this.playing = true; }
  stop() { this.playing = false; }
  finish() { this.playing = false; this.onended?.(); }
}

function setUp() {
  const gains: { gain: { value: number }; connect: () => void; disconnect: () => void }[] = [];
  const sources: FakeSource[] = [];
  const context = {
    createGain: () => {
      const node = { gain: { value: 1 }, connect: () => {}, disconnect: () => {} };
      gains.push(node);
      return node;
    },
    createBufferSource: () => {
      const source = new FakeSource();
      sources.push(source);
      return source;
    },
  } as unknown as BaseAudioContext;
  const notices = { start: "start", reminder: "reminder" } as unknown as Notices;
  const output = new CallOutput(context, notices, () => {});
  return {
    output, sources,
    converted: () => gains[1]!.gain.value,
    original: () => gains[2]!.gain.value,
  };
}

describe("CallOutput", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("lets no converted sound through before the notice has finished", () => {
    const { output, sources, converted } = setUp();
    expect(converted()).toBe(0);
    output.set("converted", "asha");
    expect([sources.length, sources[0]!.buffer, converted()]).toEqual([1, "start", 0]);
    output.set("converted", "asha"); // asking twice neither restarts nor skips it
    expect([sources.length, converted()]).toEqual([1, 0]);
    sources[0]!.finish();
    expect(converted()).toBe(1);
  });

  it("announces every new voice, and every return to a converted one", () => {
    const { output, sources, converted, original } = setUp();
    output.set("converted", "asha");
    sources[0]!.finish();
    output.set("converted", "ravi");
    expect([sources.length, converted()]).toEqual([2, 0]);
    sources[1]!.finish();
    output.set("original", "ravi");
    expect([converted(), original()]).toEqual([0, 1]);
    output.set("converted", "ravi");
    expect([sources.length, converted(), original()]).toEqual([3, 0, 0]);
  });

  it("opens nothing when the choice changes during the notice", () => {
    const { output, sources, converted } = setUp();
    output.set("converted", "asha");
    const first = sources[0]!;
    output.set("nothing", "asha");
    first.finish();
    expect(first.playing).toBe(false);
    expect(converted()).toBe(0);
    output.set("converted", null);
    expect([sources.length, converted()]).toEqual([1, 0]);
  });

  it("reminds the call every ten minutes, and stops when it is over", () => {
    const { output, sources, converted } = setUp();
    output.set("converted", "asha");
    sources[0]!.finish();
    vi.advanceTimersByTime(REMINDER_MS);
    expect([sources[1]!.buffer, converted()]).toEqual(["reminder", 0.2]);
    sources[1]!.finish();
    expect(converted()).toBe(1);
    output.close();
    vi.advanceTimersByTime(REMINDER_MS * 3);
    expect([sources.length, converted()]).toEqual([2, 0]);
  });
});

it("knows virtual devices, and what the meeting app calls them", () => {
  expect(isVirtual("BlackHole 2ch (Virtual)")).toBe(true);
  expect(isVirtual("CABLE Input (VB-Audio Virtual Cable)")).toBe(true);
  expect(isVirtual("MacBook Air Speakers (Built-in)")).toBe(false);
  expect(microphoneName("BlackHole 2ch (Virtual)")).toBe("BlackHole 2ch");
  expect(microphoneName("CABLE Input (VB-Audio Virtual Cable)")).toContain("CABLE Output");
});
