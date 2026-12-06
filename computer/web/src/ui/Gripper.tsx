import { GRIPPER_SLIDER_KEYS, useGripper } from "../logic/gripper";
import { useGates } from "./useGates";

export function GripperControls() {
  const g = useGates();
  const { pending, opening, preview, commit, cancel } = useGripper(g.gripper);
  return (
    <div className="col" role="group" aria-label="夹爪控制"
      title={g.gripper ? "目标开度，不代表实测位置或夹持力度" : g.gripperHint}
      aria-busy={pending} style={{ gap: 4 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <label className="lbl" htmlFor="gripper-opening">夹爪 · 目标开度</label>
        <b className="mono">{opening}%</b>
      </div>
      <input id="gripper-opening" type="range" min={0} max={100} step={1}
        value={opening} disabled={!g.gripper || pending}
        aria-valuetext={`目标开度 ${opening}%，左侧夹紧，右侧放开`}
        aria-describedby="gripper-help" style={{ touchAction: "none" }}
        onChange={(event) => preview(Number(event.currentTarget.value))}
        onPointerDown={(event) => event.currentTarget.setPointerCapture(event.pointerId)}
        onPointerUp={(event) => void commit(Number(event.currentTarget.value))}
        onPointerCancel={cancel} onLostPointerCapture={cancel} onBlur={cancel}
        onKeyUp={(event) => {
          if (GRIPPER_SLIDER_KEYS.has(event.key)) void commit(Number(event.currentTarget.value));
        }} />
      <div className="row lbl" style={{ justifyContent: "space-between" }}>
        <span>夹紧</span><span>放开</span>
      </div>
      <span id="gripper-help" className="lbl" style={{ fontSize: "var(--fs-xs)" }}>
        {pending ? "发送中…" : !g.gripper ? g.gripperHint : "松开滑块后执行"}
      </span>
    </div>
  );
}
