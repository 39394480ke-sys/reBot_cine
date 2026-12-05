import { Component, type ReactNode, useEffect, useRef, useState } from "react";
import type { RobotState } from "../contracts";
import { ProductView, SpaceView } from "./Scene";
import {
  addShot,
  assistant,
  busy,
  canMove,
  clearPreview,
  command,
  createProject,
  deg,
  deleteProject,
  deleteShot,
  duration,
  editShot,
  goToShot,
  moveCamera,
  notify,
  powerOn,
  preset,
  preview,
  project,
  rad,
  renameProject,
  reorderShot,
  resetSample,
  seek,
  selectProject,
  shutdown,
  simulateDisconnect,
  simulateFault,
  startSimulation,
  undo,
  useDemo,
  viewAt,
  type CameraView,
  type Shot,
} from "./model";

const stateText: Record<RobotState, string> = {
  DISCONNECTED: "未连接",
  DISABLED: "未使能",
  HOLD: "保持",
  GRAVITY_COMP: "手推中",
  TELEOP: "遥控中",
  MOVING_TO_START: "移到起点中",
  MOVING_TO_POSE: "前往机位",
  PARKING: "回停放位",
  CALIBRATING: "校准中",
  RUNNING: "运镜中",
  PAUSED: "已暂停",
  FAULT: "故障",
};
const routeNames = {
  joint: "关节（示意）",
  linear: "直线",
  spline: "平滑",
  orbit: "环绕",
};
type IconName =
  | "power"
  | "play"
  | "pause"
  | "stop"
  | "plus"
  | "arrow"
  | "close"
  | "grid"
  | "lock"
  | "camera"
  | "undo"
  | "redo"
  | "spark"
  | "folder"
  | "settings"
  | "check"
  | "chevron";
const paths: Record<IconName, ReactNode> = {
  power: (
    <>
      <path d="M12 3v8" />
      <path d="M7 5.5a8 8 0 1 0 10 0" />
    </>
  ),
  play: <path d="m8 5 11 7-11 7Z" />,
  pause: (
    <>
      <path d="M8 5v14M16 5v14" />
    </>
  ),
  stop: <rect x="6" y="6" width="12" height="12" rx="2" />,
  plus: <path d="M12 5v14M5 12h14" />,
  arrow: <path d="M5 12h14m-6-6 6 6-6 6" />,
  close: <path d="m6 6 12 12M6 18 18 6" />,
  grid: (
    <>
      <rect x="4" y="4" width="16" height="16" rx="2" />
      <path d="M9 4v16M15 4v16M4 9h16M4 15h16" />
    </>
  ),
  lock: (
    <>
      <rect x="6" y="10" width="12" height="10" rx="2" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3" />
    </>
  ),
  camera: (
    <>
      <rect x="3" y="6" width="18" height="14" rx="3" />
      <circle cx="12" cy="13" r="4" />
      <path d="M8 6 9 3h6l1 3" />
    </>
  ),
  undo: (
    <>
      <path d="m8 4-5 5 5 5" />
      <path d="M3 9h10a7 7 0 0 1 7 7v3" />
    </>
  ),
  redo: (
    <>
      <path d="m16 4 5 5-5 5" />
      <path d="M21 9H11a7 7 0 0 0-7 7v3" />
    </>
  ),
  spark: (
    <>
      <path d="m12 3 2.8 6.2L21 12l-6.2 2.8L12 21l-2.8-6.2L3 12l6.2-2.8Z" />
      <path d="M20 2v4m-2-2h4" />
    </>
  ),
  folder: <path d="M3 7V5a2 2 0 0 1 2-2h5l3 4h6a2 2 0 0 1 2 2v10H3Z" />,
  settings: (
    <>
      <path d="M4 7h16M4 17h16" />
      <circle cx="9" cy="7" r="3" />
      <circle cx="16" cy="17" r="3" />
    </>
  ),
  check: <path d="m5 12 4 4L19 6" />,
  chevron: <path d="m8 4 8 8-8 8" />,
};
function Icon({ name, size = 17 }: { name: IconName; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  );
}
class SceneBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <div className="scene-fallback">
        三维画面暂不可用，请启用浏览器图形加速。
        <small>你仍可以编辑机位和体验模拟流程。</small>
      </div>
    ) : (
      this.props.children
    );
  }
}
function NumberField({
  label,
  value,
  min,
  max,
  step = 1,
  onChange,
  disabled,
}: {
  label: string;
  value: number;
  min?: number;
  max?: number;
  step?: number;
  onChange: (n: number) => void;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState(String(Math.round(value * 100) / 100));
  useEffect(() => setDraft(String(Math.round(value * 100) / 100)), [value]);
  const commit = () => {
    const parsed = draft.trim() === "" ? NaN : Number(draft);
    if (!Number.isFinite(parsed)) {
      setDraft(String(value));
      return;
    }
    const result = Math.max(
      min ?? -Infinity,
      Math.min(max ?? Infinity, parsed),
    );
    if (Math.abs(result - value) > 1e-8) onChange(result);
    setDraft(String(Math.round(result * 100) / 100));
  };
  return (
    <label className="studio-number">
      <span>{label}</span>
      <input
        type="number"
        aria-label={label}
        value={draft}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          if (e.key === "Escape") {
            setDraft(String(value));
            e.currentTarget.blur();
          }
        }}
      />
    </label>
  );
}
function Thumbnail({ shot, index }: { shot: Shot; index: number }) {
  if (shot.image)
    return (
      <img src={shot.image} alt={`${shot.name}机位截图`} draggable={false} />
    );
  const shift = deg(shot.view.az) * 0.35;
  return (
    <svg viewBox="0 0 180 104" aria-hidden="true">
      <defs>
        <radialGradient id={`thumb-bg-${index}`}>
          <stop stopColor="#8b8b76" />
          <stop offset="1" stopColor="#30382f" />
        </radialGradient>
        <linearGradient id={`thumb-glass-${index}`}>
          <stop stopColor="#705022" />
          <stop offset=".5" stopColor="#d2af66" />
          <stop offset="1" stopColor="#775426" />
        </linearGradient>
      </defs>
      <rect width="180" height="104" fill={`url(#thumb-bg-${index})`} />
      <ellipse
        cx={90 + shift}
        cy="94"
        rx="43"
        ry="6"
        fill="#111b13"
        opacity=".4"
      />
      <g
        transform={`translate(${shift} 0) translate(90 58) scale(${0.76 / shot.view.distance}) translate(-90 -58)`}
      >
        <rect x="65" y="88" width="50" height="7" rx="3" fill="#a6a28c" />
        <rect
          x="76"
          y="36"
          width="28"
          height="52"
          rx="5"
          fill={`url(#thumb-glass-${index})`}
        />
        <rect x="80" y="53" width="20" height="24" rx="1" fill="#e8e3d4" />
        <path
          d="M83 60h14m-14 3h14m-10 5h6"
          stroke="#746a4e"
          strokeWidth="1.2"
        />
        <rect x="82" y="29" width="16" height="10" fill="#b7a371" />
        <rect x="78" y="17" width="24" height="16" rx="3" fill="#21251f" />
      </g>
    </svg>
  );
}
function snapshot() {
  const canvas = document.querySelector<HTMLCanvasElement>(
    ".studio-monitor canvas",
  );
  if (!canvas) return;
  try {
    const small = document.createElement("canvas");
    small.width = 256;
    small.height = 144;
    small.getContext("2d")!.drawImage(canvas, 0, 0, small.width, small.height);
    return small.toDataURL("image/png");
  } catch {
    return;
  }
}

