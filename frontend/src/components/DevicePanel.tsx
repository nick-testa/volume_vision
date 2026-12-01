import type { CameraStatus, DepthStats } from "../types";

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="row">
      <span className="muted">{label}</span>
      <span className="mono">{value ?? "–"}</span>
    </div>
  );
}

const m = (v: number | null | undefined) => (v == null ? "–" : `${v.toFixed(3)} m`);

export function DevicePanel({ status, stats }: { status: CameraStatus | null; stats: DepthStats | null }) {
  const d = status?.device;
  return (
    <section className="card">
      <h2>Device</h2>
      <Row label="Model" value={d?.model} />
      <Row label="Name" value={d?.name} />
      <Row label="Serial" value={d?.serial_number} />
      <Row label="Firmware" value={d?.firmware_version} />
      <Row label="USB" value={d?.usb_type} />
      <Row label="Depth scale" value={d?.depth_scale} />
      {d?.profile_notes && <p className="muted small">{d.profile_notes}</p>}

      <h3>Streams</h3>
      {status?.streams.length ? (
        status.streams.map((s) => (
          <Row key={s.name} label={s.name} value={`${s.width}×${s.height} @ ${s.fps} · ${s.format}`} />
        ))
      ) : (
        <p className="muted small">None active</p>
      )}

      <h3>Depth</h3>
      <Row label="Center" value={m(stats?.center_m)} />
      <Row label="Min / Max" value={`${m(stats?.min_m)} / ${m(stats?.max_m)}`} />
      <Row label="Valid pixels" value={stats ? `${(stats.valid_fraction * 100).toFixed(1)}%` : "–"} />
    </section>
  );
}
