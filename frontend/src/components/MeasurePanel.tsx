import type { DepthReading } from "../types";
import type { Marker } from "./StreamView";

export function MeasurePanel({ markers, readings, onRemove, onClear }: {
  markers: Marker[];
  readings: Record<number, DepthReading | undefined>;
  onRemove: (id: number) => void;
  onClear: () => void;
}) {
  return (
    <section className="card">
      <div className="card-title">
        <h2>Measure</h2>
        {markers.length > 0 && (
          <button className="ghost" onClick={onClear}>
            Clear
          </button>
        )}
      </div>
      {markers.length === 0 ? (
        <p className="muted small">Click the color or depth image to add a point. Values update live.</p>
      ) : (
        <table className="measure">
          <thead>
            <tr>
              <th>#</th>
              <th>Pixel</th>
              <th>Depth</th>
              <th>X, Y, Z (m)</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {markers.map((mk) => {
              const r = readings[mk.id];
              return (
                <tr key={mk.id}>
                  <td>{mk.label}</td>
                  <td className="mono">{mk.x},{mk.y}</td>
                  <td className="mono">{r?.depth_m != null ? `${r.depth_m.toFixed(3)}` : "–"}</td>
                  <td className="mono">{r?.point_m ? r.point_m.map((v) => v.toFixed(3)).join(", ") : "–"}</td>
                  <td>
                    <button className="ghost" aria-label={`Remove point ${mk.label}`} onClick={() => onRemove(mk.id)}>
                      ×
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
