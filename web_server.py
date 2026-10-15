"""FastAPI application for the ResHub web UI (``python main.py --ui web``)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

import settings_manager
from color_scheme import COLOR_ROLES, EDITABLE_CHANNELS, HEX_PATTERN, resolve_palette
from protocol_Reshub import DEVICE_PROFILES, MAX_CHANNELS, profile_summary
from web_service import AcquisitionService, ClientLogHandler, ServiceError

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
WS_POLICY_VIOLATION = 1008
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


# ── request models ───────────────────────────────────────────────
class BoardPref(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sample_rate_hz: Optional[float] = Field(default=None, ge=0.1, le=2000)
    channels: Optional[List[int]] = Field(default=None, max_length=MAX_CHANNELS)

    @field_validator("channels")
    @classmethod
    def _channels_in_range(cls, value):
        if value is not None and any(not 0 <= c < MAX_CHANNELS for c in value):
            raise ValueError(f"channels must be within 0..{MAX_CHANNELS - 1}")
        return value


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: Optional[str] = None
    baudrate: Optional[int] = None
    sample_rate_hz: Optional[float] = Field(default=None, ge=0.1, le=2000)
    window_seconds: Optional[float] = Field(default=None, ge=1, le=3600)
    palette_visible: Optional[bool] = None
    colors: Optional[Dict[str, str]] = None
    channel_colors: Optional[List[Optional[str]]] = Field(default=None, max_length=EDITABLE_CHANNELS)
    board_prefs: Optional[Dict[str, BoardPref]] = None

    @field_validator("model")
    @classmethod
    def _known_model(cls, value):
        if value is not None and value not in DEVICE_PROFILES:
            raise ValueError(f"unknown board: {value}")
        return value

    @field_validator("baudrate")
    @classmethod
    def _known_baud(cls, value):
        if value is not None and value not in settings_manager.BAUD_RATES:
            raise ValueError(f"baudrate must be one of {settings_manager.BAUD_RATES}")
        return value

    @field_validator("colors")
    @classmethod
    def _valid_colors(cls, value):
        for role, color in (value or {}).items():
            if role not in COLOR_ROLES or not HEX_PATTERN.fullmatch(color):
                raise ValueError(f"invalid colour entry: {role}")
        return {role: color.upper() for role, color in (value or {}).items()} if value is not None else None

    @field_validator("channel_colors")
    @classmethod
    def _valid_channel_colors(cls, value):
        for color in value or []:
            if color is not None and not HEX_PATTERN.fullmatch(color):
                raise ValueError("invalid channel colour")
        return [c.upper() if c else None for c in value] if value is not None else None

    @field_validator("board_prefs")
    @classmethod
    def _known_boards(cls, value):
        for model in value or {}:
            if model not in DEVICE_PROFILES:
                raise ValueError(f"unknown board: {model}")
        return value


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    port: str = Field(min_length=1, max_length=128)
    baudrate: int = 115200


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    sample_rate_hz: float = Field(gt=0, le=2000)
    channels: List[int] = Field(min_length=1, max_length=MAX_CHANNELS)


# ── same-origin guard ────────────────────────────────────────────
# The server has no authentication. Without this check any web page the user
# has open could drive the instrument through localhost (cross-site requests
# and cross-site WebSockets). Browsers always send Origin on those requests;
# scripts such as curl do not, so they keep working.
def is_same_origin(headers) -> bool:
    origin = headers.get("origin")
    if origin is None:
        return True
    return urlparse(origin).netloc == headers.get("host")


def require_same_origin(request: Request) -> None:
    if not is_same_origin(request.headers):
        raise HTTPException(status_code=403, detail="cross-origin request rejected")


def _raise_http(error: ServiceError) -> None:
    raise HTTPException(status_code=error.status, detail=error.message)


def create_app(demo: bool = False, settings_path: Optional[Path] = None) -> FastAPI:
    service = AcquisitionService(demo=demo)

    def load() -> dict:
        return settings_manager.load_settings(settings_path)

    def palette(settings: dict) -> dict:
        return resolve_palette(settings["colors"], settings["channel_colors"], MAX_CHANNELS)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await service.start_background()
        handler = ClientLogHandler(service.post_message)
        handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%H:%M:%S"))
        logging.getLogger().addHandler(handler)
        try:
            yield
        finally:
            logging.getLogger().removeHandler(handler)
            await service.shutdown()

    app = FastAPI(title="ResHub Web", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/boards")
    async def boards():
        return {
            "boards": [profile_summary(profile) for profile in DEVICE_PROFILES.values()],
            "max_channels": MAX_CHANNELS,
            "demo": demo,
        }

    @app.get("/api/settings")
    async def get_settings():
        return load()

    @app.post("/api/settings", dependencies=[Depends(require_same_origin)])
    async def post_settings(patch: SettingsPatch):
        data = patch.model_dump(exclude_unset=True)
        current = load()
        for key in ("model", "baudrate", "sample_rate_hz", "window_seconds", "palette_visible"):
            if data.get(key) is not None:
                current[key] = data[key]
        if data.get("colors") is not None:
            current["colors"].update(data["colors"])
        if data.get("channel_colors") is not None:
            current["channel_colors"] = data["channel_colors"]
        for model, pref in (data.get("board_prefs") or {}).items():
            current["board_prefs"].setdefault(model, {}).update(
                {key: value for key, value in pref.items() if value is not None}
            )
        try:
            settings_manager.save_settings(current, settings_path)
        except OSError:
            raise HTTPException(status_code=500, detail="could not save settings")
        saved = load()
        return {"status": "ok", "settings": saved, "palette": palette(saved)}

    @app.get("/api/palette")
    async def get_palette():
        return palette(load())

    @app.post("/api/palette/reset", dependencies=[Depends(require_same_origin)])
    async def reset_palette():
        current = load()
        current["colors"], current["channel_colors"] = {}, []
        try:
            settings_manager.save_settings(current, settings_path)
        except OSError:
            raise HTTPException(status_code=500, detail="could not save settings")
        return palette(load())

    @app.get("/api/ports")
    async def ports():
        return {"ports": await service.list_ports()}

    @app.get("/api/state")
    async def state():
        return service.state_message()

    @app.post("/api/connect", dependencies=[Depends(require_same_origin)])
    async def connect(request: ConnectRequest):
        try:
            model = await service.connect(request.port, request.baudrate)
        except ServiceError as error:
            _raise_http(error)
        return {"connected": True, "model": model if model in DEVICE_PROFILES else None, "detected": model}

    @app.post("/api/disconnect", dependencies=[Depends(require_same_origin)])
    async def disconnect():
        await service.disconnect()
        return {"connected": False}

    @app.post("/api/start", dependencies=[Depends(require_same_origin)])
    async def start(request: StartRequest):
        try:
            await service.start(request.model, request.sample_rate_hz, request.channels)
        except ServiceError as error:
            _raise_http(error)
        return {"running": True}

    @app.post("/api/stop", dependencies=[Depends(require_same_origin)])
    async def stop():
        await service.stop()
        return {"running": False}

    @app.websocket("/ws")
    async def stream(websocket: WebSocket):
        if not is_same_origin(websocket.headers):
            await websocket.close(code=WS_POLICY_VIOLATION)
            return
        await websocket.accept()
        queue = service.add_client()

        async def pump() -> None:
            try:
                while True:
                    await websocket.send_json(await queue.get())
            except Exception:
                return  # client went away; the receive loop below ends too

        sender = asyncio.create_task(pump())
        try:
            while True:
                await websocket.receive_text()   # content is ignored; this detects disconnects
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender
            service.remove_client(queue)

    return app
