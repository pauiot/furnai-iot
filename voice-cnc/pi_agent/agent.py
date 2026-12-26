"""Hetzner sunucusuna outbound WebSocket ile bağlanan Raspberry Pi CNC ajanı."""

from __future__ import annotations

import asyncio
import json
import logging

import websockets
from websockets.exceptions import ConnectionClosed

from pi_agent.cnc_drivers.base import BaseCNCDriver, DriverResult
from pi_agent.cnc_drivers.mock_mach3 import MockMach3Driver
from pi_agent.config import pi_settings
from shared.protocol import (
    CNCAction,
    MSG_CNC_COMMAND,
    MSG_ERROR,
    MSG_WELCOME,
    WS_CLOSE_UNAUTHORIZED,
    build_heartbeat_frame,
    build_hello_frame,
    build_result_frame,
)


logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("pi_agent")


def create_driver(driver_name: str | None = None) -> BaseCNCDriver:
    """Seçili sürücü adaptörünü döndürür (gerçek Mach3 eklendiğinde buraya eklenir)."""
    selected = (driver_name or pi_settings.cnc_driver).strip().lower()
    if selected == "mock_mach3":
        return MockMach3Driver()
    raise ValueError(f"Desteklenmeyen CNC_DRIVER: {selected}")


def execute_cnc_command(driver: BaseCNCDriver, cmd: dict) -> dict:
    """Sunucudan gelen standart cnc_command JSON paketini sürücüde çalıştırır."""
    command_id = str(cmd.get("command_id") or "")
    raw_action = str(cmd.get("action") or "")
    params = cmd.get("parametreler") or {}

    try:
        action = CNCAction(raw_action)
    except ValueError:
        st = driver.get_status()
        return build_result_frame(
            command_id=command_id,
            success=False,
            durum="GECERSIZ_AKSIYON",
            mach3_komutlari=[],
            cnc_yaniti=f"Bilinmeyen aksiyon: {raw_action}",
            onceki_durum=st["durum"],
            sonraki_durum=st["durum"],
            machine=st,
        )

    if action == CNCAction.GET_STATUS:
        st = driver.get_status()
        konum = st["konum"]
        yanit = (
            f"Durum: {st['durum']} | Spindle: {'AÇIK' if st['spindle_acik'] else 'KAPALI'} | "
            f"Konum: X={konum['X']:.1f}, Y={konum['Y']:.1f}, Z={konum['Z']:.1f} mm"
        )
        return build_result_frame(
            command_id=command_id,
            success=True,
            durum="UYGULANDI",
            mach3_komutlari=["STATUS_QUERY"],
            cnc_yaniti=yanit,
            onceki_durum=st["durum"],
            sonraki_durum=st["durum"],
            machine=st,
        )

    if action == CNCAction.RESET_SIMULATOR:
        onceki = driver.get_status()["durum"]
        st = driver.reset_simulator()
        return build_result_frame(
            command_id=command_id,
            success=True,
            durum="UYGULANDI",
            mach3_komutlari=["SIM_RESET"],
            cnc_yaniti="Simülatör başlangıç durumuna sıfırlandı (IDLE, X=0 Y=0 Z=0).",
            onceki_durum=onceki,
            sonraki_durum=st["durum"],
            machine=st,
        )

    res: DriverResult
    if action == CNCAction.START:
        res = driver.start()
    elif action == CNCAction.STOP:
        res = driver.stop()
    elif action == CNCAction.FEED_HOLD:
        res = driver.feed_hold()
    elif action == CNCAction.RESUME:
        res = driver.resume()
    elif action == CNCAction.RAISE_SAFE_Z:
        res = driver.raise_to_safe_z()
    elif action == CNCAction.SPINDLE_ON:
        res = driver.spindle_on_cmd()
    elif action == CNCAction.SPINDLE_OFF:
        res = driver.spindle_off_cmd()
    elif action == CNCAction.GO_TO_ZERO:
        res = driver.go_to_zero()
    elif action == CNCAction.EMERGENCY_STOP:
        res = driver.emergency_stop()
    elif action == CNCAction.RESET_ESTOP:
        res = driver.clear_estop()
    elif action == CNCAction.MOVE_AXIS:
        axis = str(params.get("eksen") or "")
        yon = params.get("yon", "+")
        direction = -1 if str(yon) in {"-", "-1"} else 1
        try:
            distance_mm = float(params.get("mesafe_mm"))
        except (TypeError, ValueError):
            st = driver.get_status()
            return build_result_frame(
                command_id=command_id,
                success=False,
                durum="REDDEDILDI_LIMIT",
                mach3_komutlari=[],
                cnc_yaniti="Geçersiz hareket mesafesi.",
                onceki_durum=st["durum"],
                sonraki_durum=st["durum"],
                machine=st,
            )
        res = driver.move_axis(axis, direction, distance_mm)
    else:
        st = driver.get_status()
        return build_result_frame(
            command_id=command_id,
            success=False,
            durum="GECERSIZ_AKSIYON",
            mach3_komutlari=[],
            cnc_yaniti=f"Desteklenmeyen aksiyon: {raw_action}",
            onceki_durum=st["durum"],
            sonraki_durum=st["durum"],
            machine=st,
        )

    return build_result_frame(
        command_id=command_id,
        success=res.success,
        durum=res.durum,
        mach3_komutlari=res.mach3_komutlari,
        cnc_yaniti=res.cnc_yaniti,
        onceki_durum=res.onceki_durum,
        sonraki_durum=res.sonraki_durum,
        machine=driver.get_status(),
    )


