import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { CameraSettings } from "../components/CameraSettings";
import { DevicePanel } from "../components/DevicePanel";
import { DisplayControls } from "../components/DisplayControls";
import { MeasurePanel } from "../components/MeasurePanel";
import { StreamView, type Marker } from "../components/StreamView";
import { useStream } from "../context/StreamContext";
import type { DepthReading, Profiles } from "../types";

/** Raw camera streams, device info and camera settings. */
export function CameraPage() {
  const { frame, status } = useStream();
  const [profiles, setProfiles] = useState<Profiles | null>(null);
  const [markers, setMarkers] = useState<Marker[]>([]);
  const [readings, setReadings] = useState<Record<number, DepthReading | undefined>>({});
  const nextId = useRef(1);

  useEffect(() => {
    api.getProfiles().then(setProfiles).catch(() => undefined);
  }, []);

  // Poll depth at each marker so values stay live
  useEffect(() => {
    if (!markers.length) return;
    const poll = () =>
      Promise.all(markers.map((m) => api.depthAt(m.x, m.y).then((r) => [m.id, r] as const).catch(() => [m.id, undefined] as const)))
        .then((pairs) => setReadings(Object.fromEntries(pairs)));
    poll();
    const t = window.setInterval(poll, 500);
    return () => window.clearInterval(t);
  }, [markers]);

  const aligned = frame?.depth_aligned_to_color ?? false;
  const addMarker = useCallback((x: number, y: number) => {
    const id = nextId.current++;
    setMarkers((ms) => [...ms, { id, x, y, label: String(id) }]);
  }, []);

  const depthSize = frame?.sizes.depth;
  const range = frame?.depth_range_m;

  return (
    <main className="layout">
      <div className="streams">
        <StreamView
          title="Color"
          image={frame?.images.color}
          size={frame?.sizes.color}
          markers={aligned ? markers : []}
          onPick={aligned ? addMarker : undefined}
          snapshotHref={api.snapshotUrl("color")}
        />
        <StreamView
          title="Depth"
          image={frame?.images.depth}
          size={depthSize}
          markers={markers}
          onPick={depthSize ? addMarker : undefined}
          snapshotHref={api.snapshotUrl("depth")}
          footer={
            range && (
              <div className="legend">
                <span className="mono">{range[0].toFixed(2)} m</span>
                <div className={`legend-bar cmap-${frame?.depth_colormap}`} />
                <span className="mono">{range[1].toFixed(2)} m</span>
              </div>
            )
          }
        />
        {frame?.images.infrared && (
          <StreamView title="Infrared" image={frame.images.infrared} size={frame.sizes.infrared}
            snapshotHref={api.snapshotUrl("infrared")} />
        )}
      </div>

      <aside className="sidebar">
        <MeasurePanel
          markers={markers}
          readings={readings}
          onRemove={(id) => setMarkers((ms) => ms.filter((m) => m.id !== id))}
          onClear={() => setMarkers([])}
        />
        <DevicePanel status={status} stats={frame?.depth_stats ?? null} />
        <DisplayControls colormaps={profiles?.colormaps ?? ["turbo"]} defaultRange={status?.default_depth_range_m ?? null} />
        <CameraSettings profiles={profiles} />
      </aside>
    </main>
  );
}
