import type { Connection } from "../hooks/useCameraStream";
import type { CameraStatus } from "../types";

const STATE_LABEL: Record<string, string> = {
  streaming: "Streaming",
  connecting: "Connecting to camera",
  waiting_for_device: "Waiting for camera",
  error: "Camera error",
  stopped: "Stopped",
};

export function StatusBar({ connection, status, clientFps }: {
  connection: Connection;
  status: CameraStatus | null;
  clientFps: number;
}) {
  const state = connection !== "open" ? "backend" : status?.state ?? "connecting";
  const tone =
    state === "streaming" ? "ok" : state === "error" || state === "backend" ? "bad" : "warn";

  return (
    <div className="status-bar">
      <div className="status-main">
        <span className={`dot ${tone}`} />
        <strong>
          {connection !== "open" ? "Backend unreachable — reconnecting" : STATE_LABEL[state] ?? state}
        </strong>
        {status?.device && connection === "open" && (
          <span className="muted">
            {status.camera_name} · {status.device.name} · {status.device.serial_number}
          </span>
        )}
      </div>
      <div className="status-metrics mono">
        <span>camera {status?.fps.toFixed(1) ?? "–"} fps</span>
        <span>display {clientFps.toFixed(1)} fps</span>
        <span>{status?.frames_captured ?? 0} frames</span>
      </div>
      {connection === "open" && status?.error && <div className="status-error">{status.error}</div>}
    </div>
  );
}
