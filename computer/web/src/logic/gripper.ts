import { useEffect, useRef, useState } from "react";
import type { GripperClosePayload } from "../contracts";
import { gates } from "./gating";
import { run } from "./link";
import { useStore } from "./store";

// Also covers the interval before the next status push arrives.
let sending = false;
/** Closure (0 open … 1 closed) of the last gripper command each board accepted on this page, by board
 * address. New nodes and "用当前姿态更新" record it as the node's gripper (there is no measured opening).
 * Kept here, not in the slider, so that remounting the slider (changing tabs) does not lose it. */
const closures = new Map<string, number>();
export function lastClosure(): number | null {
  return closures.get(useStore.getState().piAddress) ?? null;
}
export const GRIPPER_SLIDER_KEYS = new Set([
  "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown",
]);

export function useGripper(enabled: boolean) {
  const [pending, setPending] = useState(false);
  // A target only: the service does not report the measured gripper opening.
  const [opening, setOpening] = useState(50);
  const dirty = useRef(false);
  const address = useStore((s) => s.piAddress);
  const sent = useStore((s) => s.status?.gripper_closure ?? null);
  useEffect(() => { dirty.current = false; }, [enabled, address]);
  // follow what the board last sent (by hand or from a trajectory), unless the slider is being moved
  useEffect(() => { if (sent !== null && !dirty.current) setOpening(Math.round((1 - sent) * 100)); }, [sent]);
  const preview = (value: number) => {
    dirty.current = true;
    setOpening(value);
  };
  const cancel = () => { dirty.current = false; };
  const commit = async (value: number) => {
    if (!dirty.current) return;
    dirty.current = false;
    if (sending || !Number.isFinite(value) || value < 0 || value > 100) return;
    const st = useStore.getState();
    const g = gates(st.conn, st.status, st.clientId, st.cameras, st.tab, st.mode, st.target);
    if (!g.gripper) {
      st.showToast(g.gripperHint);
      return;
    }
    sending = true;
    setPending(true);
    try {
      // Slider runs left=closed to right=open; backend uses the inverse fraction.
      const payload = { closure: (100 - value) / 100 } satisfies GripperClosePayload;
      const r = await run("gripper_close", payload);
      if (r.ok) closures.set(address, payload.closure);
      if (r.ok) useStore.getState().showToast(`夹爪目标开度 ${value}% 指令已发送`, false);
    } finally {
      sending = false;
      setPending(false);
    }
  };
  return { pending, opening, preview, commit, cancel };
}