function useKeyboard() {
  useEffect(() => {
    const keys = new Set<string>();
    let raf = 0,
      last = performance.now();
    const clear = () => keys.clear();
    const down = (event: KeyboardEvent) => {
      if (document.querySelector('[aria-modal="true"]')) return;
      if (
        (event.target as HTMLElement).closest(
          "input,textarea,select,[contenteditable=true]",
        )
      )
        return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        undo(event.shiftKey);
        return;
      }
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if ("wasdqe".includes(key) && key.length === 1 && canMove()) {
        event.preventDefault();
        keys.add(key);
      }
    };
    const up = (event: KeyboardEvent) => keys.delete(event.key.toLowerCase());
    const tick = (time: number) => {
      const dt = Math.min(0.05, (time - last) / 1000);
      last = time;
      if (document.querySelector('[aria-modal="true"]')) keys.clear();
      if (keys.size && canMove() && !document.hidden) {
        const s = useDemo.getState(),
          v = s.view,
          scale = (s.speed / 100) * dt;
        const horizontal = Number(keys.has("d")) - Number(keys.has("a"));
        const vertical = Number(keys.has("w")) - Number(keys.has("s"));
        const depth = Number(keys.has("e")) - Number(keys.has("q"));
        moveCamera({
          ...v,
          az: v.az + horizontal * scale,
          el: v.el + vertical * scale,
          distance: v.distance + depth * scale * 0.5,
        });
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", clear);
    document.addEventListener("visibilitychange", clear);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", clear);
      document.removeEventListener("visibilitychange", clear);
    };
  }, []);
}

function Monitor({
  portrait,
  grid,
  cross,
  tracking,
  onTrack,
  onGrid,
}: {
  portrait: boolean;
  grid: boolean;
  cross: boolean;
  tracking: boolean;
  onTrack: () => void;
  onGrid: () => void;
}) {
  const s = useDemo();
  const dragging = useRef<{
    x: number;
    y: number;
    view: CameraView;
    pointer: number;
  } | null>(null);
  const wheelArea = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = wheelArea.current;
    if (!element) return;
    const wheel = (event: WheelEvent) => {
      const current = useDemo.getState();
      const handAllowed =
        current.arm === "GRAVITY_COMP" && current.owner && current.connected;
      if (!canMove() && !handAllowed) return;
      event.preventDefault();
      moveCamera(
        { distance: current.view.distance + event.deltaY * 0.0005 },
        handAllowed,
      );
    };
    element.addEventListener("wheel", wheel, { passive: false });
    return () => element.removeEventListener("wheel", wheel);
  }, []);
  const hand = s.arm === "GRAVITY_COMP" && s.owner && s.connected;
  const enabled = canMove() || hand;
  const activeTrack = tracking && enabled && !s.showPreview;
  return (
    <section
      className={`studio-monitor ${portrait ? "portrait" : ""}`}
      aria-label="模拟相机监视器"
    >
      <div
        className="monitor-picture"
        ref={wheelArea}
        onPointerDown={(e) => {
          if ((e.target as HTMLElement).closest("button")) return;
          if (!enabled)
            return notify("先启动模拟器、获取控制权并使能，即可拖动画面摆机位");
          clearPreview();
          dragging.current = {
            x: e.clientX,
            y: e.clientY,
            view: { ...s.view },
            pointer: e.pointerId,
          };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          const drag = dragging.current;
          if (!drag || drag.pointer !== e.pointerId) return;
          const x = e.clientX - drag.x,
            y = e.clientY - drag.y,
            rate = Math.max(0.2, s.speed / 60);
          moveCamera(
            s.locked
              ? {
                  az: drag.view.az + x * 0.003 * rate,
                  el: drag.view.el + y * 0.003 * rate,
                }
              : {
                  x: drag.view.x - x * 0.0008 * rate,
                  y: drag.view.y + y * 0.0008 * rate,
                },
            hand,
          );
        }}
        onPointerUp={() => {
          dragging.current = null;
        }}
        onPointerCancel={() => {
          dragging.current = null;
        }}
        onLostPointerCapture={() => {
          dragging.current = null;
        }}
      >
        <SceneBoundary>
          <ProductView tracking={activeTrack} />
        </SceneBoundary>
        <div className="monitor-top">
          <span className="source-label">
            <span className="studio-dot" />
            {s.showPreview ? "镜头预览" : "虚拟相机"}
            <span className="quiet"> / 3D SCENE</span>
          </span>
          <span className="monitor-counter">
            {s.showPreview
              ? `${s.previewTime.toFixed(1)}s / ${duration(project()).toFixed(1)}s`
              : "50mm · 虚拟镜头"}
          </span>
        </div>
        {grid && (
          <div className="monitor-thirds" aria-hidden="true">
            <i />
            <i />
            <i />
            <i />
          </div>
        )}
        {cross && <div className="monitor-cross" aria-hidden="true" />}
        {activeTrack && (
          <div className="monitor-tracking">
            <span>模拟跟踪 · 虚拟商品</span>
          </div>
        )}
        {s.locked && (
          <button
            className="subject-lock"
            onClick={() => {
              useDemo.setState({ locked: false });
              notify("已解锁商品 · 拖动画面改为平移");
            }}
          >
            <Icon name="lock" size={12} /> 商品已锁定 <span>×</span>
          </button>
        )}
        {s.showPreview && (
          <div className="preview-label">
            仅预览 · 模拟机械臂保持原位
            <button onClick={clearPreview}>
              返回当前机位 <Icon name="arrow" size={13} />
            </button>
          </div>
        )}
        {s.countdown !== null && (
          <div className="countdown">
            <strong>{Math.ceil(s.countdown)}</strong>
            <span>即将开始模拟运镜</span>
            <small>此演示不会控制相机录像</small>
          </div>
        )}
        <div className="monitor-bottom">
          <span>
            <i />
            {s.arm === "RUNNING"
              ? "模拟运镜中"
              : hand
                ? "模拟手摆"
                : s.showPreview
                  ? "预览中"
                  : "画面由浏览器实时绘制"}
          </span>
          <span>
          LOCAL <b>SIM</b>
          </span>
        </div>
      </div>
      <div className="monitor-toolbar">
        <span className="drag-hint">
          <Icon name="camera" size={14} />
          {hand
            ? "拖动画面模拟手摆"
            : s.locked
              ? "拖动环绕 · 滚轮推拉"
              : "拖动平移 · 滚轮推拉"}
        </span>
        <span className="toolbar-spacer" />
        <button
          className={s.locked ? "active" : ""}
          disabled={busy()}
          onClick={() => useDemo.setState({ locked: !s.locked })}
        >
          <Icon name="lock" size={13} />
          {s.locked ? "已锁定" : "锁定商品"}
        </button>
        <button
          className={tracking ? "active" : ""}
          disabled={!enabled}
          onClick={onTrack}
        >
          模拟跟踪
        </button>
        <button
          className={grid ? "active" : ""}
          onClick={onGrid}
          title="构图九宫格"
          aria-label="构图九宫格"
        >
          <Icon name="grid" size={15} />
        </button>
      </div>
    </section>
  );
}

