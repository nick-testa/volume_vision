import { useEffect, useState } from "react";
import { api } from "../api";
import { RoiEditor } from "../components/RoiEditor";
import { Segmented } from "../components/Segmented";
import { VolumeReadout } from "../components/VolumeReadout";
import { useStream } from "../context/StreamContext";
import { BOWL_COLOR, useCalibration } from "../hooks/useCalibration";
import type { BowlShape, DetectResult, LiveVolume, Measurement, Roi, VolumeSettings, CameraStatus, DepthQuality } from "../types";

type View = "color" | "depth" | "difference";

const CANDIDATE_COLOR = "#38bdf8";

function Row({ label, value, tone }: { label: string; value: string; tone?: "warn" }) {
  return (
    <div className="row">
      <span className="muted">{label}</span>
      <span className={`mono ${tone === "warn" ? "warn-text" : ""}`}>{value}</span>
    </div>
  );
}

export function CalibrationPage() {
  const { frame, status } = useStream();
  const { calibration, error, run } = useCalibration();
  const [view, setView] = useState<View>("color");
  const [drawing, setDrawing] = useState(false);
  const [frames, setFrames] = useState(30);
  const [scanning, setScanning] = useState(false);
  const [rangeMm, setRangeMm] = useState(80);
  const [bust, setBust] = useState(0);
  const [detected, setDetected] = useState<DetectResult | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [detectError, setDetectError] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const [marginMm, setMarginMm] = useState(10);
  // Round bowl or rectangular pan: picks the detector and the shape a drawn ROI gets.
  // Starts from the saved ROI's shape.
  const [shape, setShape] = useState<BowlShape | null>(null);
  const savedShape: BowlShape = calibration?.bowl_roi?.shape === "rect" ? "rectangle" : "circle";
  const bowlShape = shape ?? savedShape;
  const isPan = bowlShape === "rectangle";
  const changeShape = (s: BowlShape) => {
    setShape(s);
    setDetected(null);
    setDetectError(null);
    setHovered(null);
  };

  const reference = calibration?.reference ?? null;
  const settings = calibration?.settings;
  const aligned = frame?.depth_aligned_to_color ?? false;
  const size = frame?.sizes.depth;
  // ROIs live in depth-image pixels; the color image only shares them when aligned
  const shown: View = view === "color" && !aligned ? "depth" : view === "difference" && !reference ? "color" : view;

  let src: string | undefined;
  if (shown === "difference") src = api.differenceMapUrl(rangeMm / 1000, bust);
  else if (frame?.images[shown]) src = `data:image/jpeg;base64,${frame.images[shown]}`;

  // The whole depth image as the measured region (a pan filling the view). Nothing
  // around it is in view, so drift correction can't run and is switched off.
  const useWholeView = async () => {
    if (!size) return;
    const [w, h] = size;
    const ok = await run(() => api.putBowlRoi({
      x: 0, y: 0, width: w, height: h, image_width: w, image_height: h, shape: "rect", angle_deg: 0,
    }));
    if (ok && settings?.drift_correction) await run(() => api.putSettings({ ...settings, drift_correction: false }));
    if (ok) {
      setDetected(null);
      setDrawing(false);
    }
  };

  const onDraw = (_key: string, roi: Roi) => run(() => api.putBowlRoi(roi)).then((ok) => ok && setDrawing(false));

  const detect = async () => {
    setDetecting(true);
    setDetectError(null);
    setDrawing(false);
    try {
      const result = await api.detectBowl(bowlShape);
      setDetected(result);
      if (!result.candidates.length) {
        setDetectError(isPan
          ? "No pan found. Either have the whole pan in view with its rim at least 5 mm above the table, or have the empty pan's floor fill the middle of the view with its walls rising around it."
          : "No bowl rim found. Is the bowl fully in view and the camera looking down?");
      }
    } catch (e) {
      setDetectError(e instanceof Error ? e.message : String(e));
    }
    setDetecting(false);
  };

  const pickCandidate = async (key: string) => {
    if (!detected) return;
    const size = { image_width: detected.image_width, image_height: detected.image_height };
    let ok = false;
    if (detected.shape === "rectangle") {
      const c = detected.candidates[Number(key)];
      if (!c) return;
      ok = await run(() => api.putBowlPan({
        cx: c.cx, cy: c.cy, width_px: c.width_px, height_px: c.height_px, angle_deg: c.angle_deg,
        px_per_mm: c.px_per_mm, ...size,
      }, marginMm));
    } else {
      const c = detected.candidates[Number(key)];
      if (!c) return;
      ok = await run(() => api.putBowlRim({ cx: c.cx, cy: c.cy, radius_px: c.radius_px, px_per_mm: c.px_per_mm, ...size },
        marginMm));
    }
    if (ok) {
      setDetected(null);
      setHovered(null);
    }
  };

  const imageSize = detected ? [detected.image_width, detected.image_height] as [number, number] : [1, 1] as [number, number];
  const circles = detected?.shape === "circle" ? detected.candidates.map((c, i) => ({
    key: String(i), label: `#${i + 1}`, cx: c.cx, cy: c.cy, r: c.radius_px, color: CANDIDATE_COLOR,
    imageSize, highlighted: hovered === String(i),
  })) : [];
  const rects = detected?.shape === "rectangle" ? detected.candidates.map((c, i) => ({
    key: String(i), label: `#${i + 1}`, cx: c.cx, cy: c.cy, width: c.width_px, height: c.height_px, angle: c.angle_deg,
    color: CANDIDATE_COLOR, imageSize, highlighted: hovered === String(i),
  })) : [];
  const roi = calibration?.bowl_roi ?? null;
  const isWholeView = roi != null && roi.shape === "rect" && Math.abs(roi.angle_deg ?? 0) < 0.01
    && roi.x <= 0 && roi.y <= 0 && roi.x + roi.width >= roi.image_width && roi.y + roi.height >= roi.image_height;

  const scan = async () => {
    setScanning(true);
    const ok = await run(() => api.scanReference(frames));
    setScanning(false);
    if (ok) setView("difference");
  };

  const saveSettings = (patch: Partial<VolumeSettings>) =>
    settings && run(() => api.putSettings({ ...settings, ...patch }));

  const lowValid = reference?.bowl_valid_fraction != null && reference.bowl_valid_fraction < 0.95;

  return (
    <main className="layout">
      <div className="streams single">
        <RoiEditor
          src={src}
          size={size}
          drawKey={drawing ? "bowl" : null}
          onDraw={onDraw}
          circles={circles}
          rects={rects}
          onCircleClick={pickCandidate}
          onCircleHover={setHovered}
          // Poll the difference map: request the next image once this one settles
          onImageSettled={shown === "difference" ? () => window.setTimeout(() => setBust((b) => b + 1), 250) : undefined}
          overlays={[{ key: "bowl", label: isPan ? "Pan" : "Bowl", roi, color: BOWL_COLOR, shape: isPan ? "rect" : "ellipse" }]}
          header={
            <div className="toolbar">
              <Segmented<View> label="Image" value={shown} onChange={setView} options={[
                { value: "color", label: "Color", disabled: !aligned, title: aligned ? undefined : "Enable 'Align depth to color' to draw on color" },
                { value: "depth", label: "Depth" },
                { value: "difference", label: "Height above tare", disabled: !reference, title: reference ? "Current depth relative to the tare" : "Scan the empty bowl first" },
              ]} />
              <Segmented<"on" | "off"> label="Draw" value={drawing ? "on" : "off"} onChange={(v) => setDrawing(v === "on")} options={[
                { value: "on", label: "Draw bowl ROI" },
                { value: "off", label: "Off" },
              ]} />
            </div>
          }
          footer={
            <>
              <p className="muted small">
                {detected?.candidates.length
                  ? `Click a ${isPan ? "rectangle" : "circle"} (or “Use” in the list) to make it the ${isPan ? "pan" : "bowl"} ROI.`
                  : drawing
                  ? isPan
                    ? "Drag a rectangle around the whole pan, about 1 cm outside the rim. It is saved on release. (Drawn rectangles are not rotated; use Detect for a turned pan.)"
                    : "Drag a rectangle around the whole bowl, about 1 cm outside the rim. It is saved on release."
                  : roi?.shape === "rect"
                  ? "Volume is measured inside the green rectangle. A band around it (table) is used to check for drift and a moved pan."
                  : "Volume is measured inside the green ellipse. The corners outside it (table and rim) are used to check for drift and a moved bowl."}
              </p>
              {shown === "difference" && (
                <div className="legend">
                  <span className="mono small">0 mm</span>
                  <div className={`legend-bar cmap-${frame?.depth_colormap ?? "turbo"}`} style={{ transform: "scaleX(-1)" }} />
                  <span className="mono small">{rangeMm} mm above empty</span>
                  <label className="inline-label">
                    <input type="number" min={5} max={1000} step={5} value={rangeMm} aria-label="Difference map range (mm)"
                      onChange={(e) => setRangeMm(Math.max(5, Number(e.target.value) || 80))} />
                    mm
                  </label>
                </div>
              )}
            </>
          }
        />
      </div>

      <aside className="sidebar">
        {error && <div className="card bad-text small">{error}</div>}

        <section className="card">
          <div className="card-title">
            <h2><span className="swatch" style={{ background: BOWL_COLOR }} /> 1 · {isPan ? "Hotel pan" : "Bowl"} position</h2>
            <Segmented<BowlShape> label="Container type" value={bowlShape} onChange={changeShape} options={[
              { value: "circle", label: "Bowl", title: "Round bowl: measured inside an ellipse" },
              { value: "rectangle", label: "Hotel pan", title: "Hotel pan, or any rectangular pan or tray: measured inside a (rotated) rectangle" },
            ]} />
          </div>
          <ol className="steps muted small">
            <li>Mark a spot for the {isPan ? "pan" : "bowl"} (tape corners or a traced outline). It needs to go back within about 3 mm each time.</li>
            <li>Mount the camera looking straight down (D415: about 45–50 cm above the table; D405: 25–32 cm).</li>
            {isPan ? (
              <li>If the pan fills the view (no table showing), click Use whole view; the whole image is measured. Otherwise put the empty pan on its mark and click Detect pan. A pan with table around it is outlined on the outer edge of its rim (following it if it is turned). A pan that fills the view is outlined by following its walls up from the floor to the inner edge of the rim, which may run past the image edge; only the part in view is measured. The ROI is set that far plus the margin. (Or draw it: “Draw bowl ROI” and drag a rectangle about 1 cm outside the rim.)</li>
            ) : (
              <li>Put the empty bowl on its mark and click Detect bowl. Pick the circle on the outer edge of the rim; the ROI is set that far plus the margin. (Or draw it: “Draw bowl ROI” and drag a rectangle about 1 cm outside the rim.)</li>
            )}
          </ol>
          {roi && (roi.shape === "rect") !== isPan && (
            <p className="warn-text small">
              The saved ROI is {roi.shape === "rect" ? "a rectangle" : "round"}. Detect or draw a new one to switch it to {isPan ? "a rectangle" : "round"}.
            </p>
          )}
          <div className="field-grid">
            <label title="How far outside the rim the measured region goes. About 10 mm makes small placement errors cancel.">Margin (mm)
              <input type="number" min={0} max={50} step={1} value={marginMm}
                onChange={(e) => setMarginMm(Math.max(0, Number(e.target.value) || 0))} />
            </label>
          </div>
          <div className="actions">
            {detected && <button className="ghost" onClick={() => { setDetected(null); setDetectError(null); }}>Cancel</button>}
            {isPan && (
              <button className="ghost" onClick={useWholeView} disabled={!size || isWholeView}
                title="Measure the whole image, for a pan that fills the view. Switches drift correction off (nothing around the pan is in view).">
                Use whole view
              </button>
            )}
            <button className={calibration?.bowl_roi ? "ghost" : undefined} onClick={detect} disabled={detecting}>
              {detecting ? "Detecting…" : isPan ? "Detect pan" : "Detect bowl"}
            </button>
          </div>
          {detectError && <p className="warn-text small">{detectError}</p>}
          {detected && detected.candidates.length > 0 && (
            <div className="candidates">
              {detected.shape === "circle" ? detected.candidates.map((c, i) => (
                <div key={i} className={`candidate ${hovered === String(i) ? "highlighted" : ""}`}
                  onPointerEnter={() => setHovered(String(i))} onPointerLeave={() => setHovered(null)}>
                  <span className="mono">#{i + 1}</span>
                  <span className="grow small">
                    {c.diameter_mm != null ? `${(c.diameter_mm / 10).toFixed(1)} cm across` : `${(2 * c.radius_px).toFixed(0)} px across`}
                    {c.rim_step_mm != null && <span className="muted"> · rim {c.rim_step_mm.toFixed(0)} mm high</span>}
                    <span className="muted"> · {c.sources.join(" + ")}</span>
                  </span>
                  <button onClick={() => pickCandidate(String(i))}>Use</button>
                </div>
              )) : detected.candidates.map((c, i) => (
                <div key={i} className={`candidate ${hovered === String(i) ? "highlighted" : ""}`}
                  onPointerEnter={() => setHovered(String(i))} onPointerLeave={() => setHovered(null)}>
                  <span className="mono">#{i + 1}</span>
                  <span className="grow small">
                    {c.width_mm != null && c.height_mm != null
                      ? `${(c.width_mm / 10).toFixed(1)} × ${(c.height_mm / 10).toFixed(1)} cm${c.clipped ? " in view" : ""}`
                      : `${c.width_px.toFixed(0)} × ${c.height_px.toFixed(0)} px`}
                    {c.rim_step_mm != null && <span className="muted"> · {c.kind === "walls"
                      ? `walls ${c.clipped ? "≥ " : "≈ "}${c.rim_step_mm.toFixed(0)} mm` : `rim ${c.rim_step_mm.toFixed(0)} mm high`}</span>}
                    {c.kind === "walls" && <span className="muted"> · inner rim edge{c.clipped ? ", runs past the view" : ""}</span>}
                    {Math.abs(c.angle_deg) >= 0.5 && <span className="muted"> · turned {c.angle_deg.toFixed(0)}°</span>}
                    {c.kind === "rim" && (c.inside_depth_mm ?? 0) < 8 && <span className="muted"> · solid (not hollow)</span>}
                  </span>
                  <button onClick={() => pickCandidate(String(i))}>Use</button>
                </div>
              ))}
            </div>
          )}
          <Row label="ROI" value={isWholeView ? `whole view (${roi!.width}×${roi!.height})` : roi
            ? `${roi.shape === "rect" ? "rectangle" : "ellipse"} ${roi.width}×${roi.height} at (${roi.x}, ${roi.y})`
              + (roi.shape === "rect" && Math.abs(roi.angle_deg ?? 0) >= 0.5 ? `, turned ${(roi.angle_deg ?? 0).toFixed(0)}°` : "")
            : "not set"} />
          {roi && (
            <div className="actions">
              <button className="ghost" onClick={() => run(() => api.putBowlRoi(null))}>Clear ROI</button>
            </div>
          )}
        </section>

        <DepthQualityCard
          preset={status?.device?.depth_settings?.visual_preset ?? null}
          depthSettings={status?.device?.depth_settings}
          exposureNow={status?.exposure ?? null}
          live={frame?.volume}
          referencePreset={reference ? reference.visual_preset ?? null : undefined}
        />

        <section className="card">
          <h2>2 · Tare (zero)</h2>
          <ol className="steps muted small">
            <li>Let the camera warm up for about 20 minutes first. Depth drifts while it warms.</li>
            <li>Click Tare with the {isPan ? "pan" : "bowl"} on its mark and nothing moving in view. Several frames are median-combined into the zero surface that volume is measured from.</li>
            <li>Tare the empty {isPan ? "pan" : "bowl"} to measure everything in it, or tare with contents already in it to measure only what is added next (tare, add, Measure, tare again…).</li>
            <li>The live volume then reads close to 0 ml, and “Height above tare” shows everything in the 0 mm color.</li>
          </ol>
          <div className="field-grid">
            <label>Frames
              <input type="number" min={1} max={300} value={frames}
                onChange={(e) => setFrames(Math.max(1, Number(e.target.value) || 30))} />
            </label>
          </div>
          <div className="actions">
            {reference && <button className="ghost" onClick={() => run(api.clearReference)}>Clear tare</button>}
            <button onClick={scan} disabled={scanning || !calibration?.bowl_roi}
              title={calibration?.bowl_roi ? undefined : "Set the ROI first"}>
              {scanning ? "Taring…" : reference ? "Tare again" : "Tare (zero)"}
            </button>
          </div>
          {reference && (
            <>
              <h3>Tare</h3>
              <Row label="Tared" value={new Date(reference.captured_at).toLocaleString()} />
              <Row label="Frames / resolution" value={`${reference.frames} @ ${reference.image_width}×${reference.image_height}`} />
              {reference.bowl_median_depth_m != null && (
                <Row label="Camera → bowl (median)" value={`${(reference.bowl_median_depth_m * 100).toFixed(1)} cm`} />
              )}
              <Row label="Depth preset" value={reference.visual_preset ?? "device default"} />
              {reference.bowl_valid_fraction != null && (
                <Row label="ROI pixels with depth" tone={lowValid ? "warn" : undefined}
                  value={`${(reference.bowl_valid_fraction * 100).toFixed(1)}%`} />
              )}
              {reference.surface_tilt_deg != null && (
                <Row label="Surface tilt vs camera" value={reference.surface_tilt_deg < 0.3
                  ? `${reference.surface_tilt_deg.toFixed(1)}° (square on)`
                  : `${reference.surface_tilt_deg.toFixed(1)}°, farther towards the ${imageDirection(reference.surface_tilt_toward_deg ?? 0)}`} />
              )}
              {reference.bowl_filled_fraction != null && reference.bowl_filled_fraction > 0 && (
                <Row label="Holes filled in from around them" value={`${(reference.bowl_filled_fraction * 100).toFixed(1)}%${settings?.fill_holes ? "" : " (fill off: left out)"}`} />
              )}
              {lowValid && (
                <p className="warn-text small">
                  Parts of the bowl have no depth. Glossy or very dark bowls scan poorly; a matte bowl works best.
                </p>
              )}
            </>
          )}
        </section>

        {settings && <SettingsCard settings={settings} onSave={saveSettings} />}

        <VolumeReadout live={frame?.volume} />
      </aside>
    </main>
  );
}

