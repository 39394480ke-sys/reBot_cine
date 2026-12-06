// Camera library in the settings drawer: list, new / edit (optical-centre offset in mm), delete,
// and payload calibration of the mounted camera with its progress and result.
// The orientation is always the standard level, forward-facing mount (same as "none").

import { useState } from "react";
import type { CameraProfile } from "../contracts";
import { NO_CAMERA, cameraLabel, isCalibrated } from "../logic/gating";
import { run } from "../logic/link";
import { deleteCamera, saveCamera } from "../logic/local";
import { useStore } from "../logic/store";
import { useGates } from "./useGates";

const NAME = /^[A-Za-z0-9_-]{1,64}$/;
const LEVEL = { w: 0.70710678, x: 0, y: 0, z: 0.70710678 }; // optical frame level and facing forward at zero

interface Draft {
  name: string;
  isNew: boolean;
  hfov: string;
  xyz: [string, string, string]; // mm
}

const mm = (m: number) => (m * 1000).toFixed(1);

function Editor({ draft, setDraft }: { draft: Draft; setDraft: (d: Draft | null) => void }) {
  const cameras = useStore((s) => s.cameras);
  const showToast = useStore((s) => s.showToast);
  const save = async () => {
    const name = draft.name.trim();
    if (!NAME.test(name)) return showToast("名字只能用字母、数字、- 和 _");
    if (draft.isNew && cameras.some((c) => c.name === name)) return showToast(`已经有叫 ${name} 的相机`);
    const pos = draft.xyz.map((v) => parseFloat(v) / 1000);
    if (pos.some((v) => !Number.isFinite(v))) return showToast("偏移要填数字（毫米）");
    const hfov = draft.hfov.trim() ? Number(draft.hfov) : null;
    if (hfov !== null && (!Number.isFinite(hfov) || hfov <= 0 || hfov >= 180)) return showToast("水平视场角要大于 0 且小于 180 度");
    const old = cameras.find((c) => c.name === name);
    const profile: CameraProfile = {
      hfov_deg: hfov, name, version: old?.version ?? 0, mass: old?.mass ?? 0, com: old?.com ?? [0, 0, 0],
      calibrated_at: old?.calibrated_at ?? null, mass_measured: old?.mass_measured ?? null, note: old?.note ?? "",
      tool0_to_camera: { pos: [pos[0], pos[1], pos[2]], quat: LEVEL },
    };
    if (await saveCamera(profile)) setDraft(null);
  };
  return (
    <div className="col" style={{ gap: 8, padding: 10, border: "1px solid var(--line-2)", borderRadius: "var(--r)" }}>
      <b>{draft.isNew ? "新建相机" : `修改 ${draft.name}`}</b>
      {draft.isNew && (
        <input className="txt" aria-label="相机名字" placeholder="名字，例如 pocket3" value={draft.name}
          onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
      )}
      <label className="row">水平视场角（度）<input className="num" type="number" placeholder="未填写" value={draft.hfov} onChange={(e) => setDraft({...draft, hfov:e.target.value})} /></label>
      <span className="lbl">光心相对安装板 Ø7 孔中心的偏移（毫米，tool0 坐标系）</span>
      <div className="row">
        {(["X", "Y", "Z"] as const).map((l, i) => (
          <label key={l} className="row" style={{ gap: 4, flex: 1 }}>
            <span className="mono dim">{l}</span>
            <input className="num" style={{ width: 0, flex: 1 }} value={draft.xyz[i]}
              onChange={(e) => { const v = [...draft.xyz] as Draft["xyz"]; v[i] = e.target.value; setDraft({ ...draft, xyz: v }); }} />
          </label>
        ))}
      </div>
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button className="btn sm" type="button" onClick={() => setDraft(null)}>取消</button>
        <button className="btn sm primary" type="button" onClick={save}>保存</button>
      </div>
    </div>
  );
}

