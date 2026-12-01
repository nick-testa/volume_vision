import type { LiveVolume, Measurement } from "../types";

const num = (v: number | null | undefined, digits: number, unit: string) =>
  v == null ? "–" : `${v.toFixed(digits)} ${unit}`;

/** Quality numbers behind a live reading or a measurement. */
export function Diagnostics({ v }: { v: LiveVolume | Measurement }) {
  return (
    <div className="volume-stats">
      <div><span className="muted">Valid pixels</span><span className="mono">{num((v.valid_fraction ?? 0) * 100, 1, "%")}</span></div>
      <div><span className="muted">Max height</span><span className="mono">{num(v.max_height_mm, 1, "mm")}</span></div>
      <div title="Median depth change of the table and rim around the bowl since the tare">
        <span className="muted">Depth drift</span>
        <span className="mono">{v.offset_mm == null ? "–" : `${v.offset_mm >= 0 ? "+" : ""}${v.offset_mm.toFixed(2)} mm`}</span>
      </div>
      <div title="Share of the area around the bowl that changed by more than 5 mm (bowl moved? something on the rim?)">
        <span className="muted">Around bowl changed</span>
        <span className="mono">{num(v.ring_changed_fraction == null ? null : v.ring_changed_fraction * 100, 1, "%")}</span>
      </div>
    </div>
  );
}

export function Warnings({ warnings }: { warnings: string[] }) {
  if (!warnings.length) return null;
  return (
    <ul className="warnings">
      {warnings.map((w) => <li key={w} className="warn-text small">{w}</li>)}
    </ul>
  );
}

/** Big live volume number plus the stats behind it. */
export function VolumeReadout({ live, large = false }: { live?: LiveVolume; large?: boolean }) {
  const ok = live?.state === "ok" && live.volume_ml != null;
  // The rolling window restarts on a big change, so a short window means "just changed";
  // a wide spread means it is still changing gradually
  const minSpan = Math.min(0.15, 0.5 * (live?.smoothing_s ?? 0.5));
  const settling = ok && ((live!.window ?? 0) < 2 || (live!.window_s ?? 0) < minSpan
    || (live!.spread_ml ?? 0) > Math.max(3, 0.02 * Math.abs(live!.volume_ml!)));
  return (
    <section className={`card volume-readout ${large ? "large" : ""}`}>
      <div className="card-title">
        <h2>Live volume</h2>
        {ok && <span className={`pill ${settling ? "warn" : "ok"}`}>{settling ? "Settling…" : "Stable"}</span>}
      </div>
      <div className="volume-value mono" aria-live="polite">
        {ok ? live!.volume_ml!.toFixed(0) : "–––"}
        <span className="unit"> ml</span>
      </div>
      <p className="muted small">
        {ok
          ? `Median of the last ${live!.window} frames (${(live!.window_s ?? 0).toFixed(1)} s)${live!.spread_ml != null ? `, ± ${live!.spread_ml.toFixed(1)} ml` : ""}. Use Measure for the value to record.`
          : "Volume above the tare, inside the measured region"}
      </p>
      {live?.message && <p className="small bad-text">{live.message}</p>}
      {ok && (
        <>
          <Warnings warnings={live!.warnings} />
          <Diagnostics v={live!} />
        </>
      )}
    </section>
  );
}
