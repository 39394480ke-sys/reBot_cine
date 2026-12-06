// Name of the main controller board in the page text, from data/computer/settings.json
// (picked with scripts/use_board.sh). Latin names carry spaces so they sit well in Chinese text.

let name = "主控板";

export function setBoard(board: string | undefined): void {
  name = board === "pi" ? "树莓派" : board === "rdk" ? " RDK " : board === "p7" ? " P7 " : board === "turn" ? "转盘" : "主控板";
}

export const boardName = (): string => name;