function Inspector() {
  const s = useDemo(),
    current = project(),
    shot = current.shots.find((x) => x.id === s.selected);
  if (!shot)
    return (
      <div className="inspector-empty">
        <Icon name="camera" size={30} />
        <p>选一个机位，细调构图</p>
        <small>或记下当前画面，开始你的镜头。</small>
      </div>
    );
  const index = current.shots.indexOf(shot),
    off = busy();
  const changeView = (patch: Partial<CameraView>) =>
    editShot(shot.id, { view: { ...shot.view, ...patch }, image: undefined });
  return (
    <div className="studio-inspector">
      <div className="section-caption">
        机位 {String(index + 1).padStart(2, "0")}
        <span>CAMERA POSE</span>
      </div>
      <label className="inspector-name">
        <span>机位名称</span>
        <input
          key={shot.id}
          aria-label="机位名称"
          defaultValue={shot.name}
          maxLength={90}
          disabled={off}
          onBlur={(e) => {
            if (e.target.value.trim() && e.target.value !== shot.name)
              editShot(shot.id, { name: e.target.value.trim() });
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") e.currentTarget.blur();
          }}
        />
      </label>
      <div className="number-grid">
        <NumberField
          label="方位角 °"
          value={deg(shot.view.az)}
          min={-85}
          max={85}
          disabled={off}
          onChange={(v) => changeView({ az: rad(v) })}
        />
        <NumberField
          label="俯角 °"
          value={deg(shot.view.el)}
          min={3}
          max={68}
          disabled={off}
          onChange={(v) => changeView({ el: rad(v) })}
        />
        <NumberField
          label="距离 cm"
          value={shot.view.distance * 100}
          min={48}
          max={150}
          disabled={off}
          onChange={(v) => changeView({ distance: v / 100 })}
        />
        <NumberField
          label="滚转 °"
          value={deg(shot.view.roll)}
          min={-30}
          max={30}
          disabled={off}
          onChange={(v) => changeView({ roll: rad(v) })}
        />
        <NumberField
          label="停留 秒"
          value={shot.dwell}
          min={0}
          max={10}
          step={0.5}
          disabled={off}
          onChange={(v) => editShot(shot.id, { dwell: v })}
        />
        {index < current.shots.length - 1 && (
          <NumberField
            label="下一段 秒"
            value={shot.seconds}
            min={0.5}
            max={30}
            step={0.5}
            disabled={off}
            onChange={(v) => editShot(shot.id, { seconds: v })}
          />
        )}
      </div>
      {index < current.shots.length - 1 && (
        <label className="route-select">
          下一段路线
          <select
            aria-label="下一段路线"
            disabled={off}
            value={shot.route}
            onChange={(e) =>
              editShot(shot.id, { route: e.target.value as Shot["route"] })
            }
          >
            {Object.entries(routeNames).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="inspector-actions">
        <button disabled={off} onClick={() => goToShot(shot.id)}>
          模拟走到这里 <Icon name="arrow" size={13} />
        </button>
        <button
          disabled={!canMove()}
          onClick={() =>
            editShot(shot.id, { view: { ...s.view }, image: snapshot() })
          }
        >
          替换为当前机位
        </button>
      </div>
      <div className="inspector-reorder">
        <button
          disabled={off || index === 0}
          onClick={() => reorderShot(shot.id, -1)}
        >
          ← 前移
        </button>
        <button
          disabled={off || index === current.shots.length - 1}
          onClick={() => reorderShot(shot.id, 1)}
        >
          后移 →
        </button>
        <button
          className="danger-text"
          disabled={off}
          onClick={() => deleteShot(shot.id)}
        >
          删除机位
        </button>
      </div>
      <p className="panel-note">
        这些是虚拟相机参数。路径是交互示意，未经真实运动学、碰撞和速度限制验证。
      </p>
    </div>
  );
}
function Manual() {
  const s = useDemo(),
    off = !canMove();
  const step = (patch: Partial<CameraView>) => moveCamera(patch);
  return (
    <div className="manual-panel">
      <div className="section-caption">
        摆机位<span>MANUAL</span>
      </div>
      <p>
        按住画面拖动，也可以用 W / S 升降、A / D 环绕、Q / E
        推拉。松开即停止本地变化。
      </p>
      <label className="speed-label">
        操作速度 <b>{s.speed}%</b>
        <input
          aria-label="操作速度"
          type="range"
          min="5"
          max="100"
          value={s.speed}
          onChange={(e) => useDemo.setState({ speed: +e.target.value })}
        />
      </label>
      <div className="manual-directions">
        <button disabled={off} onClick={() => step({ el: s.view.el + rad(3) })}>
          ↑ 升高
        </button>
        <div>
          <button
            disabled={off}
            onClick={() => step({ az: s.view.az - rad(5) })}
          >
            ← 左绕
          </button>
          <span>
            <Icon name="camera" size={20} />
          </span>
          <button
            disabled={off}
            onClick={() => step({ az: s.view.az + rad(5) })}
          >
            右绕 →
          </button>
        </div>
        <button disabled={off} onClick={() => step({ el: s.view.el - rad(3) })}>
          ↓ 降低
        </button>
      </div>
      <div className="manual-depth">
        <button
          disabled={off}
          onClick={() => step({ distance: s.view.distance - 0.05 })}
        >
          ＋ 推近
        </button>
        <button
          disabled={off}
          onClick={() => step({ distance: s.view.distance + 0.05 })}
        >
          － 拉远
        </button>
      </div>
      <div className="number-grid">
        <NumberField
          label="水平平移 cm"
          value={s.view.x * 100}
          min={-20}
          max={20}
          disabled={off}
          onChange={(v) => step({ x: v / 100 })}
        />
        <NumberField
          label="垂直平移 cm"
          value={s.view.y * 100}
          min={-12}
          max={20}
          disabled={off}
          onChange={(v) => step({ y: v / 100 })}
        />
      </div>
      <p className="panel-note">
        手推模式下，用拖动画面示意手摆。当前页面不读取手柄，也不连接电机。
      </p>
    </div>
  );
}
function AssistantPanel() {
  const messages = useDemo((s) => s.messages),
    [text, setText] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [messages]);
  const send = () => {
    if (text.trim()) {
      assistant(text.trim());
      setText("");
    }
  };
  return (
    <div className="assistant-panel">
      <div className="assistant-heading">
        <Icon name="spark" /> 镜头搭档 <span>演示助手</span>
      </div>
      <div className="chat-messages">
        {messages.map((m, i) => (
          <div key={i} className={`chat-message ${m.role}`}>
            {m.text}
          </div>
        ))}
        <div ref={end} />
      </div>
      <div className="chat-suggestions">
        {["整条放慢一点", "第 2 段改成直线", "怎么开始"].map((text) => (
          <button key={text} disabled={busy()} onClick={() => assistant(text)}>
            {text}
          </button>
        ))}
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <input
          aria-label="询问演示助手"
          placeholder="试试上面的例句…"
          value={text}
          maxLength={500}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" aria-label="发送" disabled={!text.trim()}>
          <Icon name="arrow" />
        </button>
      </form>
      <p className="panel-note">
        仅预设例句，在浏览器本地处理；不会调用模型或发送运动指令。
      </p>
    </div>
  );
}
function Timeline() {
  const s = useDemo(),
    p = project(),
    total = duration(p);
  const t = s.showPreview ? s.previewTime : s.elapsed;
  return (
    <div className="studio-timeline">
      <div className="timeline-head">
        <span>
          时间轴 <small>TIME / SEC</small>
        </span>
        <b>
          {t.toFixed(1)} <em>/ {total.toFixed(1)} s</em>
        </b>
      </div>
      <input
        aria-label="预览进度"
        type="range"
        min="0"
        max={total || 1}
        step="0.01"
        value={Math.min(t, total)}
        disabled={busy() || total === 0}
        onChange={(e) => seek(+e.target.value)}
      />
      <div className="timeline-clips">
        {p.shots.map((shot, index) => (
          <div
            key={shot.id}
            className="timeline-segment"
            style={{ flex: shot.seconds + shot.dwell }}
          >
            {shot.dwell > 0 && (
              <span className="timeline-dwell" style={{ flex: shot.dwell }}>
                停 {shot.dwell}s
              </span>
            )}
            {index < p.shots.length - 1 && (
              <button
                className={s.selected === shot.id ? "active" : ""}
                disabled={busy()}
                style={{ flex: shot.seconds }}
                onClick={() => useDemo.setState({ selected: shot.id })}
              >
                {index + 1} → {index + 2}
                <span>
                  {routeNames[shot.route]} · {shot.seconds.toFixed(1)}s
                </span>
              </button>
            )}
          </div>
        ))}
      </div>
      <p>当前为浏览器镜头示意。速度曲线使用平滑过渡，不代表真实规划器输出。</p>
    </div>
  );
}
function PresetDialog({ close }: { close: () => void }) {
  const [kind, setKind] = useState<"orbit" | "into" | "out" | "lift" | "truck">(
    "orbit",
  );
  const [amount, setAmount] = useState(20),
    [seconds, setSeconds] = useState(3);
  const options = [
    { id: "orbit", title: "环绕", glyph: "↻", sub: "围绕商品" },
    { id: "into", title: "推近", glyph: "↗", sub: "靠近细节" },
    { id: "out", title: "拉远", glyph: "↙", sub: "交代空间" },
    { id: "truck", title: "横移", glyph: "↔", sub: "横向掠过" },
    { id: "lift", title: "升高", glyph: "↑", sub: "高位俯拍" },
  ] as const;
  return (
    <div className="preset-dialog">
      <div className="eyebrow">MOTION RECIPES</div>
      <h2>让镜头，从这里继续。</h2>
      <p>从最后一个机位出发，生成一段模拟运镜。</p>
      <div className="preset-options">
        {options.map((o) => (
          <button
            className={kind === o.id ? "active" : ""}
            key={o.id}
            onClick={() => setKind(o.id)}
          >
            <strong>{o.glyph}</strong>
            <b>{o.title}</b>
            <small>{o.sub}</small>
          </button>
        ))}
      </div>
      <div className="number-grid">
        <NumberField
          label={kind === "orbit" || kind === "lift" ? "幅度 °" : "幅度 cm"}
          value={amount}
          min={1}
          max={kind === "orbit" ? 60 : 30}
          onChange={setAmount}
        />
        <NumberField
          label="移动时长 秒"
          value={seconds}
          min={0.5}
          max={30}
          step={0.5}
          onChange={setSeconds}
        />
      </div>
      <p className="panel-note">
        环绕需要锁定虚拟商品。示意相机参数会限制在演示范围内。
      </p>
      <button
        className="studio-primary full"
        disabled={kind === "orbit" && !useDemo.getState().locked}
        onClick={() => {
          preset(kind, amount, seconds);
          close();
        }}
      >
        加入镜头 <Icon name="plus" />
      </button>
    </div>
  );
}
function ProjectDrawer({ close }: { close: () => void }) {
  const s = useDemo(),
    [search, setSearch] = useState("");
  return (
    <>
      <div className="eyebrow">LOCAL LIBRARY</div>
      <h2>你的镜头方案</h2>
      <p>只保存在这个浏览器里，与真实工程库分开。</p>
      <input
        className="project-search"
        aria-label="搜索本地工程"
        placeholder="搜索镜头方案…"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <div className="project-list">
        {s.projects
          .filter((p) => p.name.includes(search))
          .map((p) => (
            <div className={p.id === s.projectId ? "current" : ""} key={p.id}>
              <button
                disabled={busy()}
                onClick={() => {
                  selectProject(p.id);
                  close();
                }}
              >
                <Icon name="folder" />
                <span>
                  <b>{p.name}</b>
                  <small>
                    {p.shots.length} 个机位 · {duration(p).toFixed(1)} 秒
                  </small>
                </span>
                {p.id === s.projectId && <Icon name="check" />}
              </button>
              <button
                aria-label={`删除工程 ${p.name}`}
                className="project-delete"
                disabled={busy() || s.projects.length === 1}
                onClick={() => {
                  if (confirm(`删除本地演示工程「${p.name}」？`))
                    deleteProject(p.id);
                }}
              >
                ×
              </button>
            </div>
          ))}
      </div>
      <div className="project-drawer-actions">
        <button
          className="studio-primary"
          disabled={busy()}
          onClick={() => {
            createProject();
            close();
          }}
        >
          <Icon name="plus" /> 新建空镜头
        </button>
        <button
          disabled={busy()}
          onClick={() => {
            createProject(true);
            close();
          }}
        >
          复制当前镜头
        </button>
        <button
          disabled={busy()}
          onClick={() => {
            resetSample();
            close();
          }}
        >
          载入示例镜头
        </button>
      </div>
      <p className="panel-note">
        刷新页面会保留工程，但模拟器恢复关闭，控制权与电机使能状态不会恢复。
      </p>
    </>
  );
}

export function Studio() {
  const s = useDemo(),
    p = project(),
    total = duration(p),
    off = busy();
  const [side, setSide] = useState<"inspect" | "manual" | "ai">("inspect");
  const [drawer, setDrawer] = useState<
    null | "projects" | "settings" | "preset"
  >(null);
  const [confirmAction, setConfirmAction] = useState<
    null | "shutdown" | "disable"
  >(null);
  const [timeline, setTimeline] = useState(false),
    [portrait, setPortrait] = useState(false);
  const [grid, setGrid] = useState(true),
    [cross, setCross] = useState(false),
    [tracking, setTracking] = useState(false);
  const [rename, setRename] = useState(false),
    [name, setName] = useState(p.name);
  const [spaceExpanded, setSpaceExpanded] = useState(false);
  useEffect(startSimulation, []);
  useKeyboard();
  useEffect(() => {
    if (!s.toast) return;
    const timer = setTimeout(() => useDemo.setState({ toast: "" }), 4500);
    return () => clearTimeout(timer);
  }, [s.toast]);
  useEffect(() => {
    setName(p.name);
    setRename(false);
  }, [p.id, p.name]);
  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setDrawer(null);
        setConfirmAction(null);
        setSpaceExpanded(false);
      }
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, []);
  useEffect(() => {
    if (!drawer && !confirmAction) return;
    const dialog = document.querySelector<HTMLElement>('[aria-modal="true"]');
    if (!dialog) return;
    const previous = document.activeElement as HTMLElement | null;
    const focusable = () =>
      Array.from(
        dialog.querySelectorAll<HTMLElement>(
          "button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled)",
        ),
      ).filter((el) => el.getClientRects().length);
    focusable()[0]?.focus();
    const trap = (event: KeyboardEvent) => {
      if (event.key !== "Tab") return;
      const elements = focusable(),
        first = elements[0],
        last = elements.at(-1);
      if (!first || !last) return;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", trap);
    return () => {
      document.removeEventListener("keydown", trap);
      if (previous?.isConnected) previous.focus();
    };
  }, [drawer, confirmAction]);
  const viewing = s.showPreview ? viewAt(p, s.previewTime) : s.view;
  let primary = "模拟下发",
    primaryIcon: IconName = "arrow",
    primaryDisabled = false,
    action = () => command("upload");
  if (s.power === "off") {
    primary = "启动模拟器";
    primaryIcon = "power";
    action = powerOn;
  } else if (s.power === "starting" || s.power === "closing") {
    primary = s.power === "starting" ? "正在启动…" : "正在关闭…";
    primaryDisabled = true;
  } else if (!s.connected) {
    primary = "重新连接模拟器";
    action = simulateDisconnect;
  } else if (!s.owner) {
    primary = "获取控制权";
    action = () => command("acquire_control");
  } else if (s.arm === "FAULT") {
    primary = "确认模拟故障";
    action = () => command("ack_fault");
  } else if (s.arm === "DISABLED") {
    primary = "使能模拟电机";
    primaryIcon = "power";
    action = () => command("enable");
  } else if (s.arm === "PAUSED") {
    primary = "继续模拟运镜";
    primaryIcon = "play";
    action = () => command("resume");
  } else if (off || s.arm === "GRAVITY_COMP") {
    primary = s.countdown !== null ? "倒数中…" : stateText[s.arm];
    primaryDisabled = true;
  } else if (p.shots.length < 2) {
    primary = "再记一个机位";
    primaryDisabled = true;
  } else if (s.uploaded === s.rev) {
    primary = s.ready ? "开始模拟运镜" : "移到起点";
    primaryIcon = s.ready ? "play" : "arrow";
    action = () => command("start");
  }
  const stoppable =
    s.arm === "RUNNING" ||
    s.arm === "MOVING_TO_START" ||
    s.arm === "MOVING_TO_POSE" ||
    s.countdown !== null;
  const shutAllowed =
    s.power === "on" && !off && ["HOLD", "DISABLED"].includes(s.arm);
  return (
    <div id="studio-root">
      <header className="studio-header">
        <a className="studio-brand" href="?demo=1" aria-label="离线拍摄台首页">
          <span className="brand-mark">
            r<span />
          </span>
          <span>
            reBot <em>cine</em>
            <small>THE SHOOTING DESK</small>
          </span>
        </a>
        <span className="header-divider" />
        <div className="project-title">
          {rename ? (
            <input
              aria-label="工程名称"
              autoFocus
              value={name}
              maxLength={90}
              onChange={(e) => setName(e.target.value)}
              onBlur={() => {
                renameProject(name);
                setRename(false);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") e.currentTarget.blur();
              }}
            />
          ) : (
            <button
              disabled={off}
              onClick={() => setRename(true)}
              title="点击重命名"
            >
              {p.name}
              <span>↗</span>
            </button>
          )}
          <small className={s.storageOK ? "" : "warning"}>
            {s.storageOK ? "已保存在本机" : "尚未保存 · 存储不可用"}
            <i />
            {s.uploaded === s.rev ? "已模拟下发" : "待模拟下发"}
          </small>
        </div>
        <div className="header-spacer" />
        <span className="offline-badge">
          <span className="studio-dot" /> 本地模拟 <span>OFFLINE</span>
        </span>
        <button
          className="header-library"
          onClick={() => setDrawer("projects")}
        >
          <Icon name="folder" /> 工程库
        </button>
        <button
          className="icon-button"
          aria-label="打开设置"
          onClick={() => setDrawer("settings")}
        >
          <Icon name="settings" />
        </button>
        <button
          className={`header-power ${s.power === "on" ? "on" : ""}`}
          aria-label={s.power === "off" ? "启动模拟器" : "关闭模拟器"}
          disabled={s.power === "starting" || s.power === "closing"}
          onClick={() =>
            s.power === "off" ? powerOn() : setConfirmAction("shutdown")
          }
        >
          <Icon name="power" />
          <span>
            {s.power === "off"
              ? "启动"
              : s.power === "closing"
                ? "关闭中"
                : "关机"}
          </span>
        </button>
      </header>
      <div className="studio-mode-line">
        <span>
          <span className="studio-dot" /> 未连接真机 ·
          所有运动和数据仅在浏览器内模拟
        </span>
        <a href="/">
          原控制台 <Icon name="arrow" size={12} />
        </a>
      </div>
      <div className="studio-workspace">
        <main className="studio-main">
          <div className="workspace-heading">
            <div>
              <span className="eyebrow">SHOOT / COMPOSE / REPEAT</span>
              <h1>把想法，拍成一条镜头。</h1>
            </div>
            <div className="view-options">
              <button
                className={!portrait ? "active" : ""}
                onClick={() => setPortrait(false)}
              >
                横拍
              </button>
              <button
                className={portrait ? "active" : ""}
                onClick={() => setPortrait(true)}
              >
                竖拍
              </button>
              <span />
              <button
                className={cross ? "active" : ""}
                onClick={() => setCross(!cross)}
                title="中心十字"
              >
                ＋
              </button>
            </div>
          </div>
          {s.fault && (
            <div className="studio-fault" role="alert">
              <b>模拟故障</b>
              <span>{s.fault}</span>
              <button disabled={!s.owner} onClick={() => command("ack_fault")}>
                确认故障
              </button>
            </div>
          )}
          <Monitor
            portrait={portrait}
            grid={grid}
            cross={cross}
            tracking={tracking}
            onTrack={() => setTracking(!tracking)}
            onGrid={() => setGrid(!grid)}
          />
          <div className="studio-telemetry">
            <span className="telemetry-lens">
              <Icon name="camera" /> 虚拟相机 <b>50mm</b>
            </span>
            <span>
              <small>距商品中心</small>
              <b>
                {(viewing.distance * 100).toFixed(0)}
                <em>cm</em>
              </b>
            </span>
            <span>
              <small>方位角</small>
              <b>
                {deg(viewing.az).toFixed(0)}
                <em>°</em>
              </b>
            </span>
            <span>
              <small>俯角</small>
              <b>
                {deg(viewing.el).toFixed(0)}
                <em>°</em>
              </b>
            </span>
            <span>
              <small>滚转</small>
              <b>
                {deg(viewing.roll).toFixed(0)}
                <em>°</em>
              </b>
            </span>
            <span className="telemetry-help">
              {s.showPreview ? "预览参数" : "当前模拟机位"}
            </span>
          </div>
          <section className="shot-section" aria-label="镜头条">
            <div className="shot-heading">
              <span>
                镜头条{" "}
                <small>{String(p.shots.length).padStart(2, "0")} 个机位</small>
              </span>
              <div>
                <button
                  className="icon-button"
                  aria-label="撤销"
                  disabled={off || !s.past.length}
                  onClick={() => undo()}
                >
                  <Icon name="undo" size={14} />
                </button>
                <button
                  className="icon-button"
                  aria-label="重做"
                  disabled={off || !s.future.length}
                  onClick={() => undo(true)}
                >
                  <Icon name="redo" size={14} />
                </button>
                <span />
                <button
                  className={timeline ? "active" : ""}
                  onClick={() => setTimeline(!timeline)}
                >
                  细调时间轴
                </button>
                <button disabled={off} onClick={() => setDrawer("preset")}>
                  <Icon name="spark" size={13} /> 运镜预设
                </button>
              </div>
            </div>
            <div className="shot-strip">
              {p.shots.map((shot, index) => (
                <div className="shot-and-route" key={shot.id}>
                  <button
                    className={`shot-card ${s.selected === shot.id ? "selected" : ""}`}
                    onClick={() => {
                      useDemo.setState({ selected: shot.id });
                      setSide("inspect");
                    }}
                    aria-label={`选择机位 ${index + 1} ${shot.name}`}
                  >
                    <div className="shot-image">
                      <Thumbnail shot={shot} index={index} />
                      <span className="shot-index">
                        {String(index + 1).padStart(2, "0")}
                      </span>
                      {shot.dwell > 0 && (
                        <span className="shot-hold">停 {shot.dwell}s</span>
                      )}
                    </div>
                    <div className="shot-caption">
                      <b>{shot.name}</b>
                      <small>
                        {deg(shot.view.az).toFixed(0)}° /{" "}
                        {(shot.view.distance * 100).toFixed(0)}cm
                      </small>
                    </div>
                  </button>
                  {index < p.shots.length - 1 && (
                    <button
                      className="shot-route"
                      disabled={off}
                      onClick={() => {
                        useDemo.setState({ selected: shot.id });
                        setSide("inspect");
                      }}
                    >
                      <small>{routeNames[shot.route]}</small>
                      <span>⟶</span>
                      <b>{shot.seconds.toFixed(1)}s</b>
                    </button>
                  )}
                </div>
              ))}
              <button
                className="add-shot"
                disabled={!canMove() || p.shots.length >= 12}
                onClick={() => addShot(snapshot())}
              >
                <Icon name="plus" size={24} />
                <span>记下当前机位</span>
                <small>
                  {p.shots.length ? "让镜头继续" : "从第一个画面开始"}
                </small>
              </button>
              {!p.shots.length && (
                <div className="empty-shots">
                  <b>从一个好画面开始。</b>
                  <span>启动、使能后拖动画面，再记下第一个机位。</span>
                </div>
              )}
            </div>
          </section>
          {timeline && <Timeline />}
          <footer className="studio-transport">
            <div className="preview-controls">
              <button
                className={`preview-button ${s.previewing ? "active" : ""}`}
                disabled={off || p.shots.length < 2}
                onClick={preview}
              >
                <Icon name={s.previewing ? "pause" : "play"} size={15} />
                {s.previewing ? "暂停预览" : "先看一遍"}
              </button>
              <span>只看画面，模拟机械臂不动</span>
            </div>
            <div className="transport-time">
              <b>{s.elapsed.toFixed(1)}</b>
              <span> / {total.toFixed(1)} s</span>
            </div>
            <div className="run-controls">
              {s.arm === "PAUSED" && (
                <button className="end-run" onClick={() => command("abort")}>
                  结束这次
                </button>
              )}
              <button
                className="studio-primary"
                disabled={primaryDisabled}
                onClick={action}
              >
                {primary}
                <Icon name={primaryIcon} />
              </button>
              <button
                className="studio-stop"
                disabled={!stoppable}
                onClick={() => command("pause")}
              >
                <Icon name="stop" size={15} /> 停
              </button>
            </div>
          </footer>
          <div className="workflow-line">
            {["修改镜头", "模拟下发", "移到起点", "开始运镜"].map(
              (label, index) => (
                <span
                  key={label}
                  className={
                    index === 0 ||
                    (index === 1 && s.uploaded === s.rev) ||
                    (index === 2 && s.ready) ||
                    (index === 3 && s.arm === "RUNNING")
                      ? "done"
                      : ""
                  }
                >
                  <i>{index + 1}</i>
                  {label}
                  {index < 3 && <b>—</b>}
                </span>
              ),
            )}
            <small>示意路径 · 不作真机执行依据</small>
          </div>
        </main>
        <aside className="studio-sidebar">
          <section className="machine-panel">
            <div className="section-caption">
              模拟设备
              <span className={s.connected ? "connected" : ""}>
                <i />
                {s.power === "starting"
                  ? "启动中"
                  : s.power === "closing"
                    ? "关闭中"
                    : s.connected
                      ? "本地运行"
                      : "未启动 / 未连接"}
              </span>
            </div>
            <div className="machine-status">
              <span
                className={`machine-symbol ${s.power === "on" ? "on" : ""}`}
              >
                <Icon name="power" size={23} />
              </span>
              <div>
                <b>
                  {s.power === "off"
                    ? "准备好，开始拍摄。"
                    : s.power === "starting"
                      ? "模拟器正在启动…"
                      : s.power === "closing"
                        ? "安全关闭模拟器…"
                        : stateText[s.arm]}
                </b>
                <small>
                  {s.owner ? "本页持有模拟控制权" : "本页尚未取得控制权"}
                </small>
              </div>
            </div>
            <div className="machine-steps">
              <span className={s.power === "on" ? "complete" : ""}>
                01 上电
              </span>
              <i />
              <span className={s.owner ? "complete" : ""}>02 控制权</span>
              <i />
              <span
                className={
                  s.connected &&
                  !["DISABLED", "DISCONNECTED", "FAULT"].includes(s.arm)
                    ? "complete"
                    : ""
                }
              >
                03 使能
              </span>
            </div>
            <div className="machine-actions">
              <button
                disabled={
                  !s.connected || off || !["DISABLED", "HOLD"].includes(s.arm)
                }
                onClick={() =>
                  command(s.owner ? "release_control" : "acquire_control")
                }
              >
                {s.owner ? "释放控制权" : "获取控制权"}
              </button>
              <button
                disabled={!s.owner || s.arm !== "DISABLED"}
                onClick={() => command("enable")}
              >
                使能
              </button>
              <button
                disabled={!canMove()}
                onClick={() => setConfirmAction("disable")}
              >
                失能
              </button>
            </div>
            <button
              className={`hand-toggle ${s.arm === "GRAVITY_COMP" ? "on" : ""}`}
              disabled={
                !(
                  canMove() ||
                  (s.arm === "GRAVITY_COMP" && s.owner && s.connected)
                )
              }
              onClick={() =>
                command(
                  s.arm === "GRAVITY_COMP"
                    ? "gravity_comp_off"
                    : "gravity_comp_on",
                )
              }
            >
              <span>
                用手直接摆 <small>拖动画面模拟</small>
              </span>
              <i />
            </button>
          </section>
          <section className={`space-panel ${spaceExpanded ? "expanded" : ""}`}>
            <div className="section-caption">
              空间预览{" "}
              <button
                onClick={() => setSpaceExpanded(!spaceExpanded)}
                aria-label={spaceExpanded ? "缩小空间预览" : "放大空间预览"}
              >
                {spaceExpanded ? "收起 ↙" : "放大 ↗"}
              </button>
            </div>
            <div className="space-canvas">
              <SceneBoundary>
                <SpaceView />
              </SceneBoundary>
            </div>
            <div className="space-legend">
              <span>
                <i />
                镜头路径
              </span>
              <small>机械臂示意 · 非运动学仿真</small>
            </div>
          </section>
          <section className="side-editor">
            <div className="side-tabs">
              <button
                className={side === "inspect" ? "active" : ""}
                onClick={() => setSide("inspect")}
              >
                机位参数
              </button>
              <button
                className={side === "manual" ? "active" : ""}
                onClick={() => setSide("manual")}
              >
                手动操作
              </button>
              <button
                className={side === "ai" ? "active" : ""}
                onClick={() => setSide("ai")}
              >
                <Icon name="spark" size={13} /> AI 搭档
              </button>
            </div>
            <div className="side-content">
              {side === "inspect" ? (
                <Inspector />
              ) : side === "manual" ? (
                <Manual />
              ) : (
                <AssistantPanel />
              )}
            </div>
          </section>
        </aside>
      </div>
      {s.toast && (
        <div className="studio-toast" role="status">
          <span className="studio-dot" />
          {s.toast}
          <button
            aria-label="关闭提示"
            onClick={() => useDemo.setState({ toast: "" })}
          >
            <Icon name="close" size={13} />
          </button>
        </div>
      )}
      {drawer && (
        <div
          className="studio-backdrop"
          onPointerDown={(e) => {
            if (e.target === e.currentTarget) setDrawer(null);
          }}
        >
          <section
            className={`studio-drawer ${drawer === "preset" ? "preset" : ""}`}
            role="dialog"
            aria-modal="true"
            aria-label={
              drawer === "projects"
                ? "本地工程库"
                : drawer === "preset"
                  ? "运镜预设"
                  : "模拟器设置"
            }
          >
            <button
              className="drawer-close icon-button"
              aria-label="关闭面板"
              autoFocus
              onClick={() => setDrawer(null)}
            >
              <Icon name="close" />
            </button>
            {drawer === "projects" ? (
              <ProjectDrawer close={() => setDrawer(null)} />
            ) : drawer === "preset" ? (
              <PresetDialog close={() => setDrawer(null)} />
            ) : (
              <>
                <div className="eyebrow">DESK SETTINGS</div>
                <h2>模拟器与设置</h2>
                <p>
                  这个入口只运行浏览器演示，不会发现、连接或控制局域网设备。
                </p>
                <div className="settings-group">
                  <h3>播放与显示</h3>
                  <label className="setting-row">
                    开拍前倒数 3 秒
                    <input
                      type="checkbox"
                      checked={s.countOn}
                      disabled={off}
                      onChange={(e) =>
                        useDemo.setState({ countOn: e.target.checked })
                      }
                    />
                  </label>
                  <label className="setting-row">
                    构图九宫格
                    <input
                      type="checkbox"
                      checked={grid}
                      onChange={(e) => setGrid(e.target.checked)}
                    />
                  </label>
                  <label className="setting-row">
                    中心十字
                    <input
                      type="checkbox"
                      checked={cross}
                      onChange={(e) => setCross(e.target.checked)}
                    />
                  </label>
                </div>
                <div className="settings-group">
                  <h3>体验异常流程</h3>
                  <div className="setting-row">
                    <span>
                      模拟连接中断<small>停止本地运动，清除控制权</small>
                    </span>
                    <button
                      disabled={
                        s.power !== "on" ||
                        (s.power === "on" && s.arm === "PARKING")
                      }
                      onClick={simulateDisconnect}
                    >
                      {s.connected ? "模拟断线" : "重新连接"}
                    </button>
                  </div>
                  <div className="setting-row">
                    <span>
                      注入模拟故障<small>停止运动，确认后重新使能</small>
                    </span>
                    <button
                      disabled={
                        !s.connected || s.power !== "on" || s.arm === "PARKING"
                      }
                      onClick={simulateFault}
                    >
                      模拟故障
                    </button>
                  </div>
                </div>
                <div className="settings-group">
                  <h3>最近操作</h3>
                  <ol className="activity-list">
                    {s.log.map((line, i) => (
                      <li key={`${i}-${line}`}>{line}</li>
                    ))}
                  </ol>
                </div>
                <p className="panel-note">
                  真实控制台仍在原入口。这个演示没有真实轨迹规划、物理动力学、负载标定或硬件急停功能。所有“下发”“连接”和“电机”状态均为本地模拟。
                </p>
                <a className="legacy-link" href="/">
                  打开原控制台（需要本地服务） <Icon name="arrow" size={15} />
                </a>
              </>
            )}
          </section>
        </div>
      )}
      {confirmAction && (
        <div className="studio-backdrop">
          <section
            className="studio-confirm"
            role="dialog"
            aria-modal="true"
            aria-label={
              confirmAction === "shutdown" ? "确认关闭模拟器" : "确认模拟失能"
            }
          >
            <span className="confirm-icon">
              <Icon name="power" size={25} />
            </span>
            <h2>
              {confirmAction === "shutdown"
                ? "结束这次拍摄？"
                : "回停放位并失能？"}
            </h2>
            <p>
              {confirmAction === "shutdown"
                ? "模拟机械臂会先回停放位、失能并释放控制权，然后关闭模拟器。镜头方案保存在本机。"
                : "将模拟回到停放姿态并关闭电机使能。再次摆机位前，需要重新使能。"}
            </p>
            {!shutAllowed && (
              <p className="warning">
                请先停止并结束运镜、退出手推；断线时先重新连接。
              </p>
            )}
            <div className="confirm-actions">
              <button autoFocus onClick={() => setConfirmAction(null)}>
                继续使用
              </button>
              <button
                className="studio-primary"
                disabled={
                  !shutAllowed || (confirmAction === "disable" && !canMove())
                }
                onClick={() => {
                  if (confirmAction === "shutdown") shutdown();
                  else command("disable");
                  setConfirmAction(null);
                }}
              >
                {confirmAction === "shutdown" ? "确认模拟关机" : "确认模拟失能"}
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
