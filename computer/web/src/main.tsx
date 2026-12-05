// Choose the offline entry before importing any hardware-facing console modules.
const offline = new URLSearchParams(window.location.search).get("demo") === "1";
void (offline ? import("./demo/entry") : import("./boot"));
