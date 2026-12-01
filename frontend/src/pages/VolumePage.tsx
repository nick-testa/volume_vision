import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { RoiEditor } from "../components/RoiEditor";
import { Diagnostics, VolumeReadout, Warnings } from "../components/VolumeReadout";
import { useStream } from "../context/StreamContext";
import { BOWL_COLOR, useCalibration } from "../hooks/useCalibration";
import type { Measurement } from "../types";

const RANGE_MM = 80;

/** Operator view: live camera and volume, and the Measure button. */
export function VolumePage() {
  const { frame } = useStream();
  const { calibration } = useCalibration();
  const [bust, setBust] = useState(0);
  const [result, setResult] = useState<Measurement | null>(null);
  const [frames, setFrames] = useState(30);
  const [measuring, setMeasuring] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const aligned = frame?.depth_aligned_to_color ?? false;
  const overlays = [{ key: "bowl", label: "Bowl", roi: calibration?.bowl_roi ?? null, color: BOWL_COLOR, shape: calibration?.bowl_roi?.shape ?? "ellipse" }];
  const color = frame?.images.color ? `data:image/jpeg;base64,${frame.images.color}` : undefined;
  const ready = frame?.volume?.state === "ok";

  const measure = async () => {
    setMeasuring(true);
    setError(null);
    try {
      setResult(await api.measure(frames));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
    setMeasuring(false);
  };

  return (
    <main className="layout volume-page">
      <div className="streams">
        <RoiEditor src={color} size={frame?.sizes.color} overlays={aligned ? overlays : []} header={<h2>Color</h2>} />
        <RoiEditor
          src={calibration?.reference ? api.differenceMapUrl(RANGE_MM / 1000, bust) : undefined}
          size={frame?.sizes.depth}
          overlays={overlays}
          onImageSettled={() => window.setTimeout(() => setBust((b) => b + 1), 250)}
          header={<h2>Height above tare</h2>}
          footer={
            <div className="legend">
              <span className="mono small">0 mm</span>
              <div className={`legend-bar cmap-${frame?.depth_colormap ?? "turbo"}`} style={{ transform: "scaleX(-1)" }} />
              <span className="mono small">{RANGE_MM} mm</span>
            </div>
          }
        />
      </div>

      <aside className="sidebar">
        <VolumeReadout live={frame?.volume} large />

        <section className="card">
          <h2>Measure</h2>
          <p className="muted small">
            Median-combines several frames, then computes the volume. Keep hands and utensils out of view while it runs
            (about a second at 30 fps).
          </p>
          <div className="field-grid">
            <label>Frames
              <input type="number" min={1} max={300} value={frames}
                onChange={(e) => setFrames(Math.max(1, Number(e.target.value) || 30))} />
            </label>
          </div>
          <div className="actions">
            <button onClick={measure} disabled={measuring || !ready}
              title={ready ? undefined : "Needs an ROI and a tare"}>
              {measuring ? "Measuring…" : "Measure"}
            </button>
          </div>
          {error && <p className="bad-text small">{error}</p>}
          {result && <LatestResult m={result} />}
        </section>

        <section className="card">
          <h2>Calibration</h2>
          {calibration?.reference ? (
            <>
              <div className="row"><span className="muted">Tared</span><span className="mono">{new Date(calibration.reference.captured_at).toLocaleString()}</span></div>
              <div className="row"><span className="muted">Scale factor</span><span className="mono">{calibration.settings.scale_factor.toFixed(3)}</span></div>
              <div className="row"><span className="muted">Volume model</span><span className="mono">{calibration.settings.volume_model}</span></div>
            </>
          ) : (
            <p className="muted small">No tare yet.</p>
          )}
          <div className="actions">
            <Link className="link" to="/calibration">Open calibration →</Link>
          </div>
        </section>
      </aside>
    </main>
  );
}

function LatestResult({ m }: { m: Measurement }) {
  const copy = () => navigator.clipboard?.writeText(m.volume_ml.toFixed(1));
  return (
    <>
      <h3>Last measurement · {new Date(m.measured_at).toLocaleTimeString()}</h3>
      <div className="card-title">
        <div className="measure-result mono">{m.volume_ml.toFixed(1)}<span className="unit"> ml</span></div>
        <button className="ghost" onClick={copy} title="Copy the value">Copy</button>
      </div>
      <p className="muted small">± {m.frame_std_ml.toFixed(1)} ml frame-to-frame over {m.frames} frames
        · {m.volume_model} model{m.fill_deep_bias != null ? ` · hole fill ${m.fill_deep_bias.toFixed(2)}` : ""}</p>
      <Warnings warnings={m.warnings} />
      <Diagnostics v={m} />
    </>
  );
}
