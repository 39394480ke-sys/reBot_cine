// Manual recording of a Mac camera: the Mac local service runs ffmpeg (/api/record).
// The page only asks to start or stop and shows the state; polling notices a recording that
// ended by itself, or one started from another page.

import { useEffect, useState } from "react";
import type { RecordStart, RecordStatus } from "../contracts";
import { useStore } from "./store";

const idle: RecordStatus = { recording: false };

async function call(path: string, body?: RecordStart): Promise<RecordStatus> {
  const r = await fetch(path, body
    ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : { method: path.endsWith("stop") ? "POST" : "GET" });
  if (!r.ok) {
    const detail = await r.json().then((j) => j.detail, () => "");
    throw new Error(typeof detail === "string" && detail ? detail : `录制接口出错（${r.status}）`);
  }
  return r.json();
}

export function useRecorder() {
  const [status, setStatus] = useState<RecordStatus>(idle);
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    let alive = true, wasRecording = false;
    const poll = async () => {
      try {
        const s = await call("/api/record");
        if (!alive) return;
        if (wasRecording && !s.recording && s.error) useStore.getState().showToast(s.error);
        wasRecording = s.recording;
        setStatus(s);
      } catch { /* service restarting: keep the last state */ }
      setNow(Date.now());
    };
    void poll();
    const timer = setInterval(poll, 1000);
    return () => { alive = false; clearInterval(timer); };
  }, []);

  const start = async (camera: string) => {
    setBusy(true);
    try { setStatus(await call("/api/record/start", { camera })); }
    catch (e) { useStore.getState().showToast(String((e as Error).message)); }
    finally { setBusy(false); }
  };
  const stop = async () => {
    setBusy(true);
    try {
      const s = await call("/api/record/stop");
      setStatus(s);
      if (s.error) useStore.getState().showToast(s.error);
      else if (s.file) useStore.getState().showToast(`已保存 data/computer/recordings/${s.file}`, false);
    } catch (e) { useStore.getState().showToast(String((e as Error).message)); }
    finally { setBusy(false); }
  };

  const seconds = status.recording && status.started_at
    ? Math.max(0, Math.floor((now - Date.parse(status.started_at)) / 1000)) : 0;
  const elapsed = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  return { status, busy, elapsed, start, stop };
}
