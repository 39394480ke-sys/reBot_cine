import { useState } from "react";
import { gates } from "./gating";
import { run } from "./link";
import { useStore } from "./store";

// A module-wide guard also covers the interval before the next status push arrives.
let sending = false;

export function useGripper() {
  const [pending, setPending] = useState<"open" | "close" | null>(null);
  const command = async (action: "open" | "close") => {
    if (sending) return;
    const st = useStore.getState();
    const g = gates(st.conn, st.status, st.clientId, st.cameras, st.tab, st.mode, st.target);
    if (!g.gripper) {
      st.showToast(g.gripperHint);
      return;
    }
    sending = true;
    setPending(action);
    try {
      const r = await run(action === "open" ? "gripper_open" : "gripper_close");
      if (r.ok) useStore.getState().showToast(r.message || "夹爪指令已发送", false);
    } finally {
      sending = false;
      setPending(null);
    }
  };
  return { pending, command };
}
