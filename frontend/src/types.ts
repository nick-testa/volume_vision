export type StreamName = "color" | "depth" | "infrared";

export interface ActiveStream {
  name: StreamName;
  width: number;
  height: number;
  fps: number;
  format: string;
}

export interface DeviceInfo {
  name: string;
  serial_number: string | null;
  model: string;
  firmware_version: string | null;
  product_id: string | null;
  usb_type: string | null;
  depth_scale?: number;
  profile_notes?: string;
  /** Depth options actually applied (RealSense). */
  depth_settings?: {
    visual_preset?: string | null; depth_units_m?: number | null; laser_power_mw?: number | null;
    disparity_shift?: number | null; auto_exposure?: boolean | null; exposure_us?: number | null; gain?: number | null;
  };
  /** Distance between the stereo imagers, as the camera reports it. */
  stereo_baseline_mm?: number | null;
}

export type CameraState = "stopped" | "connecting" | "streaming" | "waiting_for_device" | "error";

export interface CameraStatus {
  state: CameraState;
  error: string | null;
  camera_type: string;
  /** Active camera setup (key of AppConfig.cameras). */
  camera_name: string;
  fps: number;
  frames_captured: number;
  uptime_s: number | null;
  device: DeviceInfo | null;
  streams: ActiveStream[];
  default_depth_range_m: [number, number] | null;
  /** Actual exposure and gain of the latest frame (frame metadata), when reported. */
  exposure?: { exposure_us: number; gain: number | null } | null;
}

/** Result of POST /api/volume/depth-quality: depth noise on a flat surface in the middle of the ROI. */
export interface DepthQuality {
  frames: number;
  pixels: number;
  distance_mm: number | null;
  fill_rate: number;
  /** Per-frame RMS distance from the best-fit plane (Intel's depth noise measure). */
  plane_rms_mm: number | null;
  /** Median per-pixel standard deviation across the frames. */
  temporal_noise_mm: number | null;
  /** plane_rms as stereo matching error: < 0.1 healthy, > ~0.2 suggests recalibrating. */
  subpixel: number | null;
  /** RMS a healthy camera gives at this distance (subpixel 0.08). */
  expected_rms_mm: number | null;
  baseline_mm: number | null;
  exposure_us: number | null;
  gain: number | null;
  filters: CameraConfig["depth_filters"];
  visual_preset: string | null;
}

export interface DepthStats {
  valid_fraction: number;
  min_m: number | null;
  max_m: number | null;
  center_m: number | null;
}

export interface FrameMessage {
  type: "frame";
  frame_number: number;
  timestamp: number;
  images: Partial<Record<StreamName, string>>;
  sizes: Partial<Record<StreamName, [number, number]>>;
  depth_aligned_to_color: boolean;
  depth_range_m: [number, number];
  depth_colormap: string;
  depth_stats: DepthStats | null;
  volume?: LiveVolume;
}

export interface StreamConfig {
  enabled: boolean;
  width: number | null;
  height: number | null;
  fps: number | null;
}

export interface DepthFilters {
  spatial: boolean;
  temporal: boolean;
  hole_filling: boolean;
  /** Edge-preserving smoothing in OpenCV; unlike `spatial` it doesn't slow the live volume. */
  smoothing: boolean;
  smoothing_radius_px: number; // 1–4
  smoothing_edge_mm: number; // 1–20: depth steps much larger than this stay sharp
}

export interface CameraConfig {
  type: string;
  model: string;
  serial_number: string | null;
  orientation: 0 | 90 | 180 | 270;
  align_depth_to_color: boolean;
  visual_preset: string | null;
  /** Size of one depth step (0.0001 = 0.1 mm); null = device default. */
  depth_units_m: number | null;
  laser_power_mw: number | null;
  /** D400 advanced-mode disparity shift (lets the camera see closer). */
  disparity_shift: number | null;
  warmup_frames: number;
  /** type "mock" only: which synthetic scene to render. */
  mock_scene: "bowl" | "pan";
  reconnect_interval_s: number;
  streams: Record<StreamName, StreamConfig>;
  depth_filters: DepthFilters;
  /** Stereo exposure; null leaves the device's setting. exposure_us and gain apply with auto off. */
  auto_exposure?: boolean | null;
  exposure_us?: number | null;
  gain?: number | null;
}

export interface DisplayConfig {
  jpeg_quality: number;
  max_fps: number;
  depth_colormap: string;
  depth_min_m: number | null;
  depth_max_m: number | null;
}

export interface AppConfig {
  /** Key of `cameras` that is opened. Each setup has its own volume calibration. */
  active_camera: string;
  cameras: Record<string, CameraConfig>;
  display: DisplayConfig;
}

export interface ModelProfile {
  depth_range_m: [number, number];
  notes: string;
  has_projector: boolean;
  /** Settings for a new camera setup of this model. */
  recommended: CameraConfig;
}

export interface Profiles {
  camera_types: string[];
  colormaps: string[];
  models: Record<string, ModelProfile>;
  mock_recommended: CameraConfig;
}

export interface DepthReading {
  x: number;
  y: number;
  depth_m: number | null;
  point_m: [number, number, number] | null;
}

export type RoiShape = "ellipse" | "rect";

export interface Roi {
  x: number;
  y: number;
  width: number;
  height: number;
  image_width: number;
  image_height: number;
  /** ellipse: round bowl, summed over the inscribed ellipse. rect: pan, summed over the whole
   * rectangle, turned `angle_deg` about its centre (from +x towards +y). Default ellipse. */
  shape?: RoiShape;
  angle_deg?: number;
}

/** Which detector "Detect bowl" runs. */
export type BowlShape = "circle" | "rectangle";

