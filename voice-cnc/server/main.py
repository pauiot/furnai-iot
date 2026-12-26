"""Hetzner CNC Sesli Kontrol Sunucusu (Self-Hosted faster-whisper + Pi WebSocket Hub)."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from server.config import settings
from server.intent_engine import IntentDecision, IntentEngine
from server.logger_json import CommandLogger
from server.pi_hub import PiHub, PiOfflineError, PiTimeoutError
from server.stt_whisper import STTError, WhisperSTT
from shared.protocol import (
    CNCAction,
    MSG_COMMAND_RESULT,
    MSG_ERROR,
    MSG_HEARTBEAT,
    MSG_HELLO,
    WS_CLOSE_UNAUTHORIZED,
    build_command_frame,
    build_welcome_frame,
    now_iso,
)


logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("cnc_server")

whisper_stt = WhisperSTT()
intent_engine = IntentEngine()
pi_hub = PiHub()
command_logger = CommandLogger(log_path=settings.log_file_path)


def _preload_whisper_background() -> None:
    try:
        logger.info("Whisper modeli önyükleniyor: %s (%s/%s)", settings.whisper_model_size, settings.whisper_device, settings.whisper_compute_type)
        whisper_stt._load_model()
        logger.info("Whisper modeli hazır.")
    except Exception as exc:
        logger.warning("Whisper önyükleme başarısız: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.whisper_preload and whisper_stt.is_available():
        threading.Thread(target=_preload_whisper_background, daemon=True).start()
    yield


app = FastAPI(
    title="CNC Türkçe Sesli Kontrol — Hetzner Sunucusu",
    version="2.0.0",
    lifespan=lifespan,
)


class TextCommandRequest(BaseModel):
    text: str = Field(..., min_length=0, max_length=500)
    stt_confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    stt_kaynagi: str = Field(default="metin_test", max_length=64)
    source_device: str = Field(default="operator-web", max_length=64)


class SimpleActionRequest(BaseModel):
    source_device: str = Field(default="operator-web", max_length=64)


def require_operator(request: Request) -> None:
    """OPERATOR_PIN tanımlıysa tüm /api/* yönetim ve komut uçlarını korur."""
    expected = settings.operator_pin.strip()
    if not expected:
        return

    provided = (request.headers.get("x-operator-pin") or "").strip()
    if not provided:
        auth_header = (request.headers.get("authorization") or "").strip()
        if auth_header.lower().startswith("bearer "):
            provided = auth_header[7:].strip()
    if not provided:
        provided = (request.query_params.get("pin") or "").strip()

    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=401,
            detail="Operatör şifresi (OPERATOR_PIN) gerekli veya hatalı.",
        )


def _new_command_id() -> str:
    return f"cmd-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"


async def _execute_decision(
    decision: IntentDecision,
    *,
    source_device: str,
    stt_kaynagi: str,
) -> dict:
    pi_status = pi_hub.get_status()
    cached_machine = pi_status["machine"]
    cached_state = (cached_machine or {}).get("durum")
    command_id = _new_command_id()
    timestamp = now_iso()

    if not decision.should_dispatch_to_pi or decision.action is None:
        record = command_logger.append(
            {
                "id": command_id,
                "timestamp": timestamp,
                "source_device": source_device,
                "pi_device_id": pi_status["device_id"],
                "stt_kaynagi": stt_kaynagi,
                "verilen_komut": decision.verilen_komut,
                "anlasilan_komut": decision.anlasilan_komut,
                "niyet": decision.niyet,
                "parametreler": decision.parametreler,
                "anlama_orani": decision.anlama_orani,
                "durum": decision.local_durum or "ANLASILAMADI",
                "gonderilen_cikti": {
                    "hedef": "ARAYUZ_SORUSU" if decision.soru else "YOK",
                    "action": None,
                    "mach3_komutlari": [],
                    "cnc_yaniti": decision.cnc_yaniti,
                    "soru": decision.soru,
                },
                "cnc_durumu": {
                    "onceki": cached_state,
                    "sonraki": cached_state,
                    "spindle_acik": (cached_machine or {}).get("spindle_acik"),
                    "konum": (cached_machine or {}).get("konum"),
                },
            }
        )
        return {
            "record": record,
            "pi": pi_hub.get_status(),
            "machine": pi_hub.get_status()["machine"],
            "pending": intent_engine.get_pending_status(),
        }

    packet = build_command_frame(
        command_id=command_id,
        action=decision.action,
        anlasilan_komut=decision.anlasilan_komut or decision.action.value,
        niyet=decision.niyet or decision.action.value,
        parametreler=decision.parametreler,
        verilen_komut=decision.verilen_komut,
        anlama_orani=decision.anlama_orani,
        timestamp=timestamp,
    )

    try:
        result = await pi_hub.dispatch_command(packet, timeout_sec=settings.pi_command_timeout_sec)
        res_machine = result.get("machine") or {}
        record = command_logger.append(
            {
                "id": command_id,
                "timestamp": timestamp,
                "source_device": source_device,
                "pi_device_id": pi_hub.get_status()["device_id"] or pi_status["device_id"],
                "stt_kaynagi": stt_kaynagi,
                "verilen_komut": decision.verilen_komut,
                "anlasilan_komut": decision.anlasilan_komut,
                "niyet": decision.niyet,
                "parametreler": decision.parametreler,
                "anlama_orani": decision.anlama_orani,
                "durum": result.get("durum", "UYGULANDI"),
                "gonderilen_cikti": {
                    "hedef": f"RASPBERRY_PI:{pi_status['device_id'] or 'bilinmiyor'}",
                    "action": decision.action.value,
                    "mach3_komutlari": result.get("mach3_komutlari", []),
                    "cnc_yaniti": result.get("cnc_yaniti"),
                    "soru": None,
                },
                "cnc_durumu": {
                    "onceki": result.get("onceki_durum"),
                    "sonraki": result.get("sonraki_durum"),
                    "spindle_acik": res_machine.get("spindle_acik"),
                    "konum": res_machine.get("konum"),
                },
            }
        )
    except (PiOfflineError, PiTimeoutError) as exc:
        durum_code = "PI_CEVRIMDISI" if isinstance(exc, PiOfflineError) else "PI_ZAMAN_ASIMI"
        record = command_logger.append(
            {
                "id": command_id,
                "timestamp": timestamp,
                "source_device": source_device,
                "pi_device_id": pi_status["device_id"],
                "stt_kaynagi": stt_kaynagi,
                "verilen_komut": decision.verilen_komut,
                "anlasilan_komut": decision.anlasilan_komut,
                "niyet": decision.niyet,
                "parametreler": decision.parametreler,
                "anlama_orani": decision.anlama_orani,
                "durum": durum_code,
                "gonderilen_cikti": {
                    "hedef": "RASPBERRY_PI",
                    "action": decision.action.value,
                    "mach3_komutlari": [],
                    "cnc_yaniti": str(exc),
                    "soru": None,
                },
                "cnc_durumu": {
                    "onceki": cached_state,
                    "sonraki": cached_state,
                    "spindle_acik": (cached_machine or {}).get("spindle_acik"),
                    "konum": (cached_machine or {}).get("konum"),
                },
            }
        )

    latest_pi = pi_hub.get_status()
    return {
        "record": record,
        "pi": latest_pi,
        "machine": latest_pi["machine"],
        "pending": intent_engine.get_pending_status(),
    }


@app.get("/")
async def serve_index() -> FileResponse:
    index_path = settings.base_dir / "static" / "index.html"
    return FileResponse(
        index_path,
        media_type="text/html; charset=utf-8",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        },
    )


@app.get("/api/auth/info")
async def get_auth_info() -> dict:
    return {"pin_required": bool(settings.operator_pin.strip())}


@app.get("/api/health")
async def get_health() -> dict:
    return {
        "status": "ok",
        "pi_connected": pi_hub.get_status()["bagli"],
        "whisper": whisper_stt.get_info(),
    }


@app.get("/api/status", dependencies=[Depends(require_operator)])
async def get_status() -> dict:
    pi_status = pi_hub.get_status()
    return {
        "pi": pi_status,
        "machine": pi_status["machine"],
        "pending": intent_engine.get_pending_status(),
        "stt": whisper_stt.get_info(),
        "ayarlar": {
            "pending_timeout_sn": settings.pending_question_timeout_sec,
            "guven_esigi": settings.confidence_execute_threshold,
            "durdur_guven_esigi": settings.confidence_stop_threshold,
            "pi_timeout_sn": settings.pi_command_timeout_sec,
        },
    }


@app.websocket("/ws/pi")
async def websocket_pi_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    registered = False
    try:
        raw_hello = await asyncio.wait_for(websocket.receive_json(), timeout=10.0)
        if raw_hello.get("type") != MSG_HELLO:
            await websocket.send_json({"type": MSG_ERROR, "detail": "İlk mesaj 'hello' olmalıdır."})
            await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
            return

        token = str(raw_hello.get("token") or "")
        if not hmac.compare_digest(token, settings.device_token):
            await websocket.send_json({"type": MSG_ERROR, "detail": "DEVICE_TOKEN geçersiz."})
            await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
            return

        device_id = str(raw_hello.get("device_id") or "pi-cnc-01")
        initial_machine = raw_hello.get("machine")
        await pi_hub.register(device_id, websocket, initial_machine)
        registered = True
        await websocket.send_json(build_welcome_frame(device_id))

        while True:
            msg = await websocket.receive_json()
            msg_type = msg.get("type")
            if msg_type == MSG_HEARTBEAT:
                await pi_hub.update_machine_status(msg.get("machine"))
            elif msg_type == MSG_COMMAND_RESULT:
                await pi_hub.handle_command_result(msg)
    except WebSocketDisconnect:
        pass
    except asyncio.TimeoutError:
        try:
            await websocket.close(code=WS_CLOSE_UNAUTHORIZED)
        except Exception:
            pass
    except Exception as exc:
        logger.warning("Pi WebSocket oturum hatası: %s", exc)
    finally:
        if registered:
            await pi_hub.unregister(websocket)


@app.post("/api/command", dependencies=[Depends(require_operator)])
async def post_command(req: TextCommandRequest) -> dict:
    decision = intent_engine.analyze(
        req.text,
        stt_confidence=req.stt_confidence,
        machine_status=pi_hub.get_status()["machine"],
    )
    return await _execute_decision(
        decision,
        source_device=req.source_device,
        stt_kaynagi=req.stt_kaynagi,
    )


@app.post("/api/voice-audio", dependencies=[Depends(require_operator)])
async def post_voice_audio(
    file: UploadFile = File(...),
    source_device: str = Form("operator-web"),
) -> dict:
    wav_bytes = await file.read()
    if not wav_bytes or len(wav_bytes) < 64:
        raise HTTPException(status_code=400, detail="Ses kaydı boş veya çok kısa.")

    try:
        stt_res = await asyncio.to_thread(whisper_stt.transcribe, wav_bytes)
    except STTError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    decision = intent_engine.analyze(
        stt_res.text,
        stt_confidence=stt_res.confidence,
        machine_status=pi_hub.get_status()["machine"],
    )
    res = await _execute_decision(
        decision,
        source_device=source_device,
        stt_kaynagi=stt_res.backend,
    )
    res["stt_duration_ms"] = stt_res.duration_ms
    return res


@app.post("/api/emergency-stop", dependencies=[Depends(require_operator)])
async def post_emergency_stop(req: SimpleActionRequest | None = None) -> dict:
    source_device = req.source_device if req else "operator-web"
    intent_engine.clear_pending()
    decision = IntentDecision(
        verilen_komut="[ACİL DURDURMA BUTONU]",
        anlasilan_komut="ACIL_DURDUR",
        niyet="ACIL_DURDUR",
        parametreler={},
        anlama_orani={"stt_skoru": 1.0, "niyet_skoru": 1.0, "genel_oran": 1.0},
        should_dispatch_to_pi=True,
        action=CNCAction.EMERGENCY_STOP,
    )
    return await _execute_decision(decision, source_device=source_device, stt_kaynagi="acil_buton")


@app.post("/api/reset-estop", dependencies=[Depends(require_operator)])
async def post_reset_estop(req: SimpleActionRequest | None = None) -> dict:
    source_device = req.source_device if req else "operator-web"
    decision = IntentDecision(
        verilen_komut="[E-STOP RESET KALDIR]",
        anlasilan_komut="ESTOP_RESET",
        niyet="ESTOP_RESET",
        parametreler={},
        anlama_orani={"stt_skoru": 1.0, "niyet_skoru": 1.0, "genel_oran": 1.0},
        should_dispatch_to_pi=True,
        action=CNCAction.RESET_ESTOP,
    )
    return await _execute_decision(decision, source_device=source_device, stt_kaynagi="arayuz_buton")


@app.post("/api/simulator/reset", dependencies=[Depends(require_operator)])
async def post_simulator_reset(req: SimpleActionRequest | None = None) -> dict:
    source_device = req.source_device if req else "operator-web"
    intent_engine.clear_pending()
    decision = IntentDecision(
        verilen_komut="[SİMÜLATÖRÜ SIFIRLA]",
        anlasilan_komut="SIM_RESET",
        niyet="SIM_RESET",
        parametreler={},
        anlama_orani={"stt_skoru": 1.0, "niyet_skoru": 1.0, "genel_oran": 1.0},
        should_dispatch_to_pi=True,
        action=CNCAction.RESET_SIMULATOR,
    )
    return await _execute_decision(decision, source_device=source_device, stt_kaynagi="arayuz_buton")


@app.get("/api/logs", dependencies=[Depends(require_operator)])
async def get_logs(limit: int = Query(default=50, ge=1, le=500)) -> dict:
    return {"logs": command_logger.read_recent(limit=limit)}


@app.get("/api/logs/export", dependencies=[Depends(require_operator)])
async def export_logs() -> Response:
    records = command_logger.read_all()
    pretty = json.dumps(records, ensure_ascii=False, indent=2)
    return Response(
        content=pretty.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="cnc_voice_logs.json"'},
    )


@app.delete("/api/logs", dependencies=[Depends(require_operator)])
async def delete_logs() -> dict:
    command_logger.clear()
    return {"ok": True, "logs": []}


if __name__ == "__main__":
    uvicorn.run("server.main:app", host=settings.host, port=settings.port, reload=False)
