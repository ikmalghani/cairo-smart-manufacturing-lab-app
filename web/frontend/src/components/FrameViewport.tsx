import { useEffect, useRef, useState } from "react";
import type { Detection } from "../types";

type Fit = { left: number; top: number; width: number; height: number };

export function FrameViewport({
  src,
  detections,
  empty,
}: {
  src: string | null;
  detections: Detection[];
  empty?: string | null;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [fit, setFit] = useState<Fit>({ left: 0, top: 0, width: 0, height: 0 });

  useEffect(() => {
    const wrap = wrapRef.current;
    const img = imgRef.current;
    if (!wrap || !img) return;
    const measure = () => {
      const rect = wrap.getBoundingClientRect();
      const nw = img.naturalWidth || 1280;
      const nh = img.naturalHeight || 720;
      const scale = Math.min(rect.width / nw, rect.height / nh);
      const width = nw * scale;
      const height = nh * scale;
      setFit({
        left: (rect.width - width) / 2,
        top: (rect.height - height) / 2,
        width,
        height,
      });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(wrap);
    img.addEventListener("load", measure);
    return () => {
      observer.disconnect();
      img.removeEventListener("load", measure);
    };
  }, [src]);

  if (!src) {
    return (
      <div className="flex h-full w-full items-center justify-center bg-sidebar px-8 text-center text-[13px] text-secondary">
        {empty || ""}
      </div>
    );
  }

  return (
    <div ref={wrapRef} className="relative h-full w-full bg-sidebar">
      <img ref={imgRef} src={src} alt="Live camera" className="h-full w-full object-contain" />
      <div className="pointer-events-none absolute" style={fit}>
        {detections.map((item) => {
          const [x1, y1, x2, y2] = item.bbox;
          return (
            <div
              key={`${item.label}-${x1}`}
              className="absolute border border-signal"
              style={{
                left: `${x1 * 100}%`,
                top: `${y1 * 100}%`,
                width: `${(x2 - x1) * 100}%`,
                height: `${(y2 - y1) * 100}%`,
              }}
            >
              <span className="num absolute left-0 top-0 whitespace-nowrap bg-page px-1 text-[12px] text-ink">
                {item.label} {item.conf.toFixed(2)}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
