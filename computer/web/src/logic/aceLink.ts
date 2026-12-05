import { useEffect, useRef, useState, type RefObject } from "react";
import { cameraLinkWire, type CameraFovReply, type CameraFovRequest, type CameraFrameAck,
  type CameraFrameHeader, type CameraLinkStatus, type CameraStreamConfig } from "../contracts";
import { clearTrackPicture, useTrack } from "./track";

const MAX_DECODE_QUEUE = 6;
const FIRST_FRAME_MS = 8000;
const STALLED_MS = 2500;
const RETRY_MS = 700;
const browserHint = "这个浏览器解不了这路画面，请用支持该编码的 Chrome";

interface AceView {
  phase: "reconnecting" | "playing" | "unsupported" | "replaced";
  status: CameraLinkStatus | null;
  switching: boolean;
  playbackError: string;
  fovError: string;
}
const initial: AceView = { phase: "reconnecting", status: null, switching: false, playbackError: "", fovError: "" };

function frameHeader(data: ArrayBuffer): CameraFrameHeader {
  const v = new DataView(data);
  const { offset } = cameraLinkWire;
  const cameraTime = v.getFloat64(offset.camera_s);
  return {
    seq: v.getUint32(offset.seq), camera_s: Number.isNaN(cameraTime) ? null : cameraTime,
    received_s: v.getFloat64(offset.received_s), key: v.getUint8(offset.key) === 1,
  };
}

