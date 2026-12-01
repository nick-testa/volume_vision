import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { DisplayConfig } from "../types";

const num = (s: string) => (s.trim() === "" ? null : Number(s));

export function DisplayControls({ colormaps, defaultRange }: {
  colormaps: string[];
  defaultRange: [number, number] | null;
}) {
  const [display, setDisplay] = useState<DisplayConfig | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const timer = useRef<number>();

  useEffect(() => {
    api.getConfig().then((c) => setDisplay(c.display)).catch((e) => setMessage(String(e)));
  }, []);

  const update = (patch: Partial<DisplayConfig>) => {
    if (!display) return;
    const next = { ...display, ...patch };
    setDisplay(next);
    window.clearTimeout(timer.current);
    // Debounce so dragging doesn't flood the backend
    timer.current = window.setTimeout(() => {
      api.putDisplay(next).catch((e) => setMessage(String(e)));
    }, 150);
  };

  const save = async () => {
    if (!display) return;
    try {
      await api.putDisplay(display, true);
      setMessage("Saved to config.yaml");
    } catch (e) {
      setMessage(String(e));
    }
  };

  if (!display) return <section className="card"><h2>Display</h2><p className="muted small">{message ?? "Loading…"}</p></section>;

  return (
    <section className="card">
      <h2>Display</h2>
      <div className="field-grid">
        <label>
          Depth min (m)
          <input type="number" step="0.05" min="0" placeholder={defaultRange ? `auto (${defaultRange[0]})` : "auto"}
            value={display.depth_min_m ?? ""} onChange={(e) => update({ depth_min_m: num(e.target.value) })} />
        </label>
        <label>
          Depth max (m)
          <input type="number" step="0.05" min="0" placeholder={defaultRange ? `auto (${defaultRange[1]})` : "auto"}
            value={display.depth_max_m ?? ""} onChange={(e) => update({ depth_max_m: num(e.target.value) })} />
        </label>
        <label>
          Colormap
          <select value={display.depth_colormap} onChange={(e) => update({ depth_colormap: e.target.value })}>
            {colormaps.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label>
          JPEG quality
          <input type="number" min="10" max="100" value={display.jpeg_quality}
            onChange={(e) => update({ jpeg_quality: Number(e.target.value) || 80 })} />
        </label>
        <label>
          Max stream fps
          <input type="number" min="1" max="90" value={display.max_fps}
            onChange={(e) => update({ max_fps: Number(e.target.value) || 30 })} />
        </label>
      </div>
      <div className="actions">
        <button className="ghost" onClick={() => update({ depth_min_m: null, depth_max_m: null })}>Auto range</button>
        <button onClick={save}>Save as default</button>
      </div>
      {message && <p className="muted small">{message}</p>}
    </section>
  );
}