/** Image direction name for an angle (0 = right, 90 = down). */
function imageDirection(deg: number): string {
  const names = ["right", "bottom right", "bottom", "bottom left", "left", "top left", "top", "top right"];
  return names[((Math.round(deg / 45) % 8) + 8) % 8];
}

/** Live smoothing choices (s); the backend accepts any value in 0.1–10. */
const SMOOTHING_STEPS = [0.1, 0.25, 0.5, 1, 1.5, 2, 3, 5, 10];

function nearestStep(s: number): number {
  let best = 0;
  SMOOTHING_STEPS.forEach((v, i) => { if (Math.abs(v - s) < Math.abs(SMOOTHING_STEPS[best] - s)) best = i; });
  return best;
}

function formatSeconds(s: number): string {
  return s < 1 ? `${Math.round(s * 1000)} ms` : `${s} s`;
}

function SettingsCard({ settings, onSave }: {
  settings: VolumeSettings;
  onSave: (patch: Partial<VolumeSettings>) => void;
}) {
  const [known, setKnown] = useState(250);
  const [check, setCheck] = useState<Measurement | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [factorText, setFactorText] = useState<string | null>(null);
  // The slider moves locally and saves when released, not on every step
  const [bias, setBias] = useState<number | null>(null);
  const biasValue = bias ?? settings.fill_deep_bias;
  const saveBias = () => {
    if (bias != null && bias !== settings.fill_deep_bias) onSave({ fill_deep_bias: bias });
    setBias(null);
  };
  const [smoothIdx, setSmoothIdx] = useState<number | null>(null);
  const smoothValue = smoothIdx != null ? SMOOTHING_STEPS[smoothIdx] : settings.live_smoothing_s;
  const saveSmoothing = () => {
    if (smoothIdx != null && SMOOTHING_STEPS[smoothIdx] !== settings.live_smoothing_s) {
      onSave({ live_smoothing_s: SMOOTHING_STEPS[smoothIdx] });
    }
    setSmoothIdx(null);
  };
  const [jumpText, setJumpText] = useState<string | null>(null);

  const runCheck = async () => {
    setChecking(true);
    setCheckError(null);
    try {
      setCheck(await api.measure(60));
    } catch (e) {
      setCheckError(e instanceof Error ? e.message : String(e));
    }
    setChecking(false);
  };
  const proposed = check && check.raw_volume_ml > 0 ? known / check.raw_volume_ml : null;
  const inRange = proposed != null && proposed >= 0.5 && proposed <= 2;

  return (
    <section className="card">
      <h2>3 · Settings</h2>
      <div className="checks column">
        <label title="Subtract the depth offset measured on the table/rim around the bowl">
          <input type="checkbox" checked={settings.drift_correction}
            onChange={(e) => onSave({ drift_correction: e.target.checked })} />
          Correct depth drift from the area around the bowl
        </label>
        <label>
          <input type="checkbox" checked={settings.fill_holes}
            onChange={(e) => onSave({ fill_holes: e.target.checked })} />
          Fill missing depth from neighbours (including glare holes in the tare)
        </label>
      </div>
      <div className="setting-block">
        <span className="muted small">Volume model</span>
        <Segmented label="Volume model" value={settings.volume_model} onChange={(v) => onSave({ volume_model: v })}
          options={[
            { value: "cone", label: "Cone",
              title: "Everything along each line of sight between the empty bowl and the surface. Exact for food in the bowl; counts air hidden behind steep sides." },
            { value: "column", label: "Column",
              title: "The column straight down beneath each visible point. Exact for steep objects on a flat surface (bench blocks); reads food in the bowl 2–9% low." },
          ]} />
        <p className="muted small">
          {settings.volume_model === "cone"
            ? "Cone: exact for food in the bowl. Steep-sided objects read high, because the air hidden behind their sides is counted."
            : "Column: for checking steep-sided objects on a flat surface. Food in the bowl reads 2–9% low (more when fuller); switch back to Cone for food."}
        </p>
      </div>
      <div className="setting-block">
        <label title="Where a filled hole takes its depth. Holes appear beside steep edges, between a raised surface and the floor.">
          <span className="muted small">
            Fill holes from: {biasValue === 0 ? "neighbour average" : biasValue === 1 ? "deepest neighbour"
              : `${Math.round((1 - biasValue) * 100)}% average · ${Math.round(biasValue * 100)}% deepest`}
          </span>
          <input type="range" min={0} max={1} step={0.05} value={biasValue} disabled={!settings.fill_holes}
            onChange={(e) => setBias(Number(e.target.value))}
            onPointerUp={saveBias} onKeyUp={saveBias} onBlur={saveBias} />
        </label>
        <div className="range-ends muted small"><span>Average</span><span>Deepest</span></div>
      </div>
      <div className="setting-block">
        <label title="The live reading is the median of the frames from this many seconds. Longer is steadier but follows changes more slowly. Measure is not affected.">
          <span className="muted small">Live smoothing: {formatSeconds(smoothValue)}</span>
          <input type="range" min={0} max={SMOOTHING_STEPS.length - 1} step={1}
            value={nearestStep(smoothValue)}
            onChange={(e) => setSmoothIdx(Number(e.target.value))}
            onPointerUp={saveSmoothing} onKeyUp={saveSmoothing} onBlur={saveSmoothing} />
        </label>
        <div className="range-ends muted small"><span>Fast</span><span>Steady</span></div>
      </div>
      <div className="field-grid" style={{ marginTop: 10 }}>
        <label title="A frame that differs from the live median by more than this (or 10% of it, if larger) restarts the smoothing, so real changes show at once. Raise it if the reading keeps restarting on noise; lower it to follow small additions faster.">
          Restart smoothing on a change of (ml)
          <input type="number" min={1} max={1000} step={1}
            value={jumpText ?? settings.live_jump_ml}
            onChange={(e) => setJumpText(e.target.value)}
            onBlur={() => {
              const v = Number(jumpText);
              if (jumpText != null && v >= 1 && v <= 1000) onSave({ live_jump_ml: v });
              setJumpText(null);
            }} />
        </label>
        <label>Scale factor
          <input type="number" min={0.5} max={2} step={0.001}
            value={factorText ?? settings.scale_factor}
            onChange={(e) => setFactorText(e.target.value)}
            onBlur={() => {
              const v = Number(factorText);
              if (factorText != null && v >= 0.5 && v <= 2) onSave({ scale_factor: v });
              setFactorText(null);
            }} />
        </label>
      </div>

      <h3>Known-volume check</h3>
      <p className="muted small">
        Level a known amount of your material in a measuring cup (or weigh it and divide by its density), pour it into
        the bowl and spread it out. Enter the amount and click Check. A 60-frame measurement is compared with it.
      </p>
      <div className="field-grid">
        <label>Known volume (ml)
          <input type="number" min={1} max={2000} value={known}
            onChange={(e) => setKnown(Math.max(1, Number(e.target.value) || 1))} />
        </label>
      </div>
      <div className="actions">
        <button className="ghost" onClick={runCheck} disabled={checking}>{checking ? "Measuring…" : "Check"}</button>
      </div>
      {checkError && <p className="bad-text small">{checkError}</p>}
      {check && (
        <>
          <Row label="Measured (unscaled)" value={`${check.raw_volume_ml.toFixed(1)} ml ± ${check.frame_std_ml.toFixed(1)}`} />
          <Row label="Error (with current factor)"
            value={`${(check.volume_ml - known >= 0 ? "+" : "")}${(check.volume_ml - known).toFixed(1)} ml (${((check.volume_ml / known - 1) * 100).toFixed(1)}%)`} />
          {proposed != null && (
            <>
              <Row label="Factor to match" tone={inRange ? undefined : "warn"} value={proposed.toFixed(3)} />
              <div className="actions">
                <button disabled={!inRange} onClick={() => onSave({ scale_factor: Number(proposed.toFixed(4)) })}>
                  Use factor {proposed.toFixed(3)}
                </button>
              </div>
              {!inRange && <p className="warn-text small">That is outside 0.5–2. Check the setup before applying a factor.</p>}
            </>
          )}
          <p className="muted small">
            Check a small and a large amount. If both need the same factor, it is a true scale error; if not, the
            difference is an offset (from placement or drift) and a factor will not fix it.
          </p>
        </>
      )}
    </section>
  );
}

