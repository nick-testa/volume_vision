"""WebSocket stream of camera frames.

Server → client messages:
- ``{"type": "frame", "frame_number", "timestamp", "images": {color|depth|infrared: <base64 jpeg>},
  "sizes", "depth_range_m", "depth_colormap", "depth_stats", ...}``
  plus ``"volume"`` (same payload as ``GET /api/volume``)
- ``{"type": "status", ...}`` — same payload as ``GET /api/camera/status``, about once a second

Client → server messages:
- ``{"type": "ping"}`` → ``{"type": "pong"}``
"""
from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.services.capture import CaptureService
from app.volume.service import VolumeService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws/stream")
async def stream(websocket: WebSocket):
    await websocket.accept()
    svc: CaptureService = websocket.app.state.capture
    volume: VolumeService = websocket.app.state.volume
    logger.info("Stream client connected: %s", websocket.client)

    async def receive():
        while True:
            msg = await websocket.receive_json()
            if msg.get("type") == "ping":
                await websocket.send_json({"type": "pong"})

    async def send():
        last_frame = None
        last_sent = last_status = 0.0
        while True:
            now = time.monotonic()
            if now - last_status > 1.0:
                await websocket.send_json({"type": "status", **svc.status()})
                last_status = now
            # Poll cheaply for a new frame; only send at most max_fps
            latest = svc.latest()
            if (latest is not None and latest.frame_number != last_frame
                    and now - last_sent >= 1 / svc.config.display.max_fps):
                # Encoding is CPU-bound; keep it off the event loop
                encoded = await asyncio.to_thread(svc.encoded_latest)
                if encoded is not None:
                    result = await asyncio.to_thread(volume.compute)
                    await websocket.send_json({**encoded.message, "volume": result})
                    last_frame, last_sent = encoded.frame_number, now
            await asyncio.sleep(0.005)

    tasks = [asyncio.create_task(receive()), asyncio.create_task(send())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        # Surface unexpected errors (a normal disconnect is not one)
        for t in tasks:
            if t.done() and not t.cancelled() and t.exception() and \
                    not isinstance(t.exception(), (WebSocketDisconnect, RuntimeError)):
                logger.warning("Stream client error: %r", t.exception())
        logger.info("Stream client disconnected: %s", websocket.client)
