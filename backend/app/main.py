"""FastAPI entry point."""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import camera, config, stream, volume
from app.config import CONFIG_PATH, load_config
from app.services.capture import CaptureService
from app.volume.service import VolumeService

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load_config()
    logger.info("Loaded config from %s (camera type=%s, model=%s)",
                CONFIG_PATH, cfg.camera.type, cfg.camera.model)
    app.state.capture = CaptureService(cfg)
    app.state.capture.start()
    app.state.volume = VolumeService(app.state.capture)
    yield
    app.state.capture.stop()


# Docs live under /api so they are reachable through the frontend proxy
app = FastAPI(title="Volume Vision", version="0.1.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(camera.router)
app.include_router(config.router)
app.include_router(stream.router)
app.include_router(volume.router)


@app.get("/api/health")
async def health():
    return {"status": "ok", "camera": app.state.capture.status()["state"]}