function connectAce(host: string, video: HTMLVideoElement, show: (view: AceView) => void) {
  const address = host.includes(":") && !host.startsWith("[") ? `[${host}]` : host;
  const http = `http://${address}:${cameraLinkWire.port}`;
  const wsUrl = `ws://${address}:${cameraLinkWire.port}/ws/video`;
  const requests = new AbortController();
  let view = initial;
  let socket: WebSocket | null = null;
  let decoder: VideoDecoder | null = null;
  let stream: MediaStream | null = null;
  let presentation = 0;
  let retry: ReturnType<typeof setTimeout> | undefined;
  let statusTimer: ReturnType<typeof setTimeout> | undefined;
  let generation = 0, statusRevision = 0, clientResyncs = 0;
  let started = 0, lastShown = 0;

  function update(patch: Partial<AceView>) {
    view = { ...view, ...patch };
    show(view);
  }

  function clearPicture() {
    generation++;
    clearTimeout(retry);
    clearTrackPicture();
    if (presentation) video.cancelVideoFrameCallback(presentation);
    presentation = 0;
    if (decoder && decoder.state !== "closed") decoder.close();
    decoder = null;
    stream?.getTracks().forEach((track) => track.stop());
    if (video.srcObject === stream) video.srcObject = null;
    stream = null;
    lastShown = 0;
  }

  function reconnect(reason: string, delay = RETRY_MS) {
    clientResyncs++;
    console.info("[Ace] resync", { reason, count: clientResyncs });
    clearPicture();
    update({ phase: "reconnecting" });
    if (socket) socket.close();
    else if (!view.switching && !requests.signal.aborted) retry = setTimeout(open, delay);
  }

  function unsupported(codec?: string) {
    clearPicture();
    socket?.close();
    update({ phase: "unsupported", playbackError: codec ? `${browserHint}（${codec}）` : browserHint });
  }

  function open() {
    if (requests.signal.aborted || socket || view.switching || view.phase === "replaced") return;
    if (typeof VideoDecoder === "undefined" || typeof video.requestVideoFrameCallback !== "function" ||
        typeof HTMLCanvasElement.prototype.captureStream !== "function") {
      unsupported();
      return;
    }
    const token = ++generation;
    started = performance.now();
    const ws = socket = new WebSocket(wsUrl);
    ws.binaryType = "arraybuffer";
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d")!;
    let config: Promise<boolean> | undefined;
    let keySeen = false;
    let firstDecoded = true;

    function presented() {
      if (token !== generation) return;
      lastShown = performance.now();
      if (view.phase !== "playing") {
        useTrack.setState({ ready: true });
        update({ phase: "playing" });
      }
      presentation = video.requestVideoFrameCallback(presented);
    }

    async function configure(text: string) {
      const msg: CameraStreamConfig = JSON.parse(text);
      const settings: VideoDecoderConfig = { codec: msg.codec, optimizeForLatency: true };
      let supported: VideoDecoderSupport;
      try { supported = await VideoDecoder.isConfigSupported(settings); }
      catch {
        if (token === generation) unsupported(msg.codec);
        return false;
      }
      if (token !== generation) return false;
      if (!supported.supported) { unsupported(msg.codec); return false; }
      decoder = new VideoDecoder({
        output(frame) {
          try {
            if (token !== generation) return;
            const { displayWidth: w, displayHeight: h } = frame;
            if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
            ctx.drawImage(frame, 0, 0, w, h);
            if (!stream) {
              stream = canvas.captureStream(0);
              video.srcObject = stream;
              presentation = video.requestVideoFrameCallback(presented);
            }
            (stream.getVideoTracks()[0] as CanvasCaptureMediaStreamTrack).requestFrame();
            if (firstDecoded) {
              firstDecoded = false;
              console.info("[Ace] first decoded frame", {
                stream: msg.stream_id, seq: frame.timestamp, codec: msg.codec, resyncs: clientResyncs,
              });
            }
          } finally { frame.close(); }
        },
        error(error) {
          if (token !== generation) return;
          if (error.name === "NotSupportedError") unsupported(msg.codec);
          else reconnect(error.message);
        },
      });
      decoder.configure(settings);
      return true;
    }

    ws.onmessage = async ({ data }) => {
      if (token !== generation) return;
      try {
        if (typeof data === "string") {
          if (config) { reconnect("unexpected video configuration"); return; }
          config = configure(data);
          await config;
          return;
        }
        if (!config || !(data instanceof ArrayBuffer) || data.byteLength <= cameraLinkWire.headerBytes) {
          reconnect("invalid video frame");
          return;
        }
        if (!await config || token !== generation || !decoder) return;
        const header = frameHeader(data);
        if (!keySeen && !header.key) { reconnect("missing first key frame"); return; }
        if (decoder.decodeQueueSize >= MAX_DECODE_QUEUE) { reconnect("decoder backlog"); return; }
        keySeen = true;
        decoder.decode(new EncodedVideoChunk({
          type: header.key ? "key" : "delta", timestamp: header.seq,
          data: new Uint8Array(data, cameraLinkWire.headerBytes),
        }));
        const ack: CameraFrameAck = { seq: header.seq };
        ws.send(JSON.stringify(ack));
      } catch (error) {
        if (token === generation) reconnect(String(error));
      }
    };
    ws.onclose = (event) => {
      // Closing locally invalidates decoder callbacks. The socket still owns
      // its close event, which can report that another page took over.
      if (socket !== ws || requests.signal.aborted) return;
      socket = null;
      if (event.code === cameraLinkWire.closeReplaced) {
        clearPicture();
        update({ phase: "replaced", playbackError: "另一个页面正在观看 Ace Pro 2" });
        return;
      }
      if (view.phase === "unsupported" || view.switching) return;

      const reason = event.code === cameraLinkWire.closeResync ? event.reason : "camera service offline";
      if (token !== generation) {
        retry = setTimeout(open, RETRY_MS);
      } else if (reason === "source ended" && decoder) {
        // A short replay can end with the only picture still queued for output.
        void decoder.flush().catch(() => {});
        retry = setTimeout(() => reconnect(reason, 0), RETRY_MS);
      } else {
        reconnect(reason);
      }
    };
  }

  function timeoutSignal(ms: number) {
    return AbortSignal.any([requests.signal, AbortSignal.timeout(ms)]);
  }

  async function poll() {
    const revision = statusRevision;
    try {
      const response = await fetch(http + "/api/status", { cache: "no-store", signal: timeoutSignal(2000) });
      if (!response.ok) throw new Error(String(response.status));
      const status: CameraLinkStatus = await response.json();
      if (revision === statusRevision && !requests.signal.aborted) update({ status });
    } catch {
      if (revision === statusRevision && !requests.signal.aborted) update({ status: null });
    } finally {
      if (!requests.signal.aborted) statusTimer = setTimeout(poll, 750);
    }
  }

  const watchdog = setInterval(() => {
    if (!socket || socket.readyState >= WebSocket.CLOSING) return;
    const now = performance.now();
    if (lastShown ? now - lastShown > STALLED_MS : now - started > FIRST_FRAME_MS) {
      reconnect(lastShown ? "picture stalled" : "first frame timeout");
    }
  }, 250);
  void poll();
  open();

  return {
    async switchFov(fov: string) {
      if (view.switching || view.phase === "replaced" || view.status?.state !== "streaming") return;
      statusRevision++;
      clearPicture();
      socket?.close();
      update({ switching: true, phase: "reconnecting", playbackError: "", fovError: "" });
      try {
        const body: CameraFovRequest = { fov };
        const response = await fetch(http + "/api/fov", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
          signal: timeoutSignal(25000),
        });
        if (!response.ok) throw new Error(String(response.status));
        const reply: CameraFovReply = await response.json();
        if (requests.signal.aborted) return;
        console.info("[Ace] FOV readback", reply);
        statusRevision++;
        update({
          status: view.status && { ...view.status, fov: reply.fov },
          fovError: reply.ok ? "" : reply.error ?? "切换视角失败",
        });
      } catch {
        if (!requests.signal.aborted) update({ fovError: "没收到切换应答，当前档以状态为准" });
      } finally {
        if (!requests.signal.aborted) { update({ switching: false }); open(); }
      }
    },
    retry() {
      if (view.phase !== "replaced" && view.phase !== "unsupported") return;
      update({ phase: "reconnecting", playbackError: "" });
      open();
    },
    stop() {
      requests.abort();
      clearTimeout(statusTimer);
      clearInterval(watchdog);
      socket?.close();
      socket = null;
      clearPicture();
    },
  };
}

export function useAceLink(host: string, video: RefObject<HTMLVideoElement | null>) {
  const [view, setView] = useState(initial);
  const link = useRef<ReturnType<typeof connectAce> | null>(null);
  useEffect(() => () => { link.current?.stop(); link.current = null; }, []);
  return {
    view,
    start() {
      setView(initial);
      if (video.current) link.current = connectAce(host, video.current, setView);
    },
    stop() {
      if (link.current) link.current.stop();
      else clearTrackPicture();
      link.current = null;
    },
    switchFov: (fov: string) => link.current?.switchFov(fov),
    retry: () => link.current?.retry(),
  };
}
