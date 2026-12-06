// Gates for components. Recomputed when status changes, but returns the same object while the
// result is unchanged, so 50 Hz status pushes do not re-render the page.

import { useRef } from "react";
import { type Gates, gates } from "../logic/gating";
import { clientIdFor } from "../logic/link";
import { type Arm, useStore } from "../logic/store";

export function useGates(arm?: Arm): Gates {
  const last = useRef<Gates | null>(null);
  return useStore((s) => {
    const g = arm === undefined || arm === s.arm
      ? gates(s.conn, s.status, s.clientId, s.cameras, s.mode, s.target)
      : gates(s.armConnections[arm]?.state ?? "offline",
          s.armStatuses[arm], clientIdFor(arm), [], "ee", null);
    const prev = last.current;
    if (prev && (Object.keys(g) as (keyof Gates)[]).every((k) => prev[k] === g[k])) return prev;
    last.current = g;
    return g;
  });
}