const HIGH_ACCURACY = "High Accuracy";
const pct = (v: number | null | undefined) => (v == null ? "–" : `${(v * 100).toFixed(1)}%`);

/** Toggle the High Accuracy depth preset and compare how much of the bowl has depth. */
function DepthQualityCard({ preset, depthSettings, exposureNow, live, referencePreset }: {
  preset: string | null;
  depthSettings?: NonNullable<CameraStatus["device"]>["depth_settings"];
  exposureNow: CameraStatus["exposure"] | null;
  live?: LiveVolume;
  /** Preset of the tare scan; undefined when there is no tare. */
  referencePreset?: string | null;
}) {
  const fromCamera = preset?.toLowerCase() === HIGH_ACCURACY.toLowerCase();
  // Show the click immediately; the camera status catches up within a second
  const [pending, setPending] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (pending !== null && pending === fromCamera) setPending(null);
  }, [pending, fromCamera]);
  const on = pending ?? fromCamera;

  const set = async (value: "on" | "off") => {
    setPending(value === "on");
    setError(null);
    try {
      await api.putVisualPreset(value === "on" ? HIGH_ACCURACY : "Default");
    } catch (e) {
      setPending(null);
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const cov = live?.coverage;
  const scanMismatch = referencePreset !== undefined
    && (referencePreset ?? "").toLowerCase() !== (on ? HIGH_ACCURACY : "Default").toLowerCase();

  return (
    <section className="card">
      <div className="card-title">
        <h2>Depth quality</h2>
        <Segmented<"off" | "on"> label="High Accuracy preset" value={on ? "on" : "off"} onChange={set} options={[
          { value: "off", label: "Default" },
          { value: "on", label: "High Accuracy" },
        ]} />
      </div>
      <p className="muted small">
        High Accuracy drops depth the camera is unsure of, which on a plain bowl can leave whole areas empty.
        Switch it on and off and compare the live coverage below. The tare must be taken with the same setting.
      </p>
      <Row label="Interior with depth" value={pct(cov?.interior)}
        tone={cov?.interior != null && cov.interior < 0.95 ? "warn" : undefined} />
      <Row label="Rim with depth" value={cov ? (cov.rim == null ? "use Detect bowl to see" : pct(cov.rim)) : "–"}
        tone={cov?.rim != null && cov.rim < 0.8 ? "warn" : undefined} />
      {!cov && <p className="muted small">Set the bowl ROI to see coverage.</p>}
      {scanMismatch && (
        <p className="warn-text small">
          The tare used {referencePreset ?? "the device default"}. Tare again with this setting.
        </p>
      )}
      {error && <p className="bad-text small">{error}</p>}
      <ExposureControls settings={depthSettings} now={exposureNow ?? null} />
      <NoiseCheck />
    </section>
  );
}

/** Stereo exposure: auto, or a fixed exposure and gain (applied live and saved). */
function ExposureControls({ settings, now }: {
  settings?: NonNullable<CameraStatus["device"]>["depth_settings"];
  now: CameraStatus["exposure"] | null;
}) {
  const [auto, setAuto] = useState<boolean | null>(null);
  const [ms, setMs] = useState<string | null>(null);
  const [gain, setGain] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!settings || settings.auto_exposure == null) return null;  // camera without exposure control
  const autoValue = auto ?? settings.auto_exposure;
  const msValue = ms ?? String(((settings.exposure_us ?? 33000) / 1000).toFixed(1));
  const gainValue = gain ?? String(settings.gain ?? 16);
  const dirty = auto != null || ms != null || gain != null;

  const apply = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.putExposure(autoValue ? { auto_exposure: true }
        : { auto_exposure: false, exposure_us: Math.round(Number(msValue) * 1000), gain: Number(gainValue) });
      setAuto(null); setMs(null); setGain(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
    setBusy(false);
  };

  return (
    <>
      <h3>Exposure</h3>
      <p className="muted small">
        Poor exposure is the main cause of noisy depth. Keep gain at its lowest (16) and raise exposure instead;
        more light lets a shorter exposure work as well. A fixed exposure also stops auto-exposure hunting when
        reflections in the steel change. Tare again after changing it.
      </p>
      <div className="checks">
        <label><input type="checkbox" checked={autoValue} onChange={(e) => setAuto(e.target.checked)} /> Auto exposure</label>
      </div>
      {!autoValue && (
        <div className="field-grid">
          <label title="Up to 33 ms at 30 fps">Exposure (ms)
            <input type="number" min={0.1} max={165} step={0.5} value={msValue} onChange={(e) => setMs(e.target.value)} />
          </label>
          <label title="16 is the lowest and least noisy">Gain
            <input type="number" min={16} max={248} step={1} value={gainValue} onChange={(e) => setGain(e.target.value)} />
          </label>
        </div>
      )}
      <Row label="Now" value={now ? `${(now.exposure_us / 1000).toFixed(1)} ms, gain ${now.gain ?? "?"}` : "–"} />
      <div className="actions">
        <button className="ghost" onClick={apply} disabled={busy || !dirty}>{busy ? "Applying…" : "Apply exposure"}</button>
      </div>
      {error && <p className="bad-text small">{error}</p>}
    </>
  );
}

