import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { AppConfig, CameraConfig, DeviceInfo, Profiles, StreamName } from "../types";

const STREAMS: StreamName[] = ["color", "depth", "infrared"];
const num = (s: string) => (s.trim() === "" ? null : Number(s));

const optNumber = (v: string): number | null => (v.trim() === "" ? null : Number(v));
const NAME_RE = /^[A-Za-z0-9_-]{1,32}$/;

/** Camera setups (one per camera owned, e.g. D415 and D405) and their settings.
 * Saving makes the edited setup the active one and reopens the camera. */
const FILTER_TITLES = {
  spatial: "RealSense spatial filter. It blocks the backend while it runs, so at 1280×720 the live volume updates only about once a second. Edge-preserving smoothing does the same job without that.",
  smoothing: "Bilateral smoothing in OpenCV: averages neighbouring depth but leaves edges sharp, and does not slow the live volume (unlike the RealSense spatial filter).",
};

export function CameraSettings({ profiles }: { profiles: Profiles | null }) {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState<{ name: string; model: string } | null>(null);
  const [devices, setDevices] = useState<DeviceInfo[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refreshDevices = useCallback(() => {
    api.getDevices().then(setDevices).catch((e) => setMessage(`Device query failed: ${e}`));
  }, []);

  useEffect(() => {
    api.getConfig().then((c) => { setConfig(c); setEditing(c.active_camera); }).catch((e) => setMessage(String(e)));
    refreshDevices();
  }, [refreshDevices]);

  if (!config || !editing || !config.cameras[editing]) {
    return <section className="card"><h2>Camera</h2><p className="muted small">{message ?? "Loading…"}</p></section>;
  }

  const cam = config.cameras[editing];
  const isActive = editing === config.active_camera;
  const set = (patch: Partial<CameraConfig>) =>
    setConfig({ ...config, cameras: { ...config.cameras, [editing]: { ...cam, ...patch } } });
  const setStream = (name: StreamName, patch: Partial<CameraConfig["streams"][StreamName]>) =>
    set({ streams: { ...cam.streams, [name]: { ...cam.streams[name], ...patch } } });

  const apply = async () => {
    setBusy(true);
    setMessage(null);
    try {
      // Keep display settings as currently live on the server
      const current = await api.getConfig();
      const saved = await api.putConfig({ ...config, active_camera: editing, display: current.display });
      setConfig(saved);
      setMessage(isActive ? "Saved. Camera restarting…"
        : `Saved. Switching to ${editing}; it uses its own ROI and tare.`);
    } catch (e) {
      setMessage(String(e));
    } finally {
      setBusy(false);
    }
  };

  const restart = async () => {
    setBusy(true);
    try {
      await api.restartCamera();
      setMessage("Camera restarting…");
    } finally {
      setBusy(false);
    }
  };

  const modelNames = Object.keys(profiles?.models ?? {});
  const models = ["auto", ...modelNames];
  const profile = profiles?.models[cam.model];
  const noProjector = cam.type === "realsense" && profile?.has_projector === false;

  const addSetup = () => {
    if (!adding || !profiles) return;
    const name = adding.name.trim() || adding.model;
    if (!NAME_RE.test(name)) return setMessage("Name: letters, digits, '-' or '_' (up to 32 characters)");
    if (config.cameras[name]) return setMessage(`There is already a setup called ${name}`);
    const seed = adding.model === "mock" ? profiles.mock_recommended : profiles.models[adding.model].recommended;
    setConfig({ ...config, cameras: { ...config.cameras, [name]: structuredClone(seed) } });
    setEditing(name);
    setAdding(null);
    setMessage(`Added ${name} with recommended ${adding.model} settings. Not saved yet.`);
  };

  const removeSetup = () => {
    const { [editing]: _, ...rest } = config.cameras;
    setConfig({ ...config, cameras: rest });
    setEditing(config.active_camera);
    setMessage(`Removed ${editing}. Click "Apply & save" to keep the change (its calibration files stay on disk).`);
  };

  return (
    <section className="card">
      <h2>Camera</h2>
      <div className="field-grid">
        <label className="span-2" title="One setup per camera. Each keeps its own settings and its own ROI and tare.">
          Camera setup
          <div className="inline">
            <select value={editing} onChange={(e) => { setEditing(e.target.value); setMessage(null); }}>
              {Object.keys(config.cameras).map((n) => (
                <option key={n} value={n}>{n}{n === config.active_camera ? " (active)" : ""}</option>
              ))}
            </select>
            <button className="ghost" onClick={() => setAdding(adding ? null : { name: "", model: modelNames.includes("D405") ? "D405" : modelNames[0] ?? "mock" })}
              title="Add a camera setup">+</button>
            {!isActive && <button className="ghost" onClick={removeSetup} title="Remove this camera setup">−</button>}
          </div>
        </label>
        {adding && (
          <>
            <label>
              New setup name
              <input value={adding.name} placeholder={adding.model} onChange={(e) => setAdding({ ...adding, name: e.target.value })} />
            </label>
            <label>
              Model
              <div className="inline">
                <select value={adding.model} onChange={(e) => setAdding({ ...adding, model: e.target.value })}>
                  {[...modelNames, "mock"].map((m) => <option key={m}>{m}</option>)}
                </select>
                <button onClick={addSetup}>Add</button>
              </div>
            </label>
          </>
        )}
      </div>
      {!isActive && (
        <p className="muted small">
          Editing <strong>{editing}</strong>; <strong>{config.active_camera}</strong> is running.
          "Switch &amp; save" opens {editing} instead.
        </p>
      )}
      {profile?.notes && cam.type === "realsense" && <p className="muted small">{cam.model}: {profile.notes}</p>}

      <div className="field-grid">
        <label>
          Type
          <select value={cam.type} onChange={(e) => set({ type: e.target.value })}>
            {(profiles?.camera_types ?? [cam.type]).map((t) => <option key={t}>{t}</option>)}
          </select>
        </label>
        <label>
          Model
          <select value={cam.model} onChange={(e) => set({ model: e.target.value })}>
            {models.includes(cam.model) ? null : <option>{cam.model}</option>}
            {models.map((m) => <option key={m}>{m}</option>)}
          </select>
        </label>
        <label className="span-2">
          Device
          <div className="inline">
            <select value={cam.serial_number ?? ""} onChange={(e) => set({ serial_number: e.target.value || null })}>
              <option value="">Any matching model</option>
              {cam.serial_number && !devices.some((d) => d.serial_number === cam.serial_number) && (
                <option value={cam.serial_number}>{cam.serial_number} (not connected)</option>
              )}
              {devices.map((d) => (
                <option key={d.serial_number} value={d.serial_number ?? ""}>
                  {d.model} · {d.serial_number}
                </option>
              ))}
            </select>
            <button className="ghost" onClick={refreshDevices} title="Rescan connected cameras">↻</button>
          </div>
        </label>
        {cam.type === "mock" && (
          <label>
            Mock scene
            <select value={cam.mock_scene} onChange={(e) => set({ mock_scene: e.target.value as CameraConfig["mock_scene"] })}>
              <option value="bowl">Round bowl</option>
              <option value="pan">Rectangular pan</option>
            </select>
          </label>
        )}
        <label>
          Orientation
          <select value={cam.orientation} onChange={(e) => set({ orientation: Number(e.target.value) as CameraConfig["orientation"] })}>
            {[0, 90, 180, 270].map((o) => <option key={o} value={o}>{o}°</option>)}
          </select>
        </label>
        <label>
          Visual preset
          <input placeholder="device default" value={cam.visual_preset ?? ""}
            onChange={(e) => set({ visual_preset: e.target.value || null })} />
        </label>
        <label title="Size of one depth step. 0.0001 = 0.1 mm (range limited to 6.55 m).">
          Depth units (m)
          <input type="number" placeholder="device default" step={0.0001} min={0.0001} max={0.01}
            value={cam.depth_units_m ?? ""} onChange={(e) => set({ depth_units_m: optNumber(e.target.value) })} />
        </label>
        <label title={noProjector ? `${cam.model} has no IR projector` : "Projector power in mW (D415 max 360)"}>
          Laser power (mW)
          <input type="number" placeholder={noProjector ? "no projector" : "device default"} step={10} min={0} max={360}
            disabled={noProjector} value={cam.laser_power_mw ?? ""} onChange={(e) => set({ laser_power_mw: optNumber(e.target.value) })} />
        </label>
        <label title="D400 advanced mode. Lets the camera see closer (and less far). First use restarts the camera once. Keep 0 on a D405: it already sees from 7 cm, and any shift cuts its range.">
          Disparity shift
          <input type="number" placeholder="device default" step={1} min={0} max={511}
            value={cam.disparity_shift ?? ""} onChange={(e) => set({ disparity_shift: optNumber(e.target.value) })} />
        </label>
      </div>

      <h3>Streams</h3>
      <table className="streams-table">
        <thead>
          <tr><th>On</th><th>Stream</th><th>Width</th><th>Height</th><th>FPS</th></tr>
        </thead>
        <tbody>
          {STREAMS.map((s) => (
            <tr key={s}>
              <td><input type="checkbox" aria-label={`Enable ${s}`} checked={cam.streams[s].enabled}
                onChange={(e) => setStream(s, { enabled: e.target.checked })} /></td>
              <td>{s}</td>
              {(["width", "height", "fps"] as const).map((k) => (
                <td key={k}>
                  <input type="number" placeholder="auto" aria-label={`${s} ${k}`} value={cam.streams[s][k] ?? ""}
                    onChange={(e) => setStream(s, { [k]: num(e.target.value) })} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>

      <div className="checks">
        <label><input type="checkbox" checked={cam.align_depth_to_color}
          onChange={(e) => set({ align_depth_to_color: e.target.checked })} /> Align depth to color</label>
        {(["spatial", "temporal", "hole_filling"] as const).map((f) => (
          <label key={f} title={f === "spatial" ? FILTER_TITLES.spatial : undefined}>
            <input type="checkbox" checked={cam.depth_filters[f]}
              onChange={(e) => set({ depth_filters: { ...cam.depth_filters, [f]: e.target.checked } })} />
            {" "}{f.replace("_", " ")} filter</label>
        ))}
        <label title={FILTER_TITLES.smoothing}>
          <input type="checkbox" checked={cam.depth_filters.smoothing}
            onChange={(e) => set({ depth_filters: { ...cam.depth_filters, smoothing: e.target.checked } })} />
          {" "}edge-preserving smoothing</label>
      </div>
      {cam.depth_filters.smoothing && (
        <div className="field-grid">
          <label title="Neighbours averaged on each side. Larger is smoother but slower and rounds curved surfaces more.">
            Smoothing radius (px)
            <input type="number" min={1} max={4} step={1} value={cam.depth_filters.smoothing_radius_px}
              onChange={(e) => {
                const v = Math.round(Number(e.target.value));
                if (v >= 1 && v <= 4) set({ depth_filters: { ...cam.depth_filters, smoothing_radius_px: v } });
              }} />
          </label>
          <label title="Neighbours whose depth differs by much more than this are left out, so edges stay sharp. Keep it a few times the depth noise (about 1 mm).">
            Edge threshold (mm)
            <input type="number" min={1} max={20} step={0.5} value={cam.depth_filters.smoothing_edge_mm}
              onChange={(e) => {
                const v = Number(e.target.value);
                if (v >= 1 && v <= 20) set({ depth_filters: { ...cam.depth_filters, smoothing_edge_mm: v } });
              }} />
          </label>
        </div>
      )}
      {cam.depth_filters.spatial && cam.depth_filters.smoothing && (
        <p className="warn-text small">Spatial filter and smoothing are both on. Smoothing replaces the spatial filter; turn spatial off for a fast live reading.</p>
      )}

      <div className="actions">
        {isActive && <button className="ghost" onClick={restart} disabled={busy}>Restart camera</button>}
        <button onClick={apply} disabled={busy}>{isActive ? <>Apply &amp; save</> : <>Switch &amp; save</>}</button>
      </div>
      {message && <p className="muted small">{message}</p>}
      <p className="muted small">Unsupported resolutions fall back to the closest mode the camera supports.</p>
    </section>
  );
}
