"""Camera REST endpoints."""
from __future__ import annotations

import asyncio
from typing import Literal, Optional

import cv2
import numpy as np
from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import Response

from app.camera.factory import CAMERA_REGISTRY, list_devices
from app.camera.profiles import PROFILES, recommended_camera_config
from app.config import DisplayConfig, load_config, save_config
from app.services.capture import CaptureService
from app.services.encoding import COLORMAPS, colorize_depth, median_depth

router = APIRouter(prefix="/api/camera", tags=["camera"])


def _service(request: Request) -> CaptureService:
    return request.app.state.capture


@router.put("/visual-preset")
async def put_visual_preset(request: Request, preset: Optional[str] = Body(None, embed=True),
                            persist: bool = True):
    """Switch the depth preset (e.g. "High Accuracy", "Default") without
    reopening the camera, and save it to config unless ``persist=false``."""
    try:
        applied = await asyncio.to_thread(_service(request).set_visual_preset, preset, persist)
    except NotImplementedError as e:
        raise HTTPException(409, str(e))
    return {"visual_preset": preset, "applied": applied}


@router.put("/exposure")
async def put_exposure(request: Request, auto_exposure: Optional[bool] = Body(None),
                       exposure_us: Optional[float] = Body(None, ge=1, le=200000),
                       gain: Optional[float] = Body(None, ge=0, le=512), persist: bool = True):
    """Set the stereo exposure live: ``auto_exposure`` true/false (null leaves the
    device's), and with it false, ``exposure_us`` and ``gain``. Saved to config
    unless ``persist=false``."""
    try:
        applied = await asyncio.to_thread(_service(request).set_exposure, auto_exposure, exposure_us, gain, persist)
    except NotImplementedError as e:
        raise HTTPException(409, str(e))
    return {"applied": applied}


@router.put("/active")
async def put_active(request: Request, name: str = Body(..., embed=True)):
    """Switch to another camera setup from config.yaml (``cameras:``), save it
    as the active one and reopen the camera. Each setup keeps its own volume
    calibration."""
    config = load_config()
    if name not in config.cameras:
        raise HTTPException(404, f"No camera setup {name!r}; setups: {sorted(config.cameras)}")
    config = config.model_copy(update={"active_camera": name})
    save_config(config)
    await asyncio.to_thread(_service(request).restart, config)
    return {"active_camera": name, "camera": config.camera}


@router.get("/status")
async def status(request: Request):
    return _service(request).status()


@router.get("/devices")
async def devices(request: Request):
    """Cameras currently connected (of the configured camera type)."""
    camera_type = _service(request).config.camera.type
    try:
        return await asyncio.to_thread(list_devices, camera_type)
    except Exception as e:
        raise HTTPException(500, f"Device query failed: {e}")


@router.get("/profiles")
async def profiles():
    """Known camera models and their defaults, plus available camera types."""
    return {
        "camera_types": sorted(CAMERA_REGISTRY),
        "colormaps": sorted(COLORMAPS),
        "models": {
            name: {
                "product_ids": list(p.product_ids),
                "color": vars(p.color),
                "depth": vars(p.depth),
                "infrared": vars(p.infrared),
                "depth_range_m": list(p.depth_range_m),
                "notes": p.notes,
                "has_projector": p.has_projector,
                # settings for a new camera setup of this model
                "recommended": recommended_camera_config(name).model_dump(),
            }
            for name, p in PROFILES.items()
        },
        "mock_recommended": recommended_camera_config("mock").model_dump(),
    }


@router.get("/intrinsics")
async def intrinsics(request: Request):
    return _service(request).intrinsics()


@router.get("/depth")
async def depth_at(request: Request, x: int = Query(..., ge=0), y: int = Query(..., ge=0),
                   radius: int = Query(2, ge=0, le=20)):
    """Depth (median of a small patch) and 3D point at pixel (x, y) of the depth image."""
    svc = _service(request)
    frames = svc.latest()
    if frames is None or frames.depth is None:
        raise HTTPException(503, "No depth frame available")
    h, w = frames.depth.shape
    if x >= w or y >= h:
        raise HTTPException(400, f"Pixel out of range for {w}x{h} depth image")
    z = median_depth(frames.depth, x, y, radius)
    point = None
    intr = svc.intrinsics().get("depth")
    if z is not None and intr:
        point = [(x - intr["ppx"]) / intr["fx"] * z, (y - intr["ppy"]) / intr["fy"] * z, z]
    return {"x": x, "y": y, "depth_m": z, "point_m": point, "frame_number": frames.frame_number}


@router.get("/snapshot/{stream}")
async def snapshot(request: Request,
                   stream: Literal["color", "depth", "depth_colorized", "infrared"]):
    """Latest frame as a PNG. ``depth`` is 16-bit PNG in millimetres."""
    svc = _service(request)
    frames = svc.latest()
    if frames is None:
        raise HTTPException(503, "No frame available")
    source = frames.depth if stream.startswith("depth") else getattr(frames, stream)
    if source is None:
        raise HTTPException(404, f"{stream} stream not enabled")
    if stream == "depth":
        image = np.clip(source * 1000.0, 0, 65535).astype(np.uint16)
    elif stream == "depth_colorized":
        image = colorize_depth(source, *svc.depth_range(), svc.config.display.depth_colormap)
    else:
        image = source
    ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise HTTPException(500, "PNG encode failed")
    return Response(buf.tobytes(), media_type="image/png", headers={
        "Content-Disposition": f'inline; filename="{stream}_{frames.frame_number}.png"'})


@router.post("/restart")
async def restart(request: Request):
    """Re-read config.yaml and reopen the camera."""
    svc = _service(request)
    config = load_config()
    await asyncio.to_thread(svc.restart, config)
    return {"status": "restarting"}


@router.get("/display")
async def get_display(request: Request):
    return _service(request).config.display


@router.put("/display")
async def put_display(request: Request, display: DisplayConfig, persist: bool = False):
    """Change display settings (depth range/colormap/quality) live."""
    svc = _service(request)
    svc.update_display(display)
    if persist:
        config = load_config()
        config.display = display
        save_config(config)
    return display
