import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Layout } from "./Layout";
import { restoreEditTracks } from "./logic/compose";
import { startLink } from "./logic/link";
import { getScene, getSettings, loadArmConfig, loadCache } from "./logic/local";
import { useStore } from "./logic/store";
import { startTeleopLoop } from "./logic/teleop";
import "./theme/tokens.css";
import "./theme/base.css";
import { boardName, setBoard } from "./logic/board";

async function boot() {
  const s = await getSettings();
  setBoard(s.board); // before the first render: the page text names the board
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
  if (s.pi_host === "127.0.0.1" && s.sim_secondary_port && s.sim_secondary_port !== s.pi_port) {
    try {
      useStore.getState().set({ tableScene: await getScene() });
    } catch {
      useStore.getState().showToast("无法读取共用底座场景");
    }
    void loadArmConfig(2).catch(() => {});
  }
  startLink(s.pi_host, s.pi_port, s.sim_secondary_port);
  void restoreEditTracks();
  startTeleopLoop();
}

void boot();
