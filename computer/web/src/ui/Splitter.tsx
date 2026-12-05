// Drag bar between the upper views (monitor, 3D) and the lower workspace. The height is
// remembered in this browser; double-click goes back to the automatic height.

import { type PointerEvent, useEffect, useRef, useState } from "react";

const KEY = "upper_height";
const LOWER_MIN = 420;
const LOWER_DEFAULT = 500; // room for the project bar, node clearance, and both control cards
const UPPER_MIN = 240;
const CHROME = 56 + 12 + 12; // status bar, top padding, the bar itself

const auto = (lower = LOWER_DEFAULT) => Math.max(UPPER_MIN, innerHeight - CHROME - lower);
const clamp = (h: number) => Math.round(Math.max(UPPER_MIN, Math.min(auto(LOWER_MIN), h)));

function saved(): number | null {
  try {
    const v = Number(localStorage.getItem(KEY));
    return v > 0 ? v : null;
  } catch {
    return null;
  }
}

function remember(h: number | null) {
  try {
    if (h === null) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, String(h));
  } catch {
    /* private window: just not remembered */
  }
}

/** Height of the upper row: the dragged value or the automatic split. */
export function useUpperHeight(): [number, (h: number | null) => void] {
  const [chosen, setChosen] = useState<number | null>(saved);
  const [, setTick] = useState(0);
  useEffect(() => {
    const onResize = () => setTick((t) => t + 1);
    addEventListener("resize", onResize);
    return () => removeEventListener("resize", onResize);
  }, []);
  const set = (h: number | null) => {
    setChosen(h);
    remember(h);
  };
  return [chosen === null ? auto() : clamp(chosen), set];
}

export function Splitter({ height, onChange }: { height: number; onChange: (h: number | null) => void }) {
  const start = useRef<{ y: number; h: number } | null>(null);
  const [drag, setDragging] = useState(false);
  const setDrag = (s: { y: number; h: number } | null) => {
    start.current = s;
    setDragging(s !== null);
  };
  const down = (e: PointerEvent<HTMLDivElement>) => {
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* moves over the bar still work */
    }
    setDrag({ y: e.clientY, h: height });
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const s = start.current;
    if (s) onChange(clamp(s.h + e.clientY - s.y));
  };
  return (
    <div
      role="separator"
      aria-orientation="horizontal"
      aria-label="拖动调整上下高度，双击恢复自动"
      title="拖动调整上下高度，双击恢复自动"
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={() => setDrag(null)}
      onPointerCancel={() => setDrag(null)}
      onDoubleClick={() => onChange(null)}
      style={{ height: 12, flex: "none", cursor: "row-resize", display: "flex", alignItems: "center", justifyContent: "center", touchAction: "none" }}
    >
      <i style={{ width: 44, height: 3, borderRadius: 2, background: drag ? "var(--accent)" : "var(--line-2)" }} />
    </div>
  );
}