function Calibration() {
  const g = useGates();
  const current = useStore((s) => s.status?.camera.name ?? null);
  const progress = useStore((s) => s.status?.calib_progress ?? null);
  const result = useStore((s) => s.status?.calib_result ?? null);
  if (!current) return null;
  const none = current === NO_CAMERA;
  return (
    <div className="col" style={{ gap: 8 }}>
      <div className="row">
        <span>负载</span>
        <span className="grow" />
        <button className="btn sm primary" type="button" disabled={!g.calibrate}
          title={g.calibrate ? "" : "要持有控制权，并且处于保持状态"}
          onClick={() => run("calibrate_payload", { name: current })}>
          {none ? "测量（不保存）" : "校准负载"}
        </button>
      </div>
      <span style={{ fontSize: "var(--fs-sm)", color: "var(--text-dim)", lineHeight: 1.5 }}>
        机械臂会依次摆 {progress?.total ?? 10} 个姿态，全程约 2 分钟，跑完回到停放姿态。开始前确认周围和桌面没有遮挡。
        {none && " 无相机时只测量机械臂本身，不改配置。"}
      </span>
      {g.state === "CALIBRATING" && progress && (
        <div className="col" style={{ gap: 4 }}>
          <div style={{ height: 6, borderRadius: 3, background: "var(--hover)", overflow: "hidden" }}>
            <i style={{ display: "block", height: "100%", width: `${(progress.done / progress.total) * 100}%`, background: "var(--accent)" }} />
          </div>
          <span className="mono dim" style={{ fontSize: "var(--fs-xs)" }}>
            {progress.done < progress.total ? `第 ${progress.done + 1} / ${progress.total} 个姿态` : "算完了，正在回停放位"}
          </span>
        </div>
      )}
      {result && (
        <span style={{ fontSize: "var(--fs-sm)", lineHeight: 1.5, color: result.ok ? "var(--ok)" : "var(--danger)" }}>
          {cameraLabel(result.camera)}：{result.message}
          {result.ok && result.camera !== NO_CAMERA && result.com && ` · 重心 ${result.com.map((v) => mm(v)).join(", ")} mm`}
        </span>
      )}
    </div>
  );
}

export function CameraLibrary() {
  const g = useGates();
  const cameras = useStore((s) => s.cameras);
  const current = useStore((s) => s.status?.camera.name ?? null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [switching, setSwitching] = useState(false);
  const switchTo = async (name: string) => {
    if (!g.setCamera || switching || !name || name === current) return;
    setSwitching(true);
    try { await run("set_camera", { name }); }
    finally { setSwitching(false); }
  };
  const edit = (c: CameraProfile) =>
    setDraft({ name: c.name, isNew: false, hfov: c.hfov_deg == null ? "" : String(c.hfov_deg), xyz: c.tool0_to_camera.pos.map((v) => mm(v)) as Draft["xyz"] });
  const remove = async (name: string) => {
    if (window.confirm(`删除相机 ${name}？这台相机的配置和校准结果都会删掉。`)) await deleteCamera(name);
  };
  return (
    <div className="col" style={{ gap: 10 }}>
      <span className="lbl">相机设备库</span>
      <label className="row" style={{ justifyContent: "space-between" }}>
        <span>挂载相机</span>
        <select value={g.online ? (current ?? "") : ""} disabled={!g.setCamera || switching || !cameras.length}
          title={g.setCamera ? undefined : "获取控制权后，可在未启用或停稳时切换。"} onChange={(e) => void switchTo(e.target.value)}>
          {(!g.online || !current) && <option value="" disabled>—</option>}
          {g.online && current && !cameras.some((c) => c.name === current) && <option value={current}>{cameraLabel(current)}</option>}
          {cameras.map((c) => <option key={c.name} value={c.name}>{cameraLabel(c.name)}</option>)}
        </select>
      </label>
      <span className="lbl">电脑摄像头和仿真相机在监视器的「视频源」中选择。</span>
      <Calibration />
      {cameras.map((c) => {
        const cur = c.name === current;
        const cal = isCalibrated(c);
        const p = c.tool0_to_camera.pos;
        return (
          <div key={c.name} className="row" style={{ padding: "8px 10px", borderRadius: "var(--r-sm)", background: cur ? "var(--hover)" : "#202428", alignItems: "flex-start" }}>
            <div className="col" style={{ gap: 2, flex: 1, minWidth: 0 }}>
              <span>{cameraLabel(c.name)}{cur && <span className="dim">（当前）</span>}</span>
              {c.name !== NO_CAMERA && <span className="mono" style={{ fontSize: "var(--fs-xs)", color: cal ? "var(--text-dim)" : "var(--warn)" }}>
                {cal ? `已校准 · ${(c.mass * 1000).toFixed(0)} g` : "未校准"}
                {` · 偏移 ${p.map((v) => mm(v)).join(", ")} mm`}
              </span>}
            </div>
            {c.name !== NO_CAMERA && (
              <>
                <button className="btn sm" type="button" onClick={() => edit(c)}>修改</button>
                <button className="btn sm" type="button" disabled={cur} title={cur ? "当前挂载的相机不能删" : ""}
                  onClick={() => remove(c.name)}>删除</button>
              </>
            )}
          </div>
        );
      })}
      {draft ? <Editor draft={draft} setDraft={setDraft} /> : (
        <button className="btn" type="button" onClick={() => setDraft({ name: "", isNew: true, hfov: "", xyz: ["0", "0", "0"] })}>新建相机</button>
      )}
    </div>
  );
}
