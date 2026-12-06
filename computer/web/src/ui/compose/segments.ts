// One colour per motion segment, shared by the canvas (the line, and the bar on top of the node it
// leaves from), the timeline block and the speed curve (user doc, 编排页), so a block on the
// timeline is easy to find on the canvas. Muted, low-saturation tones: the content is the shot,
// not the interface. Red, amber and cyan already mean problem, attention and selected/live.

import type { Track } from "../../contracts";
import { chainOrder } from "../../logic/compose";

/** line: canvas line, node bar, speed curve. fill and edge: the timeline block and its border. */
export interface Tone { line: string; fill: string; edge: string }

export const SEG_TONES: Tone[] = [
  { line: "#7d879c", fill: "#3d4453", edge: "#576072" }, // blue grey
  { line: "#958aa0", fill: "#4a4350", edge: "#6b6177" }, // grey violet
  { line: "#988d6c", fill: "#474437", edge: "#66604a" }, // khaki
  { line: "#80937d", fill: "#3d473c", edge: "#5a6857" }, // grey green
  { line: "#a3826b", fill: "#4b3e35", edge: "#6e5a4c" }, // copper brown
  { line: "#9c7b89", fill: "#493b42", edge: "#6e5862" }, // dusty rose
];

/** A node with no segment leaving it (the last one, or a loose one). */
export const NO_TONE = "#4a525b";

/** Tone of each edge: in chain order when the canvas is one chain, otherwise in list order. */
export function segTones(p: Track): Map<string, Tone> {
  const edges = p.edges ?? [];
  const order = chainOrder(p);
  const after = new Map(edges.map((e) => [e.from, e.id]));
  const ids = order ? order.slice(0, -1).map((n) => after.get(n.id)!) : edges.map((e) => e.id);
  return new Map(ids.map((id, i) => [id, SEG_TONES[i % SEG_TONES.length]]));
}
