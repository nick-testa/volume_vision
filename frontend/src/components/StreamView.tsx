import type { MouseEvent } from "react";

export interface Marker {
  id: number;
  x: number;
  y: number;
  label: string;
}

interface Props {
  title: string;
  image?: string;
  size?: [number, number];
  markers?: Marker[];
  /** Called with pixel coordinates in the source image. */
  onPick?: (x: number, y: number) => void;
  footer?: React.ReactNode;
  snapshotHref?: string;
}

export function StreamView({ title, image, size, markers = [], onPick, footer, snapshotHref }: Props) {
  const handleClick = (e: MouseEvent<HTMLDivElement>) => {
    if (!onPick || !size) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - rect.left) / rect.width) * size[0];
    const y = ((e.clientY - rect.top) / rect.height) * size[1];
    onPick(Math.floor(x), Math.floor(y));
  };

  return (
    <section className="card stream">
      <header className="stream-header">
        <h2>{title}</h2>
        {size && <span className="muted mono">{size[0]}×{size[1]}</span>}
        {snapshotHref && image && (
          <a className="link" href={snapshotHref} target="_blank" rel="noreferrer">
            Snapshot
          </a>
        )}
      </header>
      <div
        className={`stream-frame ${onPick ? "pickable" : ""}`}
        style={size ? { aspectRatio: `${size[0]} / ${size[1]}` } : undefined}
        onClick={handleClick}
      >
        {image ? (
          <img src={`data:image/jpeg;base64,${image}`} alt={title} draggable={false} />
        ) : (
          <div className="stream-empty">No {title.toLowerCase()} stream</div>
        )}
        {size &&
          markers.map((m) => (
            <div
              key={m.id}
              className="marker"
              style={{ left: `${(m.x / size[0]) * 100}%`, top: `${(m.y / size[1]) * 100}%` }}
            >
              <span>{m.label}</span>
            </div>
          ))}
      </div>
      {footer && <footer className="stream-footer">{footer}</footer>}
    </section>
  );
}
