// Where each panel sits. Panels are self-contained; move them here to change the layout.

import { AIChat } from "./ui/AIChat";
import { Lower } from "./ui/Lower";
import { Monitor } from "./ui/Monitor";
import { Overlays } from "./ui/Overlays";
import { Splitter, useUpperHeight } from "./ui/Splitter";
import { FaultBanner, StatusBar } from "./ui/StatusBar";
import { View3D } from "./ui/View3D";

export function Layout({ piHost }: { piHost: string }) {
  const [upper, setUpper] = useUpperHeight();
  return (
    <div style={{ position: "relative", height: "100vh", minHeight: 660, display: "flex", flexDirection: "column", userSelect: "none" }}>
      <StatusBar />
      <FaultBanner />
      <div style={{ flex: "none", height: upper + 12, display: "flex", gap: "var(--gap)", padding: "12px 12px 0" }}>
        <Monitor piHost={piHost} />
        <View3D />
      </div>
      <Splitter height={upper} onChange={setUpper} />
      <Lower />
      <Overlays />
      <AIChat />
    </div>
  );
}