class PiAgent:
    """Sunucuya sürekli bağlı kalan ve gelen CNC komutlarını uygulayan ajan."""

    def __init__(
        self,
        *,
        ws_url: str | None = None,
        device_id: str | None = None,
        device_token: str | None = None,
        driver: BaseCNCDriver | None = None,
        heartbeat_interval_sec: float | None = None,
        reconnect_max_delay_sec: float | None = None,
    ) -> None:
        self.ws_url = ws_url or pi_settings.server_ws_url
        self.device_id = device_id or pi_settings.device_id
        self.device_token = device_token or pi_settings.device_token
        self.driver = driver or create_driver()
        self.heartbeat_interval_sec = (
            pi_settings.heartbeat_interval_sec
            if heartbeat_interval_sec is None
            else heartbeat_interval_sec
        )
        self.reconnect_max_delay_sec = (
            pi_settings.reconnect_max_delay_sec
            if reconnect_max_delay_sec is None
            else reconnect_max_delay_sec
        )
        self._stop_event = asyncio.Event()

    def stop(self) -> None:
        self._stop_event.set()

    async def _heartbeat_loop(self, ws) -> None:
        while not self._stop_event.is_set():
            await asyncio.sleep(self.heartbeat_interval_sec)
            frame = build_heartbeat_frame(self.device_id, self.driver.get_status())
            await ws.send(json.dumps(frame, ensure_ascii=False))

    async def _run_session(self) -> None:
        logger.info("Sunucuya bağlanılıyor: %s (device_id=%s)", self.ws_url, self.device_id)
        async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20) as ws:
            hello = build_hello_frame(self.device_id, self.device_token, self.driver.get_status())
            await ws.send(json.dumps(hello, ensure_ascii=False))

            raw_reply = await ws.recv()
            reply = json.loads(raw_reply)
            if reply.get("type") == MSG_ERROR:
                logger.error("Sunucu kimlik doğrulamayı reddetti: %s", reply.get("detail"))
                raise PermissionError(str(reply.get("detail") or "Yetkisiz cihaz"))
            if reply.get("type") != MSG_WELCOME:
                raise RuntimeError(f"Beklenmeyen sunucu yanıtı: {reply}")

            logger.info("Sunucu bağlantısı kuruldu. Komut bekleniyor...")
            hb_task = asyncio.create_task(self._heartbeat_loop(ws))
            try:
                async for raw_msg in ws:
                    msg = json.loads(raw_msg)
                    if msg.get("type") != MSG_CNC_COMMAND:
                        continue
                    logger.info(
                        "Komut alındı: %s (action=%s, niyet=%s)",
                        msg.get("verilen_komut"),
                        msg.get("action"),
                        msg.get("niyet"),
                    )
                    result = await asyncio.to_thread(execute_cnc_command, self.driver, msg)
                    await ws.send(json.dumps(result, ensure_ascii=False))
                    logger.info(
                        "Sonuç gönderildi: %s -> %s",
                        result["durum"],
                        " | ".join(result["mach3_komutlari"]) or result["cnc_yaniti"],
                    )
            finally:
                hb_task.cancel()
                try:
                    await hb_task
                except (asyncio.CancelledError, ConnectionClosed):
                    pass

    async def run_forever(self) -> None:
        delay = 1.0
        while not self._stop_event.is_set():
            try:
                await self._run_session()
                delay = 1.0
            except ConnectionClosed as exc:
                if exc.code == WS_CLOSE_UNAUTHORIZED:
                    logger.error(
                        "DEVICE_TOKEN uyuşmuyor (4001). server/.env ve pi_agent/.env kontrol edin."
                    )
                    return
                logger.warning("Bağlantı kapandı (%s). %.0f sn sonra tekrar denenecek...", exc.code, delay)
            except PermissionError:
                return
            except Exception as exc:
                logger.warning("Bağlantı hatası: %s. %.0f sn sonra tekrar denenecek...", exc, delay)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            delay = min(self.reconnect_max_delay_sec, delay * 2.0)


async def run_agent() -> None:
    agent = PiAgent()
    await agent.run_forever()


if __name__ == "__main__":
    try:
        asyncio.run(run_agent())
    except KeyboardInterrupt:
        logger.info("Raspberry Pi ajanı durduruldu.")
