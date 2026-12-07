import { create } from "zustand";
import { levelCamera } from "../logic/proposals";
import { useStore } from "../logic/store";
import { armHasCamera } from "../logic/tableScene";
import { useGates } from "./useGates";

const useLeveling = create<{ mode: "full" | "roll" | null }>(() => ({ mode: null }));

export function CameraLevelButton({ className = "", rollOnly = false }: { className?: string; rollOnly?: boolean }) {
  const g = useGates();
  const pending = useLeveling((s) => s.mode);
  const mode = rollOnly ? "roll" : "full";
  const label = rollOnly ? "横滚轴回正" : "相机回正";
  const changingMode = useStore((s) => s.changingMotionMode);
  const hasCamera = useStore((s) => armHasCamera(s.dualSim, s.arm));
  if (!hasCamera) return null;
  const press = async () => {
    if (useLeveling.getState().mode || !g.gotoJoints || changingMode) return;
    useLeveling.setState({ mode });
    try {
      await levelCamera(rollOnly);
    } catch (error) {
      useStore.getState().showToast(error instanceof Error ? error.message : label + "失败");
    } finally {
      useLeveling.setState({ mode: null });
    }
  };

  const actionHint = rollOnly ? "只纠正横滚，保留当前光轴和俯仰角" : "保持镜头位置和水平朝向，纠正横滚与俯仰";
  const hint = g.gotoJoints ? actionHint
    : !g.online ? "请先连接机械臂" : !g.mine ? "请先获取控制权" : "机械臂启用并停稳后可回正";
  return <button className={("btn sm camera-level-button " + className).trim()} type="button" title={hint}
    disabled={!g.gotoJoints || pending !== null || changingMode} aria-busy={pending === mode}
    onClick={press}>{pending === mode ? "检查路径…" : label}</button>;
}
