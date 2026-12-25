"""MQTT → TimescaleDB ingest.

* Kalıcı oturum (sabit istemci kimliği): ingest kapalıyken broker mesajları biriktirir. İkinci kopya açılırsa her kopyaya
  ayrı MQTT_CLIENT_ID verilir; paylaşılan abonelik ($share/ingest/...) yükü böler.
* Cihaz kimliği konudan alınır; broker ACL'i cihazın yalnız kendi konusuna yazmasına izin verdiği için bu kimlik
  sertifikayla doğrulanmıştır. Müşteri/makine eşlemesi `devices` tablosundan gelir — cihaz kendi müşterisini söyleyemez.
* Tekrarlar (cihaz, epoch, seq) ile ayıklanır (QoS1 en az bir kez teslim eder).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import ssl
import time
from datetime import datetime, timezone

import aiomqtt
import asyncpg

from logjson import setup

log = logging.getLogger("ingest")
PREFIX = os.environ.get("TOPIC_PREFIX", "furnai/v1")

TELEMETRY_COLUMNS = (
    "state", "tool", "line", "gcode_sha256", "spindle_rpm", "spindle_power_kw", "spindle_power_kw_max",
    "spindle_current_a", "spindle_torque_nm", "spindle_load_pct", "meter_power_w", "meter_power_w_max", "meter_pf",
    "meter_energy_kwh", "feed_prog", "feed_actual", "feed_override", "vfd_temp_c", "temp_spindle_c", "temp_cabinet_c",
    "temp_ambient_c", "dc_bus_v", "vib_rms_g", "vib_vrms_mm_s", "vib_hf_g", "vib_1x_g",
)
# Geçici: bağlantı koptu, sunucu açılıyor/kapanıyor. Kalıcı veri hataları (tip, kısıt) buraya girmez.
DB_UNAVAILABLE = (OSError, asyncpg.InterfaceError, asyncpg.PostgresConnectionError, asyncpg.CannotConnectNowError,
                  asyncpg.AdminShutdownError, asyncpg.CrashShutdownError)
INT_COLUMNS = {"tool", "line"}
SEGMENT_COLUMNS = (
    "line_from", "line_to", "cut_s", "air_s", "path_mm", "energy_j", "net_energy_j", "mean_net_power_w", "power_max_w",
    "sce_j_per_mm", "expected_s", "time_ratio", "tool_type", "tool_diameter_mm", "material", "thickness_mm", "depth_mm",
    "spindle_rpm", "feed_prog", "feed_actual", "feed_override", "vib_rms_g", "vib_vrms_mm_s", "vib_1x_g", "vib_hf_g",
    "temp_spindle_max_c",
)


def ts(value: float) -> datetime:
    return datetime.fromtimestamp(float(value), tz=timezone.utc)


def num(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def segment_value(body: dict, column: str):
    value = body.get(column)
    if column in ("tool_type", "material"):
        return value
    if column in ("line_from", "line_to"):
        return int(value) if isinstance(value, (int, float)) else None
    return num(value)


class Registry:
    def __init__(self, pool: asyncpg.Pool):
        self.pool, self.cache = pool, {}

    async def machine(self, device_id: str) -> str | None:
        hit = self.cache.get(device_id)
        if hit and time.monotonic() - hit[1] < 60:
            return hit[0]
        row = await self.pool.fetchrow("SELECT machine_id FROM devices WHERE id = $1 AND status = 'active'", device_id)
        machine = row["machine_id"] if row else None
        self.cache[device_id] = (machine, time.monotonic())
        return machine


class Ingest:
    def __init__(self, pool: asyncpg.Pool):
        self.pool, self.registry = pool, Registry(pool)
        self.idle_saved: dict[str, float] = {}

    async def store(self, device_id: str, kind: str, body: dict) -> None:
        """Veritabanı yeniden başlarken mesajı düşürmez: bağlantı gelene kadar aynı mesajı yeniden dener."""
        wait = 1
        while True:
            try:
                return await self.handle(device_id, kind, body)
            except ValueError:          # asyncpg'de istemci tarafı veri hatası hem InterfaceError hem ValueError'dır
                raise
            except DB_UNAVAILABLE as error:
                log.warning("Veritabanı yok, bekleniyor", extra={"error": str(error), "retry_s": wait})
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30)

    async def handle(self, device_id: str, kind: str, body: dict) -> None:
        machine = await self.registry.machine(device_id)
        if machine is None:
            log.warning("Kayıtsız veya iptal edilmiş cihaz", extra={"device_id": device_id, "kind": kind})
            return
        handler = getattr(self, f"on_{kind}", None)
        if handler is None:
            log.warning("Bilinmeyen mesaj türü", extra={"device_id": device_id, "kind": kind})
            return
        await handler(device_id, machine, body)

    async def on_status(self, device_id, machine, body):
        await self.pool.execute("UPDATE devices SET online = $2, last_seen = now() WHERE id = $1", device_id,
                                bool(body.get("online")))

    async def on_telemetry(self, device_id, machine, body):
        records = []
        for row in body.get("rows", []):
            values = []
            for column in TELEMETRY_COLUMNS:
                value = row.get(column)
                if column in INT_COLUMNS:
                    value = int(value) if isinstance(value, (int, float)) else None
                elif column not in ("state", "gcode_sha256"):
                    value = num(value)
                values.append(value)
            extra = {key: value for key, value in row.items() if key not in TELEMETRY_COLUMNS and key != "t"}
            records.append((ts(row["t"]), machine, *values, json.dumps(extra) if extra else None))
        columns = ("time", "machine_id", *TELEMETRY_COLUMNS, "extra")
        placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
        await self.pool.executemany(
            f"INSERT INTO telemetry ({', '.join(columns)}) VALUES ({placeholders}) ON CONFLICT DO NOTHING", records)
        # Rölanti gücü haritası saatte bir saklanır.
        if body.get("idle_w") and time.time() - self.idle_saved.get(machine, 0) > 3600:
            self.idle_saved[machine] = time.time()
            await self.pool.executemany(
                "INSERT INTO idle_power VALUES (now(), $1, $2, $3) ON CONFLICT DO NOTHING",
                [(machine, int(bucket) * 1000, float(watts)) for bucket, watts in body["idle_w"].items()])

    async def on_segment(self, device_id, machine, body):
        async with self.pool.acquire() as connection, connection.transaction():
            instance = None
            if body.get("tool") is not None:
                instance = await connection.fetchval(
                    "SELECT id FROM tool_instances WHERE machine_id = $1 AND tool_no = $2 AND removed_at IS NULL",
                    machine, int(body["tool"]))
                if instance is None:   # ilk görülen takım: ömrü bilinmeyen bir örnek başlat
                    instance = await connection.fetchval(
                        "INSERT INTO tool_instances (machine_id, tool_no, installed_at) VALUES ($1, $2, $3) RETURNING id",
                        machine, int(body["tool"]), ts(body["started"]))
            columns = ("device_id", "epoch", "seq", "machine_id", "tool_instance_id", "tool_no", "gcode_sha256", "program",
                       "started_at", "ended_at", *SEGMENT_COLUMNS, "data")
            values = (device_id, body["epoch"], body["seq"], machine, instance,
                      int(body["tool"]) if body.get("tool") is not None else None, body.get("job"), body.get("program"),
                      ts(body["started"]), ts(body["ended"]),
                      *[segment_value(body, column) for column in SEGMENT_COLUMNS],
                      json.dumps(body))
            placeholders = ", ".join(f"${i + 1}" for i in range(len(columns)))
            inserted = await connection.fetchval(
                f"INSERT INTO segments ({', '.join(columns)}) VALUES ({placeholders}) "
                "ON CONFLICT (device_id, epoch, seq) DO NOTHING RETURNING id", *values)
            if inserted and instance:
                await connection.execute(
                    "UPDATE tool_instances SET cut_length_m = cut_length_m + $2, cut_time_s = cut_time_s + $3 WHERE id = $1",
                    instance, (num(body.get("path_mm")) or 0) / 1000.0, num(body.get("cut_s")) or 0)

    async def on_event(self, device_id, machine, body):
        await self.pool.execute(
            "INSERT INTO events (time, machine_id, device_id, epoch, seq, kind, severity, data) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT DO NOTHING",
            ts(body.get("t") or time.time()), machine, device_id, body["epoch"], body["seq"], body["kind"],
            body.get("severity", "info"), json.dumps(body))

    async def on_raw(self, device_id, machine, body):
        await self.pool.execute("INSERT INTO raw_windows (time, machine_id, reason, rows) VALUES (now(), $1, $2, $3)",
                                machine, body.get("reason", "?"), json.dumps(body.get("rows", [])))

    async def on_identity(self, device_id, machine, body):
        components = body.get("components", {})
        async with self.pool.acquire() as connection, connection.transaction():
            for name, info in components.items():
                if not info:
                    continue
                firmware = info.get("drive_firmware") or info.get("nck_version") or info.get("app_version")
                await connection.execute(
                    "INSERT INTO machine_components (machine_id, name, vendor_model, firmware, details, comm) "
                    "VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (machine_id, name, vendor_model, firmware) "
                    "DO UPDATE SET last_seen = now(), details = EXCLUDED.details, comm = EXCLUDED.comm",
                    machine, name, info.get("vendor_model") or info.get("app"), str(firmware) if firmware else None,
                    json.dumps(info), json.dumps(info.get("comm") or {}))
            controller = components.get("controller") or {}
            if controller.get("app"):
                await connection.execute(
                    "UPDATE machines SET controller_app = $2, controller_version = $3 WHERE id = $1",
                    machine, controller["app"], str(controller.get("app_version") or controller.get("nck_version") or ""))

    async def on_vision(self, device_id, machine, body):
        part = body.get("part") or {}
        async with self.pool.acquire() as connection, connection.transaction():
            inserted = await connection.fetchval(
                "INSERT INTO vision_inspections (id, time, device_id, machine_id, station, mode, decision, reasons, part_key, "
                "part_uid, expected, measured, anomaly_score, model_version, elapsed_ms) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15) ON CONFLICT DO NOTHING RETURNING id",
                body["inspection_id"], ts(body["t"]), device_id, machine, body.get("station"), body.get("mode", "shadow"),
                body["decision"], json.dumps(body.get("reasons", [])), part.get("key"), part.get("uid"),
                json.dumps(part) if part else None, json.dumps(body.get("measured", {})), num(body.get("anomaly_score")),
                body.get("model_version"), body.get("elapsed_ms"))
            if inserted:
                await connection.executemany(
                    "INSERT INTO vision_defects (inspection_id, kind, data) VALUES ($1, $2, $3)",
                    [(body["inspection_id"], defect.get("kind", "unknown"), json.dumps(defect)) for defect in body.get("defects", [])])

    async def on_vision_evidence(self, device_id, machine, body):
        await self.pool.execute("UPDATE vision_inspections SET images = $2 WHERE id = $1 AND device_id = $3",
                                body["inspection_id"], json.dumps(body.get("files", [])), device_id)


async def main() -> None:
    setup("furnai-ingest", os.environ.get("LOG_LEVEL", "INFO"))
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2, max_size=10)
    ingest = Ingest(pool)
    context = ssl.create_default_context(cafile=os.environ["MQTT_CA"])
    context.load_cert_chain(os.environ["MQTT_CERT"], os.environ["MQTT_KEY"])
    backoff = 1
    while True:
        try:
            async with aiomqtt.Client(os.environ["MQTT_HOST"], int(os.environ.get("MQTT_PORT", 8883)),
                                      identifier=os.environ.get("MQTT_CLIENT_ID", "ingest-1"), clean_session=False,
                                      tls_context=context) as client:
                await client.subscribe(f"$share/ingest/{PREFIX}/+/+", qos=1)
                backoff = 1
                log.info("Ingest abone oldu")
                async for message in client.messages:
                    parts = str(message.topic).split("/")
                    device_id, kind = parts[-2], parts[-1]
                    if kind == "cmd":
                        continue
                    try:
                        await ingest.store(device_id, kind, json.loads(message.payload))
                    except (KeyError, ValueError, TypeError, asyncpg.PostgresError) as error:
                        log.error("Mesaj işlenemedi", extra={"device_id": device_id, "kind": kind, "error": str(error)})
        except aiomqtt.MqttError as error:
            log.warning("MQTT koptu", extra={"error": str(error)})
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    asyncio.run(main())
