import { useEffect, useRef } from "react";

const BAR = 3;
const GAP = 2;

/** The last few seconds of sound, drawn as bars that move left. */
export function Waveform({ source, label }: { source: AnalyserNode | null; label: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const element = canvas.current!;
    const pen = element.getContext("2d")!;
    const levels: number[] = [];
    const samples = new Float32Array(source?.fftSize ?? 0);
    let frame = 0;
    let last = 0;

    const draw = () => {
      const { clientWidth: width, clientHeight: height } = element;
      const scale = window.devicePixelRatio;
      if (element.width !== Math.round(width * scale)) element.width = Math.round(width * scale);
      if (element.height !== Math.round(height * scale)) element.height = Math.round(height * scale);
      pen.setTransform(scale, 0, 0, scale, 0, 0);
      pen.clearRect(0, 0, width, height);
      pen.fillStyle = getComputedStyle(element).color;
      const count = Math.ceil(width / (BAR + GAP));
      while (levels.length > count) levels.shift();
      for (let i = 0; i < count; i++) {
        const level = levels[levels.length - 1 - i] ?? 0;
        const size = Math.max(2, level * height);
        pen.fillRect(width - (i + 1) * (BAR + GAP), (height - size) / 2, BAR, size);
      }
    };
    const tick = (time: number) => {
      frame = requestAnimationFrame(tick);
      if (time - last < 33) return;
      last = time;
      source!.getFloatTimeDomainData(samples);
      const power = samples.reduce((sum, v) => sum + v * v, 0) / samples.length;
      // -60 dB is an empty bar and -10 dB a full one, so quiet speech is still visible.
      levels.push(Math.min(1, Math.max(0, (10 * Math.log10(power + 1e-9) + 60) / 50)));
      draw();
    };

    const resized = new ResizeObserver(draw);
    resized.observe(element);
    if (source) frame = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(frame);
      resized.disconnect();
    };
  }, [source]);

  return <canvas ref={canvas} role="img" aria-label={label} className="block h-24 w-full sm:h-32" />;
}
