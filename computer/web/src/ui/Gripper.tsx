import { useGripper } from "../logic/gripper";
import { useGates } from "./useGates";

export function GripperControls() {
  const g = useGates();
  const { pending, command } = useGripper();
  return (
    <div className="row" role="group" aria-label="夹爪控制" title={g.gripperHint}
      aria-busy={pending !== null} style={{ gap: 6 }}>
      <span className="lbl">夹爪</span>
      <button className="btn" type="button" disabled={!g.gripper || pending !== null}
        aria-label="张开夹爪" onClick={() => void command("open")}>
        {pending === "open" ? "发送中…" : "张开"}
      </button>
      <button className="btn" type="button" disabled={!g.gripper || pending !== null}
        aria-label="夹紧夹爪" onClick={() => void command("close")}>
        {pending === "close" ? "发送中…" : "夹紧"}
      </button>
    </div>
  );
}
