// The monitor owns the selected source. Read pixels only when the chat submits a message.
let reader: (() => string | null) | null = null;
const MAX_SIDE = 768;
const MAX_LENGTH = 360_000; // ChatRequest limit, including the data URL prefix.

export function registerPreviewReader(next: () => string | null): () => void {
  reader = next;
  return () => { if (reader === next) reader = null; };
}

export function readPreviewFrame(): string | null {
  return reader?.() ?? null;
}

export function encodePreviewFrame(source: CanvasImageSource, width: number, height: number): string | null {
  if (width < 1 || height < 1) return null;
  const scale = Math.min(1, MAX_SIDE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  try {
    ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
    for (const quality of [0.78, 0.55]) {
      const frame = canvas.toDataURL("image/jpeg", quality);
      if (frame.startsWith("data:image/jpeg;base64,") && frame.length <= MAX_LENGTH) return frame;
    }
  } catch {
    // A device can disappear between checking that it is ready and reading its pixels.
  }
  return null;
}
