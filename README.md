# Volume Vision

Measures the volume (ml) of a solid in a bowl with an Intel RealSense depth camera looking straight down. A Python (FastAPI + pyrealsense2) backend streams color and depth to a React frontend. Built from the Hopper Fill Level app. Tuned for a D415 or D405 and a 32 oz bowl (about 30–900 ml of contents), and works with any RealSense depth camera. Several cameras can be configured side by side, each with its own settings and calibration, and switched from the UI.

## Quick start

```bash
make up          # docker compose up -d --build
```

- UI: http://localhost:8081
- API docs: http://localhost:8081/api/docs (the backend is also on http://localhost:8011)

The ports differ from the Hopper app, so both stacks can be installed side by side. Only one of them can hold the camera at a time.

Other commands: `make logs`, `make ps`, `make down`, `make restart`, `make shell`, `make devices`, `make camera-restart`, `make dev` (live reload), `make test` (backend unit tests). Ports can be changed in `.env` (see `.env.example`).

Append `podman` to any target to use Podman instead of Docker, for example `make up podman`, `make logs podman` or `make down podman`. `ENGINE=podman make up` does the same. See [Podman](#podman).

> A RealSense camera can only be opened by **one process at a time**. If the UI shows "Device or resource busy", stop whatever else is using the camera (another container, `realsense-viewer`, …).

## Pages

Use the ☰ menu (top left) to switch pages.

### Camera (`/camera`)

- **Color / Depth / Infrared** views. Depth is colored over a *fixed* range (near = warm), so a color always means the same distance.
- **Measure**: click the color or depth image to drop points. Depth (median of a 5×5 patch) and the camera-frame 3D point update live.
- **Display**: depth range, colormap, JPEG quality, stream fps. These apply live, and "Save as default" writes them to config.
- **Camera**: the **camera setup** (D415, D405, …; **+** adds one with the model's recommended settings), then its type, model, device (serial), orientation, per-stream resolution/fps, filters. *Edge-preserving smoothing* is a bilateral filter in OpenCV (radius 1–4 px, default 3; edge threshold default 4 mm, so depth steps well above it stay sharp, and holes stay holes). It does the RealSense *spatial* filter's job (about 1 mm of noise down to about 0.3 mm) in about 2 ms per frame. Unlike *spatial*, it doesn't stop the backend from computing the live volume while it runs (spatial cut live readings to about one a second at 1280×720), so use it instead of spatial. "Apply & save" writes `config/config.yaml` and reopens the camera. When a setup other than the running one is selected, the button reads "Switch & save" and opens that camera instead.
- **Snapshot** links download full-quality PNGs (`depth` is a 16-bit PNG in millimetres).

### Calibration (`/calibration`)

1. **Bowl position.** First choose the **container type**: **Bowl** for a round bowl, **Hotel pan** for a hotel pan or any rectangular pan or tray (see [Rectangular pans](#rectangular-pans)). Mark a spot for the bowl (tape corners or a traced outline) so it goes back within about 3 mm each time. Mount the camera looking straight down: a D415 about 48 cm above the table (at 1280×720 with `disparity_shift: 30` it measures from ~35 cm), a D405 about 25–32 cm above it (see [D405 notes](#d405-notes)). With the empty bowl on its mark, click **Detect bowl**. Candidate rim circles appear on the image and in a list, most bowl-like first, with their diameter and how high the rim stands above the table. Click the circle on the outer edge of the rim (or **Use** in the list). The ROI is then set to that circle plus the **margin** (10 mm by default). Alternatively, choose **Draw bowl ROI** and drag a rectangle by hand, about 1 cm outside the rim. The volume is summed over the **ellipse** inscribed in the ROI. The corners outside the ellipse (table and rim) are used to check for depth drift and a moved bowl.
   **Depth quality.** Switches the High Accuracy depth preset on or off (off by default) on the live camera, and shows how much of the bowl interior and the rim currently has depth, so the two settings can be compared. High Accuracy discards depth the camera is unsure of. On a plain waxed bowl it left most of the steep wall without depth, and beans lying against the wall were then not counted. The empty-bowl scan records its preset, and a warning appears if measurements use a different one. Rim coverage needs the ROI to come from **Detect bowl**.
   **Exposure** (same card) sets the stereo exposure live and saves it: auto, or a fixed exposure and gain. The actual exposure of the latest frame is shown (frame metadata). Following Intel's tuning guide, keep gain at 16 (lowest) and raise exposure, or add light. **Measure depth noise** runs the guide's flat-target test on the middle of the ROI (point it at the empty pan floor, nothing moving): each pixel's frame-to-frame noise, the plane-fit RMS and the same as stereo **subpixel** error (`RMS = z² · subpixel / (fx · baseline)`). A healthy camera on a well-textured target gives under 0.1; over about 0.2 on such a target, run On-Chip Calibration in the RealSense Viewer. The numbers include the enabled depth filters. Measured on the D405 over the 9°-tilted steel pan at about 36 cm (raw, filters off): auto exposure (15.6 ms) with the Default preset gave 1.19 mm frame-to-frame noise and subpixel 0.15 (no recalibration needed). A fixed 33 ms exposure cut that by about 15%, and the High Accuracy preset with the filters on brought it to 0.40 mm, at the cost of about 5% more holes. The D405's noise comes in blotches wider than the smoothing filter's radius, so smoothing helps less than with fine-grained noise.
2. **Tare (zero).** Let the camera warm up for about 20 minutes first, because depth drifts while it warms. With the bowl or pan on its mark and nothing moving in view, click **Tare (zero)**. The backend takes the per-pixel median of 30 frames and saves it as the reference surface that volume is measured from. Tare the empty container to measure everything in it, or tare with contents already in it to measure only what is added next: tare, dispense, **Measure**, tare again. The live volume then reads close to 0 ml, and the **Height above tare** view shows everything in the 0 mm color. Tare again whenever the camera, its mount, the resolution or the container changes.
   Holes in the tare that valid depth surrounds (glare spots on steel, for example) are filled in: small ones from their neighbours, larger ones from a plane fitted to the depth around them. Otherwise a pixel with no tare depth is left out of the sum, and material landing on a glare spot would never count. Holes touching the image edge stay out, such as the D405's blind band down the left side (about `fx × 18 mm / distance` px wide, 42 px at 28 cm), which never has depth. The tare panel shows how much was filled in, and the **surface tilt** relative to the camera (from the middle of the ROI: the pan floor when tared empty), with the side that is farther away. Tilt needs no correction: each pixel counts the volume along its own line of sight between the tare and the current surface, which is exact at any angle between camera and pan. The D405 has no motion sensor, so the tilt is relative to the camera, not to gravity. Far-depth rejection uses a single cutoff (the deeper of the table and the floor's 90th percentile, plus 2 cm). On a 9° pan it rejected only reflections of the room in the steel walls, but beyond about 15° the far end of the floor could fall past it. A steep tilt also matters physically: material slides toward the low wall, and the view only reaches the bottom 15–18 mm of the walls. The stored scan stays raw, and the filling is used only while *Fill missing depth* is on.
3. **Settings.**
   - *Correct depth drift* (on by default): subtracts the median depth change of the table and rim around the bowl.
   - *Fill missing depth* (on by default): fills small holes in each frame from neighbouring pixels, and enclosed holes in the tare (see above). With it off, holes in a frame count as unchanged, and holes in the tare are left out.
   - *Scale factor* (default 1): multiplies every volume.
   - *Live smoothing* (default 1 s): the live reading is the median of the frames from this long. Longer is steadier and slower to follow changes. It does not affect **Measure**. How many frames that is depends on how fast the backend computes: the RealSense spatial filter holds Python's GIL, and at 1280×720 with it on, live volumes come about once a second instead of about 12 per second. Use *edge-preserving smoothing* (Camera page) instead of the spatial filter.
   - *Restart smoothing on a change of* (default 15 ml): a frame that differs from the live median by more than this (or 10% of it, if larger) restarts the smoothing, so a real addition shows at once. Raise it if the reading keeps restarting without anything changing.
   - *Known-volume check*: put a known amount of material in the bowl, enter it and click **Check**. It shows the error and the scale factor that would remove it. Check a small and a large amount. If both need the same factor, the error is a true scale error and applying the factor fixes it. If not, the error is an offset (placement or drift), and a factor won't fix it.

Calibration is kept **per camera setup**: the ROI and scan metadata in `config/calibration.<setup>.yaml` (e.g. `calibration.D405.yaml`), and the reference depth image in `config/reference_depth.<setup>.npz`. Switching cameras loads that camera's own bowl ROI and scan, and switching back restores the other. The files are separate from `config.yaml` and gitignored. (The single `calibration.yaml`/`reference_depth.npz` of earlier versions is renamed on first start to the setup whose serial number took the scan.) Delete them to reset. The scan is reported as invalid, and must be redone, if the depth resolution, orientation, "align depth to color", the camera (serial) or its intrinsics change.

### Volume (`/volume`)

- **Live volume**: median of the frames from the last *Live smoothing* seconds (1 s by default), restarted whenever the reading jumps. It is marked *Settling…* until it steadies. Alongside it are the diagnostics and any warnings: bowl pixels without depth, depth drift, and the area around the bowl changing.
- **Height above tare**: the current depth relative to the tare, 0–80 mm. It is useful for spotting spills on the rim, a moved bowl (a crescent at one edge) or hands in view.
- **Measure**: median-combines 30 frames (adjustable) and computes the volume. This is the value to record. The last result stays on screen with its frame-to-frame spread and a **Copy** button. Nothing is logged.

Detection works on the median of 5 depth frames. Hough circle detection runs on a contrast-stretched depth image, and on the color image when depth is aligned to color. Each candidate is then refined from depth alone. In 64 directions around the circle, the app finds where depth jumps from rim level to table level, fits a circle to those edge points (rejecting outliers such as a utensil across the rim), and measures the size of the jump. Candidates with less than 5 mm of jump are dropped, so a circle traced on the table is never offered as the bowl.

## How the volume is computed

Each depth pixel is a thin cone from the camera. The volume of that cone between the empty-bowl surface (depth `z0`) and the current surface (`z1`) is exactly `(z0³ − z1³) / (3·fx·fy)`, where `fx, fy` are the focal lengths in pixels. The ray angle cancels out (derivation in `backend/app/volume/geometry.py`). Summing over the pixels inside the bowl ellipse gives the volume between the two surfaces. This needs no plane fit and doesn't depend on camera tilt. Because the empty bowl is subtracted pixel by pixel, the bowl's shape drops out entirely.

What this does and doesn't account for:

- **It measures what the camera sees.** It assumes the material fills everything below its visible surface. That holds for rice, cereal, powders and chopped food. Hollow or overhanging items read high, and material hidden behind the rim is not counted, so keep the camera straight down over the bowl.
- **Placement.** With the ROI about 1 cm outside the rim, shifting the bowl costs less than 1 ml at 3 mm, about 10 ml at 5 mm and about 85 ml at 1 cm (simulated). The "around bowl changed" diagnostic warns above 2%.
- **Depth offset.** A 1 mm error across the ~17 cm bowl opening is about 20 ml, which matters at the 30 ml end. Warming up the camera, drift correction and the 30-frame median address this. Validate the small end with the known-volume check.
- **Surfaces.** Glossy, transparent or very dark bowls and materials give poor depth. A matte bowl works best. Water is not measurable (it is transparent to the IR projector).

### Rectangular pans

Choose **Hotel pan** at the top of the position card, then click **Detect pan**. Everything standing more than 5 mm above the table is outlined in depth, and a rectangle is fitted to each outline. It can be turned at any angle, so the pan doesn't need to line up with the camera. Candidates are listed with their size, rim height and rotation. Hollow ones (the inside lower than the rim) come first, so a keyboard or a box is listed after the pan and marked "solid". Pick the rectangle on the outer edge of the rim; the ROI is that rectangle plus the margin.

- The volume is summed over the whole rectangle, rounded corners included (the table there cancels against the empty scan). A band around it, about 6% of its shorter side wide, is the drift ring, so leave a few centimetres of clear table around the pan.
- From outside, the pan must be fully in view; one cut off by the image edge is not offered this way. A flat tray needs a rim of at least 5 mm.
- **A pan that fills the view** (e.g. a full-size hotel pan with the camera close, so no table shows): click **Use whole view** to measure the whole image. That's the simplest choice when the floor fills nearly everything, as in a calibration station with the camera ~27 cm above the floor of a full-size pan. It also switches drift correction off, since nothing around the pan is in view. Only what lies inside the camera's view is counted: at 28 cm the view covers about 55 × 31 cm at floor level, but only the bottom 15–18 mm of the walls. **Detect pan** also finds such a pan from inside. The empty pan's floor is fitted as a plane from the middle of the image. The region joined to the floor is then grown in 5 mm height steps: it climbs the walls steadily, and the wall top is where it stops growing (rims out of view) or would spill over a visible rim onto what lies beyond. The rectangle fitted there is the **inner edge of the rim**, listed as "walls" with the wall height, and marked "runs past the view" when it is cut by the image edge. Only the part in view is measured, so material must land within the view. The floor must be empty and fill the middle of the image. A cut-off outline is shaped mostly by the image edges, so a slight turn of the pan reads as 0°. Following the walls works on a tilted pan too: the floor plane is fitted at any angle, and heights are measured from it. A tilted pan whose far end lines up with the table beyond is no problem, because the region is grown with almost no morphological closing, so it can't bridge the rim where the far end is seen edge-on. `backend/tests/` checks detection and then volume on a camera tilted ±9° and 15° (within 0.3% of the exact fill). A pan tilted on a table usually defeats the rim method (its rim isn't a constant height above the table), so it is found by its walls.
- With the ROI running past the image there is no drift ring, so drift correction can't run, and a warning says so; turn it off in Settings. Far-depth rejection then uses the pan floor (the 90th percentile of the empty scan inside the ROI) as the deepest real surface.
- A hand-drawn rectangle (**Draw bowl ROI** with Rectangle selected) is not rotated. Use **Detect pan** for a turned pan.
- Everything else (the empty scan, settings, the known-volume check) works the same as for a bowl. `backend/tests/` checks pans against exact frustum volumes (flat and turned, off-centre, 50–1600 ml).

The mock camera (`type: mock` in a camera setup) renders a 32 oz bowl (or, with `mock_scene: pan`, a 23 × 18 cm pan turned 8°) that fills to 700 ml and empties on a 40 s cycle, with noise and holes. The true fill is printed on the color image, so the whole workflow can be tried without hardware. `backend/tests/` checks the formula against exact spherical-cap volumes (30–900 ml, tilt, noise, holes, drift, moved bowl) and runs the service end to end.

## Switching cameras

Everything is set in `config/config.yaml`, which is mounted into the container. It holds one named **camera setup** per camera, and `active_camera` says which one is opened:

```yaml
active_camera: D415
cameras:
  D415:
    type: realsense      # or "mock" for synthetic frames (no hardware)
    model: D415          # auto | D415 | D435 | D435i | D455 | D405
    serial_number: '806312060317'  # null → first connected camera of that model
    disparity_shift: 30
    laser_power_mw: 360
    ...
  D405:
    type: realsense
    model: D405
    disparity_shift: 0
    laser_power_mw: null
    ...
```

- Switch from the Camera page (pick the setup, **Switch & save**), with `make use-camera c=D405`, or with `PUT /api/camera/active {"name": "D405"}`. The camera is reopened and that setup's calibration is loaded. Only one camera is open at a time, so both can stay plugged in.
- A config with a single top-level `camera:` section (earlier versions) still loads. It becomes one setup named after its model, and the next save writes the new layout.
- `model: auto` opens the first RealSense it finds. A model name opens the first connected camera of that model. `serial_number` wins over `model`. `GET /api/camera/devices` (or `make devices`) lists what's connected.
- Depth sensor options, applied after `visual_preset`: `depth_units_m` (0.0001 = 0.1 mm steps), `laser_power_mw` (clamped to the device maximum) and `disparity_shift` (D400 advanced mode; lowers the closest measurable distance, which the D415 needs at 1280×720 with the camera under ~50 cm). The values actually applied appear as `device.depth_settings` in `GET /api/camera/status`.
- Stream sizes left as `null` use the model's defaults. A mode the device doesn't support falls back to the closest one it does (the logs show a warning).
- After editing the file by hand, run `make camera-restart` or click **Restart camera**. The container does not need restarting, and cameras can be hot-swapped because the backend reconnects on its own.

### D405 notes

- **No IR projector.** It is a passive stereo camera, so `laser_power_mw` is ignored and depth relies on surface texture. Beans, rice and the cardboard bowl are fine. A plain, glossy surface may leave holes, so check the **Depth quality** coverage on the Calibration page.
- **Keep `disparity_shift: 0`.** The D405 already sees from about 7 cm. Any shift lowers its *maximum* range instead (30 would end it at about 40 cm, below the table).
- **Noise is mostly physics.** Depth noise is `z² · subpixel / (fx · baseline)`. With its 18 mm baseline, the D405 at 36 cm gives about 0.9 mm per pixel even when healthy; a D415 (55 mm baseline, narrower view) would give about 0.2 mm at the same distance, but at 1280×720 it would need `disparity_shift` ≈ 125 to see from 20 cm (MaxZ ≈ 40 cm).
- **Mount it closer than the D415.** Its baseline is 18 mm against the D415's 55 mm, so at the same distance its depth noise is about 4× higher (noise grows with distance²). At 25–32 cm it roughly matches a D415 at 48 cm, and its wide field of view (87°) still shows the whole bowl, larger in the image than before. Intel quotes 7–50 cm as its best range.
- **Color comes from the depth sensor.** Color and depth share a viewpoint and must run at the same fps; if a color mode can't run alongside depth, color falls back to the depth mode.
- **More of the table is in view**, so **Detect bowl** may list other circles (cables, plates) first. Pick the one with the bowl's diameter and rim height.
- Rescan the empty bowl after switching or moving the camera. A scan from the other camera is rejected (different serial).

To add a model, add a `RealSenseProfile` to `backend/app/camera/profiles.py` (USB product ID, default modes, useful depth range). Unknown models still work with generic defaults.

To add a non-RealSense camera, implement `CameraInterface` (`backend/app/camera/base.py`) and register it in `CAMERA_REGISTRY` (`backend/app/camera/factory.py`).

## API

| Endpoint | |
|---|---|
| `WS /ws/stream` | `frame` messages (base64 JPEGs + depth stats) and `status` messages (~1 Hz) |
| `GET /api/camera/status` | state (`streaming`, `waiting_for_device`, `error`, …), device, active streams, fps |
| `GET /api/camera/devices` | connected cameras |
| `GET /api/camera/profiles` | known models (with recommended settings for a new setup), camera types, colormaps |
| `GET /api/camera/intrinsics` | per-stream intrinsics (after rotation; depth = color when aligned) |
| `GET /api/camera/depth?x=&y=` | depth + 3D point at a pixel |
| `GET /api/camera/snapshot/{color,depth,depth_colorized,infrared}` | PNG |
| `PUT /api/camera/visual-preset` | `{preset}`: switch the depth preset live (`?persist=false` to not save it) |
| `PUT /api/camera/active` | `{name}`: switch to another camera setup (saves `active_camera`, reopens the camera, loads its calibration) |
| `POST /api/camera/restart` | re-read config and reopen the camera |
| `GET/PUT /api/camera/display` | live display settings (`?persist=true` saves) |
| `GET/PUT /api/config` | whole config (PUT reopens the camera if camera settings changed) |
| `GET /api/calibration` | ROI, tare scan metadata, settings |
| `PUT /api/calibration/bowl-roi` | set the bowl ROI (`null` clears it); `shape: "ellipse"` (default) or `"rect"`, with `angle_deg` |
| `POST /api/calibration/detect-bowl` | `{frames, shape}` (default 5, `"circle"`). Circles: centre, outer-rim radius (px), diameter, rim height, px per mm. `shape: "rectangle"`: pans, with centre, width/height (px and mm), rotation, rim height, depth of the inside |
| `PUT /api/calibration/bowl-rim` | use a detected round rim: `{rim, margin_mm}`, sets the ROI and enables rim coverage |
| `PUT /api/calibration/bowl-pan` | use a detected pan: `{pan, margin_mm}`, sets a rectangular (rotated) ROI and enables rim coverage |
| `PUT /api/calibration/settings` | `{drift_correction, fill_holes, scale_factor}` |
| `POST /api/calibration/reference` | scan the empty bowl (`{frames}`, default 30) |
| `DELETE /api/calibration/reference` | clear the tare |
| `GET /api/volume` | live volume + diagnostics (also sent as `volume` in every WebSocket frame) |
| `POST /api/volume/measure` | measure from the median of `{frames}` (default 30) frames |
| `GET /api/volume/difference-map.jpg?range_m=` | height above the tare, colorized |

## Podman

The same Dockerfiles and Compose files are used with both engines. `make <target> podman` runs `podman compose` and layers `docker-compose.podman.yml` on top of the usual files.

Requirements:

- Podman 4 or newer, and a compose provider for `podman compose`: `podman-compose` or `docker-compose`. To call `podman-compose` directly, use `PODMAN_COMPOSE=podman-compose make up podman`.
- **Camera access (rootless Podman).** A rootless container can only open devices your user can open on the host.
  - Install the librealsense udev rules ([`99-realsense-libusb.rules`](https://github.com/IntelRealSense/librealsense/blob/master/config/99-realsense-libusb.rules)) into `/etc/udev/rules.d/`, then run `sudo udevadm control --reload && sudo udevadm trigger`.
  - Make sure your user is in the groups that own the camera's device nodes (e.g. `video`, `plugdev`). Check with `ls -l /dev/video*`.
  - `docker-compose.podman.yml` passes those groups into the container (`group_add: keep-groups`, which needs the `crun` runtime).
  - Alternatively, run rootful: `sudo make up podman`.
- **Start on boot.** For `restart: unless-stopped` to take effect after a reboot, enable `podman-restart.service`: `systemctl --user enable podman-restart.service` for rootless, or the system unit for rootful.

Base images are fully qualified (`docker.io/library/...`), so Podman never has to resolve short names. The healthcheck lives in `docker-compose.yml`, not the Dockerfile, because Podman's default OCI image format drops Dockerfile `HEALTHCHECK`s. Bind mounts use `:z` for SELinux hosts (Fedora/RHEL); this is a no-op on other hosts.

## Local development without Docker

```bash
# backend (needs a camera, or a camera setup with type: mock)
cd backend && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
uvicorn app.main:app --reload --port 8011

# frontend (proxies /api and /ws to localhost:8011; override with BACKEND_URL)
cd frontend && npm install && npm run dev   # http://localhost:5173
```

## Layout

```
backend/app/
  camera/      base.py (CameraInterface, FrameSet), realsense.py, mock.py, scene.py (synthetic bowl),
               profiles.py (per-model defaults), factory.py (registry), orientation.py
  services/    capture.py (capture thread, reconnect, shared latest frame), encoding.py
  volume/      geometry.py (cone-volume formula, hole filling), detect.py (rim circle and pan rectangle detection),
               calibration.py (model + YAML/npz),
               service.py (tare scan, live volume, measure, difference map)
  api/         camera.py, config.py, volume.py, stream.py (WebSocket)
  config.py    pydantic config model, loaded from CONFIG_PATH
backend/tests/ test_volume.py (geometry vs. exact volumes), test_detect.py, test_service.py (make test)
frontend/src/  App.tsx (routes), pages/{Camera,Calibration,Volume}Page.tsx,
               context/StreamContext.tsx (one shared WebSocket), components/*
config/        config.yaml, calibration.<setup>.yaml, reference_depth.<setup>.npz (mounted into the backend container)
```
