import { useState } from "react";
import { levelCamera } from "../logic/proposals";
import { useStore } from "../logic/store";
import { useGates } from "./useGates";

let inProgress = false;

export function CameraLevelButton({ className = "" }: { className?: string }) {
  const g = useGates();
  const [checking, setChecking] = useState(false);
  const changingMode = useStore((s) => s.changingMotionMode);
  const press = async () => {
    if (inProgress || !g.gotoJoints || changingMode) return;
    inProgress = true;
    setChecking(true);
    try {
      await levelCamera();
    } catch (error) {
      useStore.getState().showToast(error instanceof Error ? error.message : "相机回正失败");
    } finally {
      inProgress = false;
      setChecking(false);
    }
  };

  const hint = g.gotoJoints ? "保持镜头位置和水平朝向，纠正横滚与俯仰"
    : !g.online ? "请先连接机械臂" : !g.mine ? "请先获取控制权" : "机械臂启用并停稳后可回正";
  return <button className={("btn sm camera-level-button " + className).trim()} type="button" title={hint} disabled={!g.gotoJoints || checking || changingMode}
    aria-busy={checking} onClick={press}>{checking ? "检查路径…" : "相机回正"}</button>;
}
