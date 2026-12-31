/** The binary frames shared with the engine. The layout is described in engine/studio/voice/chunks.py. */
const MIC_HEADER = 8;
const OUT_HEADER = 16;

export interface ConvertedFrame {
  sequence: number;
  capturedMs: number;
  computeMs: number;
  aiConverted: boolean;
  silent: boolean;
  samples: Float32Array;
}

export function writeMicFrame(
  sequence: number,
  capturedMs: number,
  samples: Float32Array,
): ArrayBuffer {
  const buffer = new ArrayBuffer(MIC_HEADER + samples.length * 2);
  const view = new DataView(buffer);
  view.setUint32(0, sequence, true);
  view.setUint32(4, Math.max(0, Math.round(capturedMs)), true);
  samples.forEach((value, i) => {
    view.setInt16(MIC_HEADER + i * 2, Math.max(-1, Math.min(1, value)) * 32767, true);
  });
  return buffer;
}

export function readConvertedFrame(buffer: ArrayBuffer): ConvertedFrame {
  const view = new DataView(buffer);
  const flags = view.getUint32(12, true);
  const samples = new Float32Array((buffer.byteLength - OUT_HEADER) / 2);
  for (let i = 0; i < samples.length; i++) {
    samples[i] = view.getInt16(OUT_HEADER + i * 2, true) / 32768;
  }
  return {
    sequence: view.getUint32(0, true),
    capturedMs: view.getUint32(4, true),
    computeMs: view.getFloat32(8, true),
    aiConverted: (flags & 1) !== 0,
    silent: (flags & 2) !== 0,
    samples,
  };
}

/** A 16-bit mono WAV file. `comment` is stored in the file, to mark AI-converted audio. */
export function toWav(chunks: Float32Array[], rate: number, comment = ""): Blob {
  const length = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const text = new TextEncoder().encode(comment);
  const padded = text.length + 1 + ((text.length + 1) % 2);
  const info = comment ? 8 + 4 + 8 + padded : 0;
  const view = new DataView(new ArrayBuffer(44 + info + length * 2));
  let at = 0;
  const tag = (value: string) => {
    for (const letter of value) view.setUint8(at++, letter.charCodeAt(0));
  };
  const u32 = (value: number) => {
    view.setUint32(at, value, true);
    at += 4;
  };
  const u16 = (value: number) => {
    view.setUint16(at, value, true);
    at += 2;
  };
  tag("RIFF"); u32(view.byteLength - 8); tag("WAVE");
  tag("fmt "); u32(16); u16(1); u16(1); u32(rate); u32(rate * 2); u16(2); u16(16);
  if (comment) {
    tag("LIST"); u32(4 + 8 + padded); tag("INFO"); tag("ICMT"); u32(text.length + 1);
    new Uint8Array(view.buffer, at, text.length).set(text);
    at += padded;
  }
  tag("data"); u32(length * 2);
  for (const chunk of chunks) {
    for (const value of chunk) {
      view.setInt16(at, Math.max(-1, Math.min(1, value)) * 32767, true);
      at += 2;
    }
  }
  return new Blob([view.buffer as ArrayBuffer], { type: "audio/wav" });
}
