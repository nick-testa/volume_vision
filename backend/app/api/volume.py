"""Calibration (bowl ROI, tare scan, settings) and volume endpoints."""
from __future__ import annotations

import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.volume.calibration import Calibration, PanRect, RimCircle, Roi, VolumeSettings
from app.volume.service import CalibrationError, VolumeService

router = APIRouter(prefix="/api", tags=["volume"])


def _volume(request: Request) -> VolumeService:
    return request.app.state.volume


class BowlRimRequest(BaseModel):
    rim: RimCircle
    margin_mm: float = Field(10.0, ge=0, le=50, description="How far outside the rim the ROI goes")


class BowlPanRequest(BaseModel):
    pan: PanRect
    margin_mm: float = Field(10.0, ge=0, le=50, description="How far outside the rim the ROI goes")


class FramesRequest(BaseModel):
    frames: int = Field(30, ge=1, le=300, description="Frames to median-combine")


class DetectRequest(FramesRequest):
    frames: int = Field(5, ge=1, le=300, description="Frames to median-combine")
    shape: Literal["circle", "rectangle"] = Field("circle", description="Round bowl or rectangular pan")


@router.get("/calibration")
async def get_calibration(request: Request) -> Calibration:
    return _volume(request).calibration


@router.put("/calibration/bowl-roi")
async def put_bowl_roi(request: Request, roi: Optional[Roi] = Body(None)) -> Calibration:
    """Set the bowl ROI (JSON ``null`` clears it). ``shape: "ellipse"`` (default):
    a rectangle enclosing a round bowl's rim, summed over its inscribed ellipse.
    ``shape: "rect"``: a rectangular pan, summed over the whole rectangle
    (turned ``angle_deg`` about its centre)."""
    return _volume(request).set_bowl_roi(roi)


@router.put("/calibration/bowl-rim")
async def put_bowl_rim(request: Request, body: BowlRimRequest) -> Calibration:
    """Use a detected rim (from detect-bowl) as the bowl: ROI = rim + margin.
    Also enables interior/rim depth-coverage reporting."""
    return _volume(request).set_bowl_rim(body.rim, body.margin_mm)


@router.put("/calibration/bowl-pan")
async def put_bowl_pan(request: Request, body: BowlPanRequest) -> Calibration:
    """Use a detected pan (from detect-bowl with shape=rectangle): ROI = rim
    rectangle + margin. Also enables interior/rim depth-coverage reporting."""
    return _volume(request).set_bowl_pan(body.pan, body.margin_mm)


@router.put("/calibration/settings")
async def put_settings(request: Request, settings: VolumeSettings) -> Calibration:
    return _volume(request).set_settings(settings)


@router.post("/calibration/detect-bowl")
async def detect_bowl(request: Request, params: DetectRequest = Body(DetectRequest())):
    """Find bowl rims (outer edge, depth-image pixels), most bowl-like first:
    circles for ``shape: "circle"``, rotated rectangles for ``shape: "rectangle"``.
    Pick one and PUT it to bowl-rim / bowl-pan with a margin."""
    try:
        return await asyncio.to_thread(_volume(request).detect_bowl, params.frames, params.shape)
    except CalibrationError as e:
        raise HTTPException(409, str(e))


@router.post("/calibration/reference")
async def scan_reference(request: Request, params: FramesRequest = Body(FramesRequest())) -> Calibration:
    """Tare (zero): the per-pixel median of several frames of what is in view now (the empty
    bowl or pan, or one with contents) is saved as the reference that volume is measured from."""
    svc = _volume(request)
    try:
        await asyncio.to_thread(svc.scan_reference, params.frames)
    except CalibrationError as e:
        raise HTTPException(409, str(e))
    return svc.calibration


@router.delete("/calibration/reference")
async def delete_reference(request: Request) -> Calibration:
    return _volume(request).clear_reference()


@router.get("/volume")
async def live_volume(request: Request):
    """Latest live volume (rolling median). Also sent as ``volume`` in every WebSocket frame."""
    return await asyncio.to_thread(_volume(request).compute)


@router.post("/volume/depth-quality")
async def depth_quality(request: Request, params: FramesRequest = Body(FramesRequest(frames=15))):
    """Depth noise on a flat surface in the middle of the ROI (Intel's plane-fit
    RMS and subpixel error, frame-to-frame noise, fill rate)."""
    try:
        return await asyncio.to_thread(_volume(request).depth_quality, params.frames)
    except CalibrationError as e:
        raise HTTPException(409, str(e))


@router.post("/volume/measure")
async def measure(request: Request, params: FramesRequest = Body(FramesRequest())):
    """Measure from the per-pixel median of several frames. This is the reading to record."""
    try:
        return await asyncio.to_thread(_volume(request).measure, params.frames)
    except CalibrationError as e:
        raise HTTPException(409, str(e))


@router.get("/volume/difference-map.jpg")
async def difference_map(request: Request, range_m: float = Query(0.08, gt=0, le=1)):
    """Height of the current surface above the tare scan, colorized over 0..range_m."""
    try:
        data = await asyncio.to_thread(_volume(request).difference_map_jpeg, range_m)
    except CalibrationError as e:
        raise HTTPException(409, str(e))
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