/** Intel's flat-target noise test on the middle of the ROI. */
function NoiseCheck() {
  const [result, setResult] = useState<DepthQuality | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await api.depthQuality(15));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
    setBusy(false);
  };
  const r = result;
  const filtersOn = r && (r.filters.spatial || r.filters.temporal || r.filters.smoothing);
  return (
    <>
      <h3>Noise check</h3>
      <p className="muted small">
        With something flat in the middle of the ROI (the empty pan floor) and nothing moving, measures 15 frames:
        each pixel's frame-to-frame noise, and the RMS distance from a fitted plane, Intel's measure, also given
        as stereo subpixel error. Use it to compare light, exposure and presets.
      </p>
      <div className="actions">
        <button className="ghost" onClick={run} disabled={busy}>{busy ? "Measuring…" : "Measure depth noise"}</button>
      </div>
      {error && <p className="bad-text small">{error}</p>}
      {r && (
        <>
          <Row label="Frame-to-frame noise" value={r.temporal_noise_mm != null ? `${r.temporal_noise_mm.toFixed(2)} mm` : "–"} />
          <Row label="Plane-fit RMS" value={r.plane_rms_mm != null
            ? `${r.plane_rms_mm.toFixed(2)} mm${r.expected_rms_mm != null ? ` (healthy camera ≈ ${r.expected_rms_mm.toFixed(2)})` : ""}` : "–"} />
          {r.subpixel != null && (
            <Row label="Subpixel" value={r.subpixel.toFixed(3)}
              tone={r.subpixel > 0.2 ? "warn" : undefined} />
          )}
          <Row label="Fill rate" value={pct(r.fill_rate)} tone={r.fill_rate < 0.95 ? "warn" : undefined} />
          <Row label="Distance" value={r.distance_mm != null ? `${(r.distance_mm / 10).toFixed(1)} cm` : "–"} />
          <Row label="Exposure / preset" value={`${r.exposure_us != null ? (r.exposure_us / 1000).toFixed(1) + " ms" : "?"}, gain ${r.gain ?? "?"}, ${r.visual_preset ?? "device default"}`} />
          <p className="muted small">
            Subpixel under 0.1 is a healthy camera on a well-textured target (brushed steel is weaker). Over about 0.2
            on a textured target, run On-Chip Calibration in the RealSense Viewer.
            {filtersOn ? " These numbers include the enabled depth filters, so raw noise is somewhat higher." : ""}
          </p>
        </>
      )}
    </>
  );
}
