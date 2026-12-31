import { describe, expect, it } from "vitest";
import { readConvertedFrame, toWav, writeMicFrame } from "./frames";
import { PlaybackQueue } from "./queue";

const block = (value: number, size = 160) => new Float32Array(size).fill(value);

describe("PlaybackQueue", () => {
  const make = () => new PlaybackQueue(1000, 100, 200, 400); // 1 sample = 1 ms

  it("waits for a little audio before it starts, then plays in order without gaps", () => {
    const queue = make();
    const out = new Float32Array(80);
    queue.push(block(0.1, 60), 5);
    expect(queue.pull(out)).toBeNull();
    expect(out.every((v) => v === 0)).toBe(true);
    queue.push(block(0.2, 60), 65);
    expect(queue.pull(out)).toBe(65);
    expect([out[0], out[59], out[60], out[79]].map((v) => v!.toFixed(1))).toEqual([
      "0.1", "0.1", "0.2", "0.2",
    ]);
  });

  it("plays silence when it runs dry and then holds back more", () => {
    const queue = make();
    const out = new Float32Array(150);
    queue.push(block(0.5, 100), 0);
    queue.pull(out);
    expect(out[99]).toBe(0.5);
    expect(out[100]).toBe(0);
    expect(queue.underflows).toBe(1);
    queue.push(block(0.5, 110), 100);
    expect(queue.pull(out)).toBeNull(); // now waits for 120 ms
    queue.push(block(0.5, 20), 210);
    expect(queue.pull(out)).not.toBeNull();
  });

  it("skips the oldest audio when too much is waiting", () => {
    const queue = make();
    for (let i = 0; i < 20; i++) queue.push(block(i / 20, 100), i * 100);
    expect(queue.waitingMs).toBeLessThanOrEqual(500);
    const out = new Float32Array(10);
    expect(queue.pull(out)).toBe(1500);
  });
});

describe("frames", () => {
  it("writes the header the engine reads", () => {
    const view = new DataView(writeMicFrame(7, 1234.4, new Float32Array([0, 1, -2])));
    expect([view.getUint32(0, true), view.getUint32(4, true)]).toEqual([7, 1234]);
    expect([8, 10, 12].map((at) => view.getInt16(at, true))).toEqual([0, 32767, -32767]);
  });

  it("reads a converted frame", () => {
    const view = new DataView(new ArrayBuffer(18));
    view.setUint32(0, 3, true);
    view.setUint32(4, 99, true);
    view.setFloat32(8, 12.5, true);
    view.setUint32(12, 1, true);
    view.setInt16(16, 16384, true);
    const frame = readConvertedFrame(view.buffer as ArrayBuffer);
    expect(frame).toMatchObject({
      sequence: 3, capturedMs: 99, computeMs: 12.5, aiConverted: true, silent: false,
    });
    expect(frame.samples[0]).toBe(0.5);
  });

  it("marks converted recordings inside the file and keeps the sizes right", async () => {
    const bytes = new Uint8Array(
      await toWav([new Float32Array(10)], 48_000, "AI-converted voice").arrayBuffer(),
    );
    const view = new DataView(bytes.buffer);
    expect(view.getUint32(4, true)).toBe(bytes.length - 8);
    const text = new TextDecoder("latin1").decode(bytes);
    expect(text).toContain("AI-converted voice");
    const data = text.indexOf("data");
    expect(data % 2).toBe(0);
    expect(view.getUint32(data + 4, true)).toBe(bytes.length - data - 8);
  });
});
