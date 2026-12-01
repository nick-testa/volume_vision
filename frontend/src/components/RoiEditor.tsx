import { useRef, useState, type PointerEvent, type ReactNode } from "react";
import type { Roi, RoiShape } from "../types";

export interface RoiOverlay {
  key: string;
  label: string;
  roi: Roi | null;
  color: string;
  /** Shape of a newly drawn ROI, and of a stored one without its own `shape`. "ellipse": the
   * ellipse inscribed in the ROI is what counts (the rectangle is drawn faintly). */
  shape?: RoiShape;
}

/** A clickable circle drawn over the image (e.g. a detected bowl rim). */
export interface CircleMark {
  key: string;
  label: string;
  cx: number;
  cy: number;
  r: number;
  color: string;
  /** Size of the image the circle was found in (it is rescaled like an ROI). */
  imageSize: [number, number];
  highlighted?: boolean;
}

/** A clickable (rotated) rectangle drawn over the image (e.g. a detected pan rim). */
export interface RectMark {
  key: string;
  label: string;
  cx: number;
  cy: number;
  width: number;
  height: number;
  /** Width axis, from +x towards +y. */
  angle: number;
  color: string;
  imageSize: [number, number];
  highlighted?: boolean;
}

interface Props {
  /** Image URL (data: or http). */
  src?: string;
  /** Size of the coordinate space (depth image pixels). */
  size?: [number, number];
  overlays: RoiOverlay[];
  /** When set, dragging draws a new ROI for this overlay key. */
  drawKey?: string | null;
  onDraw?: (key: string, roi: Roi) => void;
  /** Called when the image finishes loading or fails (for polled images). */
  onImageSettled?: () => void;
  circles?: CircleMark[];
  onCircleClick?: (key: string) => void;
  onCircleHover?: (key: string | null) => void;
  rects?: RectMark[];
  header?: ReactNode;
  footer?: ReactNode;
}

type Pt = { x: number; y: number };

/** Image with ROI overlays (ellipse or rectangle); drag to draw when ``drawKey`` is set.
 * Candidate circles and rectangles are clickable via ``onCircleClick``/``onCircleHover``. */