/** A detected bowl rim: outer edge of the rim, in depth-image pixels. */
export interface RimCandidate {
  cx: number;
  cy: number;
  radius_px: number;
  diameter_mm: number | null;
  /** How far the rim stands above its surroundings. */
  rim_step_mm: number | null;
  /** Image scale at the rim's depth, for converting a margin in mm to pixels. */
  px_per_mm: number | null;
  sources: ("depth" | "color")[];
}

/** A detected rectangular pan: outer edge of the rim, in depth-image pixels. */
export interface PanCandidate {
  cx: number;
  cy: number;
  width_px: number;
  height_px: number;
  /** Rotation of the width axis, from +x towards +y. */
  angle_deg: number;
  width_mm: number | null;
  height_mm: number | null;
  rim_step_mm: number | null;
  /** How far the middle lies below the rim (a hollow pan, not a solid box). */
  inside_depth_mm: number | null;
  px_per_mm: number | null;
  /** rim: outer edge of the rim, standing above the table. walls: inner edge of the rim,
   * found by following the walls up from the floor (a pan filling the view). */
  kind: "rim" | "walls";
  /** The outline runs past the image edge (part of the pan is out of view). */
  clipped: boolean;
}

export type DetectResult =
  | { image_width: number; image_height: number; shape: "circle"; candidates: RimCandidate[] }
  | { image_width: number; image_height: number; shape: "rectangle"; candidates: PanCandidate[] };

/** Outer edge of a pan's rim, as stored when a detected pan is used. */
export interface PanRect {
  cx: number;
  cy: number;
  width_px: number;
  height_px: number;
  angle_deg: number;
  px_per_mm: number | null;
  image_width: number;
  image_height: number;
}

/** Outer edge of the bowl rim, as stored when a detected rim is used. */
export interface RimCircle {
  cx: number;
  cy: number;
  radius_px: number;
  px_per_mm: number | null;
  image_width: number;
  image_height: number;
}

/** Metadata of the tare (zero) depth scan. */
export interface ReferenceScan {
  frames: number;
  captured_at: string;
  image_width: number;
  image_height: number;
  fx: number;
  fy: number;
  ppx: number;
  ppy: number;
  orientation: number;
  aligned_to_color: boolean;
  camera_serial: string | null;
  bowl_roi: Roi | null;
  bowl_valid_fraction: number | null;
  /** Share of the ROI with no depth in the scan, filled in from around it (holes enclosed by depth). */
  bowl_filled_fraction?: number | null;
  /** Tilt of the tare surface relative to the camera (degrees), and the image direction it
   * gets farther towards (0 = right, 90 = down). Informational: volume is exact at any tilt. */
  surface_tilt_deg?: number | null;
  surface_tilt_toward_deg?: number | null;
  bowl_median_depth_m: number | null;
  visual_preset: string | null;
}

export type VolumeModel = "cone" | "column";

export interface VolumeSettings {
  drift_correction: boolean;
  fill_holes: boolean;
  scale_factor: number;
  /** cone: along each line of sight (exact for food in the bowl). column: straight down
   * beneath each visible point (exact for steep objects on a flat surface, reads food low). */
  volume_model: VolumeModel;
  /** Where filled holes take their depth: 0 = mean of neighbours, 1 = deepest neighbour. */
  fill_deep_bias: number;
  /** Seconds of frames in the live rolling median (not used by Measure). */
  live_smoothing_s: number;
  /** The live window restarts when a frame differs from its median by more than this
   * (or 10% of the median, if larger). */
  live_jump_ml: number;
}

export interface Calibration {
  /** Bowl region; see Roi.shape for what is summed. */
  bowl_roi: Roi | null;
  /** Set when the ROI came from a detected round rim (enables rim coverage). */
  bowl_rim: RimCircle | null;
  /** Set when the ROI came from a detected pan (enables rim coverage). */
  bowl_pan: PanRect | null;
  reference: ReferenceScan | null;
  settings: VolumeSettings;
}

export type VolumeState = "ok" | "no_roi" | "not_calibrated" | "no_data" | "invalid_calibration";

/** Fields shared by the live reading and a measurement. */
interface VolumeDiagnostics {
  n_pixels?: number;
  /** Fraction of bowl pixels with depth, before hole filling. */
  valid_fraction?: number;
  /** Median depth change on the table/rim around the bowl (mm, + = farther). */
  offset_mm?: number | null;
  /** Fraction of the area around the bowl that changed by > 5 mm. */
  ring_changed_fraction?: number | null;
  /** P99 height above the tare, along the camera axis. */
  max_height_mm?: number;
  warnings: string[];
}

/** Live volume (rolling median of the last few frames). */
export interface LiveVolume extends VolumeDiagnostics {
  state: VolumeState;
  message: string | null;
  volume_ml: number | null;
  frame_number: number | null;
  timestamp: number;
  frame_volume_ml?: number;
  spread_ml?: number | null;
  /** Frames in the rolling median. */
  window?: number;
  /** Time spanned by those frames, and the configured smoothing time (s). */
  window_s?: number;
  smoothing_s?: number;
  roi?: Roi;
  /** Fraction of pixels with depth in the current frame (rim is null for a hand-drawn ROI). */
  coverage: { interior: number | null; rim: number | null } | null;
}

/** Result of POST /api/volume/measure. */
export interface Measurement extends VolumeDiagnostics {
  volume_ml: number;
  raw_volume_ml: number;
  scale_factor: number;
  /** The settings the reading was taken with. */
  volume_model: VolumeModel;
  fill_deep_bias: number | null;
  frame_std_ml: number;
  frames: number;
  measured_at: string;
}
