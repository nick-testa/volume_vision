"""Read and write config.yaml."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from app.config import AppConfig, load_config, save_config

router = APIRouter(prefix="/api/config", tags=["config"])


@router.get("")
async def get_config() -> AppConfig:
    return load_config()


@router.put("")
async def put_config(request: Request, config: AppConfig) -> AppConfig:
    """Save the config. Reopens the camera if camera settings changed."""
    svc = request.app.state.capture
    save_config(config)
    current = svc.config
    if config.active_camera != current.active_camera or config.camera != current.camera:
        await asyncio.to_thread(svc.restart, config)
    else:
        svc.update_display(config.display)
    return config
