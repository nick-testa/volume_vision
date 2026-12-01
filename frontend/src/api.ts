import type {
  AppConfig, BowlShape, Calibration, DepthReading, DetectResult, DeviceInfo, DisplayConfig, Measurement, PanRect, Profiles,
  RimCircle, Roi, VolumeSettings, DepthQuality } from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ? JSON.stringify(body.detail) : `${res.status} ${res.statusText}`);
  }
  return res.json();
}

export const api = {
  getConfig: () => request<AppConfig>("/api/config"),
  putConfig: (config: AppConfig) =>
    request<AppConfig>("/api/config", { method: "PUT", body: JSON.stringify(config) }),
  getDevices: () => request<DeviceInfo[]>("/api/camera/devices"),
  getProfiles: () => request<Profiles>("/api/camera/profiles"),
  putActiveCamera: (name: string) =>
    request<{ active_camera: string }>("/api/camera/active", { method: "PUT", body: JSON.stringify({ name }) }),
  restartCamera: () => request("/api/camera/restart", { method: "POST" }),
  putDisplay: (display: DisplayConfig, persist = false) =>
    request<DisplayConfig>(`/api/camera/display?persist=${persist}`, {
      method: "PUT",
      body: JSON.stringify(display),
    }),
  depthAt: (x: number, y: number) =>
    request<DepthReading>(`/api/camera/depth?x=${Math.round(x)}&y=${Math.round(y)}`),
  snapshotUrl: (stream: string) => `/api/camera/snapshot/${stream}`,

  getCalibration: () => request<Calibration>("/api/calibration"),
  putBowlRoi: (roi: Roi | null) =>
    request<Calibration>("/api/calibration/bowl-roi", { method: "PUT", body: JSON.stringify(roi) }),
  detectBowl: (shape: BowlShape, frames = 5) =>
    request<DetectResult>("/api/calibration/detect-bowl", { method: "POST", body: JSON.stringify({ frames, shape }) }),
  putBowlRim: (rim: RimCircle, margin_mm: number) =>
    request<Calibration>("/api/calibration/bowl-rim", { method: "PUT", body: JSON.stringify({ rim, margin_mm }) }),
  putBowlPan: (pan: PanRect, margin_mm: number) =>
    request<Calibration>("/api/calibration/bowl-pan", { method: "PUT", body: JSON.stringify({ pan, margin_mm }) }),
  putVisualPreset: (preset: string | null) =>
    request<{ visual_preset: string | null }>("/api/camera/visual-preset", { method: "PUT", body: JSON.stringify({ preset }) }),
  putExposure: (body: { auto_exposure: boolean | null; exposure_us?: number | null; gain?: number | null }) =>
    request<{ applied: Record<string, unknown> | null }>("/api/camera/exposure", { method: "PUT", body: JSON.stringify(body) }),
  depthQuality: (frames = 15) =>
    request<DepthQuality>("/api/volume/depth-quality", { method: "POST", body: JSON.stringify({ frames }) }),
  putSettings: (settings: VolumeSettings) =>
    request<Calibration>("/api/calibration/settings", { method: "PUT", body: JSON.stringify(settings) }),
  scanReference: (frames: number) =>
    request<Calibration>("/api/calibration/reference", { method: "POST", body: JSON.stringify({ frames }) }),
  clearReference: () => request<Calibration>("/api/calibration/reference", { method: "DELETE" }),
  measure: (frames: number) =>
    request<Measurement>("/api/volume/measure", { method: "POST", body: JSON.stringify({ frames }) }),
  differenceMapUrl: (rangeM: number, bust: number) => `/api/volume/difference-map.jpg?range_m=${rangeM}&t=${bust}`,
};

export function wsUrl(path: string): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${path}`;
}
