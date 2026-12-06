import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Layout } from "./Layout";
import { startLinks } from "./logic/link";
import { firstArm } from "./logic/arms";
import { getSettings, loadCache } from "./logic/local";
import { useStore } from "./logic/store";
import { startTeleopLoop } from "./logic/teleop";
import "./theme/tokens.css";
import "./theme/base.css";
import { boardName, setBoard } from "./logic/board";

async function boot() {
  const { arms } = await getSettings();
  const first = firstArm(arms);
  useStore.getState().set({ arms, arm: first.id });
  setBoard(first.board); // before the first render: the page text names the board
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <Layout />
    </StrictMode>,
  );
  try {
    await loadCache();
  } catch {
    useStore.getState().showToast(`读不到本地缓存，连上${boardName()}后会自动同步`);
  }
  startLinks(arms);
  startTeleopLoop();
}

void boot();
