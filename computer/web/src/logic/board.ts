// Name of the main controller board of the arm shown, in the page text (board in data/computer/arms.json). Latin names carry spaces so they sit well in Chinese text.

let name = "主控板";

export function setBoard(board: string | undefined): void {
  name = board === "pi" ? "树莓派" : board === "rdk" ? " RDK " : board === "p7" ? " P7 " : "主控板";
}

export const boardName = (): string => name;
