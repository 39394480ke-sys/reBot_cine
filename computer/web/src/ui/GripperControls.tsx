import { useEffect, useId, useState } from "react";
import type { Node } from "../contracts";
import type { DeviceStatus } from "../logic/deviceProtocol";
import { addGripperHold, useCompose } from "../logic/compose";
import { canMoveGripper, gripperMode, moveGripper } from "../logic/gripper";
import { setNodeOpening, useGrippers } from "../logic/gripperData";
import { useStore } from "../logic/store";

const RANGE_KEYS = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"]);

function OpeningSlider({ label, opening, disabled = false, onCommit }: {
  label: string; opening: number; disabled?: boolean; onCommit: (value: number) => void;
}) {
  const id = useId();
  const [value, setValue] = useState(opening);
  useEffect(() => setValue(opening), [opening]);
  return (
    <div className="col" style={{ gap: 4 }}>
      <label className="row lbl" htmlFor={id} style={{ justifyContent: "space-between" }}>
        <span>{label}</span><b className="mono">{value}%</b>
      </label>
      <input id={id} type="range" min={0} max={100} step={1} value={value} disabled={disabled}
        aria-valuetext={value + "% 开度"} style={{ width: "100%", touchAction: "none", accentColor: "var(--accent)" }}
        onChange={(e) => setValue(e.currentTarget.valueAsNumber)}
        onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
        onPointerUp={(e) => onCommit(e.currentTarget.valueAsNumber)}
        onPointerCancel={() => setValue(opening)}
        onKeyUp={(e) => { if (RANGE_KEYS.has(e.key)) onCommit(e.currentTarget.valueAsNumber); }}
        onBlur={() => setValue(opening)} />
      <div className="row lbl" style={{ justifyContent: "space-between" }}><span>夹紧</span><span>张开</span></div>
    </div>
  );
}

export function GripperControls() {
  const arm = useStore((s) => s.arm);
  const status = useStore((s) => s.armStatuses[arm]);
  const live = useGrippers((s) => s.live[arm]);
  const closure = (status as DeviceStatus | null)?.gripper_closure;
  const opening = typeof closure === "number" ? Math.round(100 * (1 - closure)) : live;
  const [pending, setPending] = useState(false);
  const mode = gripperMode(arm, status);
  if (!mode) return null;
  const commit = async (value: number) => {
    setPending(true);
    try { await moveGripper(arm, value); } finally { setPending(false); }
  };
  return (
    <div className="card col" role="group" aria-label="夹爪控制" style={{ gap: 5, padding: 10 }}>
      <OpeningSlider key={arm} label="夹爪开度" opening={opening} disabled={pending || !canMoveGripper(arm, status)}
        onCommit={(value) => void commit(value)} />
      <span className="dim" style={{ fontSize: "var(--fs-xs)" }}>{mode === "sim" ? "仿真开度" : "目标开度"}</span>
    </div>
  );
}

export function NodeGripper({ node }: { node: Node }) {
  const projectId = useCompose((s) => s.project?.id);
  const arm = useCompose((s) => s.editArm);
  const selectedArm = useStore((s) => s.arm);
  const status = useStore((s) => s.armStatuses[arm]);
  const simulated = useStore((s) => s.dualSim);
  const opening = useGrippers((s) => projectId ? s.projects[projectId]?.[arm]?.[node.id] : undefined);
  const current = useGrippers((s) => s.live[arm]);
  if (!projectId || (opening === undefined && !gripperMode(arm, status) && !(arm === 1 && simulated))) return null;
  const set = (value: number | null) => setNodeOpening(projectId, arm, node.id, value);
  const target = opening ?? current;
  return (
    <div className="col" role="group" aria-label="节点夹爪" style={{ gap: 6, padding: "8px 0", borderTop: "1px solid var(--line)" }}>
      <OpeningSlider key={projectId + "/" + arm + "/" + node.id} label="节点夹爪开度" opening={target} onCommit={set} />
      {opening === undefined && <span className="dim">沿用前面的开度</span>}
      <div className="row" style={{ flexWrap: "wrap", gap: 4 }}>
        <button className="btn sm" type="button" onClick={() => set(0)}>夹紧</button>
        <button className="btn sm" type="button" onClick={() => set(100)}>张开</button>
        <button className="btn sm" type="button" onClick={() => set(null)}>沿用</button>
        <button className="btn sm" type="button" disabled={selectedArm !== arm || !canMoveGripper(arm, status)}
          onClick={() => void moveGripper(arm, target)}>试一下</button>
      </div>
      <button className="btn sm" type="button" onClick={() => addGripperHold(node.id, target > 50 ? 0 : 100)}>
        {"加一步 · 原地" + (target > 50 ? "夹紧" : "张开")}
      </button>
    </div>
  );
}