export function RoiEditor({
  src, size, overlays, drawKey, onDraw, onImageSettled, circles = [], onCircleClick, onCircleHover, rects = [],
  header, footer,
}: Props) {
  const [start, setStart] = useState<Pt | null>(null);
  const [end, setEnd] = useState<Pt | null>(null);
  const frameRef = useRef<HTMLDivElement>(null);

  const toPx = (e: PointerEvent): Pt | null => {
    if (!size || !frameRef.current) return null;
    const r = frameRef.current.getBoundingClientRect();
    const clamp = (v: number, max: number) => Math.min(Math.max(v, 0), max);
    return {
      x: Math.round(clamp(((e.clientX - r.left) / r.width) * size[0], size[0])),
      y: Math.round(clamp(((e.clientY - r.top) / r.height) * size[1], size[1])),
    };
  };

  const onDown = (e: PointerEvent<HTMLDivElement>) => {
    if (!drawKey) return;
    const p = toPx(e);
    if (!p) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setStart(p);
    setEnd(p);
  };
  const onMove = (e: PointerEvent) => start && setEnd(toPx(e));
  const onUp = () => {
    if (start && end && drawKey && size && onDraw) {
      const x = Math.min(start.x, end.x), y = Math.min(start.y, end.y);
      const width = Math.abs(end.x - start.x), height = Math.abs(end.y - start.y);
      if (width >= 4 && height >= 4) {
        const shape = overlays.find((o) => o.key === drawKey)?.shape ?? "rect";
        onDraw(drawKey, { x, y, width, height, image_width: size[0], image_height: size[1], shape, angle_deg: 0 });
      }
    }
    setStart(null);
    setEnd(null);
  };

  const draft = start && end
    ? { x: Math.min(start.x, end.x), y: Math.min(start.y, end.y), w: Math.abs(end.x - start.x), h: Math.abs(end.y - start.y) }
    : null;
  const drawing = overlays.find((o) => o.key === drawKey);
  const draftColor = drawing?.color ?? "#fff";
  // Stored ROIs are rescaled if the stream resolution changed since they were drawn
  const scaled = size
    ? overlays.flatMap((o) => {
        if (!o.roi) return [];
        const sx = size[0] / o.roi.image_width, sy = size[1] / o.roi.image_height;
        return [{
          ...o, x: o.roi.x * sx, y: o.roi.y * sy, w: o.roi.width * sx, h: o.roi.height * sy,
          drawn: o.roi.shape ?? o.shape ?? "ellipse", angle: o.roi.angle_deg ?? 0,
        }];
      })
    : [];

  return (
    <section className="card stream">
      {header && <header className="stream-header">{header}</header>}
      <div
        ref={frameRef}
        className={`stream-frame ${drawKey ? "drawable" : ""}`}
        style={size ? { aspectRatio: `${size[0]} / ${size[1]}` } : undefined}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={onUp}
        onPointerCancel={onUp}
      >
        {src ? <img src={src} alt="" draggable={false} onLoad={onImageSettled} onError={onImageSettled} /> : <div className="stream-empty">No image</div>}
        {size && (
          <svg className="roi-layer" viewBox={`0 0 ${size[0]} ${size[1]}`} preserveAspectRatio="none">
            {scaled.map((o) => o.drawn === "ellipse" ? (
              <g key={o.key}>
                <rect x={o.x} y={o.y} width={o.w} height={o.h} fill="none" stroke={o.color} strokeOpacity={0.5}
                  strokeWidth={1} strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />
                <ellipse cx={o.x + o.w / 2} cy={o.y + o.h / 2} rx={o.w / 2} ry={o.h / 2} fill={o.color}
                  fillOpacity={0.12} stroke={o.color} strokeWidth={2} vectorEffect="non-scaling-stroke" />
              </g>
            ) : (
              <rect key={o.key} x={o.x} y={o.y} width={o.w} height={o.h} fill={o.color} fillOpacity={0.12}
                stroke={o.color} strokeWidth={2} vectorEffect="non-scaling-stroke"
                transform={o.angle ? `rotate(${o.angle} ${o.x + o.w / 2} ${o.y + o.h / 2})` : undefined} />
            ))}
            {rects.map((r) => {
              const sx = size[0] / r.imageSize[0], sy = size[1] / r.imageSize[1];
              const cx = r.cx * sx, cy = r.cy * sy, w = r.width * sx, h = r.height * sy;
              const box = { x: cx - w / 2, y: cy - h / 2, width: w, height: h, fill: "none",
                transform: `rotate(${r.angle} ${cx} ${cy})`, vectorEffect: "non-scaling-stroke" as const };
              return (
                <g key={r.key} className="circle-mark" onClick={() => onCircleClick?.(r.key)}
                  onPointerEnter={() => onCircleHover?.(r.key)} onPointerLeave={() => onCircleHover?.(null)}>
                  <rect {...box} stroke={r.color} strokeWidth={r.highlighted ? 3 : 2}
                    strokeDasharray={r.highlighted ? undefined : "8 5"} />
                  <rect {...box} stroke="transparent" strokeWidth={16} />
                </g>
              );
            })}
            {/* Largest first, so smaller (concentric) circles stay clickable on top */}
            {[...circles].sort((a, b) => b.r - a.r).map((c) => {
              const sx = size[0] / c.imageSize[0], sy = size[1] / c.imageSize[1];
              return (
                <g key={c.key} className="circle-mark" onClick={() => onCircleClick?.(c.key)}
                  onPointerEnter={() => onCircleHover?.(c.key)} onPointerLeave={() => onCircleHover?.(null)}>
                  <ellipse cx={c.cx * sx} cy={c.cy * sy} rx={c.r * sx} ry={c.r * sy} fill="none" stroke={c.color}
                    strokeWidth={c.highlighted ? 3 : 2} strokeDasharray={c.highlighted ? undefined : "8 5"}
                    vectorEffect="non-scaling-stroke" />
                  {/* Wide invisible stroke: an easy click target along the circle */}
                  <ellipse cx={c.cx * sx} cy={c.cy * sy} rx={c.r * sx} ry={c.r * sy} fill="none" stroke="transparent"
                    strokeWidth={16} vectorEffect="non-scaling-stroke" />
                </g>
              );
            })}
            {draft && (
              <>
                <rect x={draft.x} y={draft.y} width={draft.w} height={draft.h} fill="none"
                  stroke={draftColor} strokeWidth={2} strokeDasharray="6 4" vectorEffect="non-scaling-stroke" />
                {drawing?.shape === "ellipse" && (
                  <ellipse cx={draft.x + draft.w / 2} cy={draft.y + draft.h / 2} rx={draft.w / 2} ry={draft.h / 2}
                    fill="none" stroke={draftColor} strokeWidth={2} vectorEffect="non-scaling-stroke" />
                )}
              </>
            )}
          </svg>
        )}
        {/* Labels are HTML so they stay a fixed size however the image is scaled */}
        {size && circles.map((c) => (
          <span key={c.key} className="roi-label"
            style={{ background: c.color, left: `${((c.cx - c.r * 0.71) / c.imageSize[0]) * 100}%`,
              top: `${((c.cy - c.r * 0.71) / c.imageSize[1]) * 100}%`, transform: "translate(-100%, -100%)" }}>
            {c.label}
          </span>
        ))}
        {size && rects.map((r) => (
          <span key={r.key} className="roi-label"
            style={{ background: r.color, left: `${((r.cx - r.width / 2) / r.imageSize[0]) * 100}%`,
              top: `${((r.cy - r.height / 2) / r.imageSize[1]) * 100}%`, transform: "translate(-100%, -100%)" }}>
            {r.label}
          </span>
        ))}
        {size && scaled.map((o) => (
          <span key={o.key} className="roi-label"
            style={{ background: o.color, left: `${(o.x / size[0]) * 100}%`, top: `${(o.y / size[1]) * 100}%` }}>
            {o.label}
          </span>
        ))}
      </div>
      {footer && <footer className="stream-footer">{footer}</footer>}
    </section>
  );
}
