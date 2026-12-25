"""FurnAI IoT HTTP API (FastAPI).

İki tür çağıran vardır:
  * Cihaz: Caddy istemci sertifikasını doğrular ve `X-Client-Subject` başlığını iletir (API yalnız iç ağda dinler).
  * FurnAI Worker (sunucudan sunucuya): `Authorization: Bearer <SERVICE_TOKEN>` + `X-Customer-Id`. Bütün sorgular bu
    müşteriyle süzülür; bayi, `customers.dealer_id` üzerinden müşterisinin makinelerini görür.
"""
from __future__ import annotations

import hmac
import json
import os
import re
from datetime import datetime, timezone

import aiomqtt
import asyncpg
import boto3
from fastapi import Depends, FastAPI, Header, HTTPException, Request

from manifest import build_manifest

app = FastAPI(title="FurnAI IoT")
SERVICE_TOKEN = os.environ["SERVICE_TOKEN"]
BUCKET = os.environ["S3_BUCKET"]
s3 = boto3.client("s3", endpoint_url=os.environ.get("S3_ENDPOINT"), region_name=os.environ.get("S3_REGION", "auto"))
ALLOWED_TYPES = {"image/jpeg", "image/png", "application/json"}
INSPECTION_ID = re.compile(r"^\d{13}-[0-9a-f]{8}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_GCODE_BYTES = 20 * 1024 * 1024


@app.on_event("startup")
async def startup() -> None:
    app.state.pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=10)


@app.get("/healthz")
async def healthz():
    await app.state.pool.fetchval("SELECT 1", timeout=3)
    return {"ok": True}


# ------------------------------------------------------------------------------------------- kimlik
async def device(request: Request) -> dict:
    subject = request.headers.get("x-client-subject", "")
    match = re.search(r"CN=([A-Za-z0-9._-]+)", subject)
    if not match:
        raise HTTPException(401, "İstemci sertifikası gerekli")
    row = await app.state.pool.fetchrow(
        "SELECT d.id, d.machine_id, m.customer_id FROM devices d JOIN machines m ON m.id = d.machine_id "
        "WHERE d.id = $1 AND d.status = 'active'", match.group(1))
    if not row:
        raise HTTPException(403, "Cihaz kayıtlı değil veya iptal edildi")
    return dict(row)


async def service(authorization: str = Header(""), x_customer_id: str = Header("")) -> str:
    if not hmac.compare_digest(authorization, f"Bearer {SERVICE_TOKEN}") or not x_customer_id:
        raise HTTPException(401, "Yetkisiz")
    return x_customer_id


async def machine_in_scope(machine_id: str, customer_id: str) -> None:
    allowed = await app.state.pool.fetchval(
        "SELECT 1 FROM machines m JOIN customers c ON c.id = m.customer_id "
        "WHERE m.id = $1 AND (c.id = $2 OR c.dealer_id = $2 OR c.furnai_tenant_id = $2)", machine_id, customer_id)
    if not allowed:
        raise HTTPException(404, "Makine bulunamadı")


# ------------------------------------------------------------------------------------------- cihaz uçları
@app.get("/v1/manifests/{sha256}")
async def get_manifest(sha256: str, caller: dict = Depends(device)):
    if not SHA256.match(sha256):
        raise HTTPException(400, "Geçersiz hash")
    manifest = await app.state.pool.fetchval(
        "SELECT manifest FROM jobs WHERE gcode_sha256 = $1 AND (customer_id = $2 OR customer_id IS NULL)",
        sha256, caller["customer_id"])
    if manifest is None:
        raise HTTPException(404, "Manifest yok")
    return json.loads(manifest)


@app.post("/v1/gcode")
async def upload_gcode(request: Request, caller: dict = Depends(device)):
    body = await request.body()
    if len(body) > MAX_GCODE_BYTES:
        raise HTTPException(413, "G-code çok büyük")
    manifest = build_manifest(body.decode("utf-8", errors="replace"))
    await app.state.pool.execute(
        "INSERT INTO jobs (gcode_sha256, customer_id, source, manifest) VALUES ($1, $2, 'uploaded', $3) "
        "ON CONFLICT (gcode_sha256) DO NOTHING", manifest["gcode_sha256"], caller["customer_id"], json.dumps(manifest))
    return {"gcode_sha256": manifest["gcode_sha256"], "segments": len(manifest["segments"])}


@app.post("/v1/uploads/presign")
async def presign(payload: dict, caller: dict = Depends(device)):
    inspection_id = payload.get("inspection_id", "")
    if not INSPECTION_ID.match(inspection_id):
        raise HTTPException(400, "Geçersiz muayene kimliği")
    day = datetime.now(timezone.utc).strftime("%Y/%m/%d")
    files = {}
    for file in payload.get("files", [])[:20]:
        name = file.get("name", "")
        if not re.fullmatch(r"[a-z0-9_]+\.(jpg|png|json)", name) or file.get("content_type") not in ALLOWED_TYPES \
                or int(file.get("size", 0)) > 15 * 1024 * 1024:
            raise HTTPException(400, f"Geçersiz dosya: {name}")
        key = f"{caller['customer_id']}/{caller['machine_id']}/{day}/{inspection_id}/{name}"
        url = s3.generate_presigned_url("put_object", ExpiresIn=900,
                                        Params={"Bucket": BUCKET, "Key": key, "ContentType": file["content_type"]})
        files[name] = {"url": url, "key": key}
    return {"files": files}


# ------------------------------------------------------------------------------------------- FurnAI uçları
@app.post("/v1/jobs")
async def register_job(manifest: dict, customer_id: str = Depends(service)):
    """FurnAI dışa aktarımında deterministik motorun ürettiği manifest."""
    sha256 = manifest.get("gcode_sha256", "")
    if not SHA256.match(sha256) or not isinstance(manifest.get("segments"), list):
        raise HTTPException(400, "Geçersiz manifest")
    await app.state.pool.execute(
        "INSERT INTO jobs (gcode_sha256, customer_id, source, furnai_project_id, program_name, material, thickness_mm, manifest) "
        "VALUES ($1,$2,'furnai',$3,$4,$5,$6,$7) ON CONFLICT (gcode_sha256) DO UPDATE SET manifest = EXCLUDED.manifest, "
        "source = 'furnai', material = EXCLUDED.material, thickness_mm = EXCLUDED.thickness_mm",
        sha256, customer_id, manifest.get("project_id"), manifest.get("program"), manifest.get("material"),
        manifest.get("thickness_mm"), json.dumps(manifest))
    return {"ok": True}


@app.get("/v1/machines/{machine_id}/health")
async def machine_health(machine_id: str, customer_id: str = Depends(service)):
    await machine_in_scope(machine_id, customer_id)
    pool = app.state.pool
    tools = await pool.fetch(
        "SELECT DISTINCT ON (ti.id) ti.id, ti.tool_no, t.type, t.diameter_mm, ti.installed_at, ti.cut_length_m, "
        "th.wear_index, th.rul_m, th.rul_low_m, th.rul_high_m, th.computed_at "
        "FROM tool_instances ti LEFT JOIN tools t ON t.id = ti.tool_id "
        "LEFT JOIN tool_health th ON th.tool_instance_id = ti.id "
        "WHERE ti.machine_id = $1 AND ti.removed_at IS NULL ORDER BY ti.id, th.computed_at DESC", machine_id)
    alerts = await pool.fetch(
        "SELECT component, rule, severity, opened_at, evidence FROM maintenance_alerts "
        "WHERE machine_id = $1 AND closed_at IS NULL ORDER BY opened_at DESC", machine_id)
    usage = await pool.fetchrow(
        "SELECT sum(cutting_s) AS cutting_s, sum(spindle_on_s) AS spindle_on_s, sum(powered_s) AS powered_s, "
        "max(meter_energy_kwh) - min(meter_energy_kwh) AS energy_kwh FROM telemetry_1m "
        "WHERE machine_id = $1 AND bucket > now() - interval '24 hours'", machine_id)
    return {"tools": [dict(row) for row in tools], "alerts": [dict(row) for row in alerts], "last_24h": dict(usage or {})}


@app.post("/v1/machines/{machine_id}/tools/{tool_no}/replace")
async def replace_tool(machine_id: str, tool_no: int, payload: dict, customer_id: str = Depends(service)):
    """Operatör takımı değiştirdi: eski ömrü nedeniyle kapat (ETİKET), yenisini aç, edge tabanını sıfırla."""
    await machine_in_scope(machine_id, customer_id)
    reason = payload.get("reason", "unknown")
    if reason not in ("wear", "break", "planned", "resharpen", "unknown"):
        raise HTTPException(400, "Geçersiz neden")
    async with app.state.pool.acquire() as connection, connection.transaction():
        await connection.execute(
            "UPDATE tool_instances SET removed_at = now(), removal_reason = $3 "
            "WHERE machine_id = $1 AND tool_no = $2 AND removed_at IS NULL", machine_id, tool_no, reason)
        await connection.execute(
            "INSERT INTO tool_instances (machine_id, tool_no, tool_id, installed_at) VALUES ($1, $2, $3, now())",
            machine_id, tool_no, payload.get("tool_id"))
        devices = await connection.fetch("SELECT id FROM devices WHERE machine_id = $1 AND kind = 'edge'", machine_id)
    await send_command([row["id"] for row in devices], "reset_tool_baseline", {"tool": tool_no})
    return {"ok": True}


@app.post("/v1/vision/{inspection_id}/verdict")
async def vision_verdict(inspection_id: str, payload: dict, customer_id: str = Depends(service)):
    verdict = payload.get("verdict")
    if verdict not in ("OK", "NOK"):
        raise HTTPException(400, "Geçersiz karar")
    machine_id = await app.state.pool.fetchval("SELECT machine_id FROM vision_inspections WHERE id = $1", inspection_id)
    if not machine_id:
        raise HTTPException(404, "Muayene bulunamadı")
    await machine_in_scope(machine_id, customer_id)
    await app.state.pool.execute(
        "UPDATE vision_inspections SET operator_verdict = $2, verdict_by = $3, verdict_at = now() WHERE id = $1",
        inspection_id, verdict, payload.get("user_id"))
    return {"ok": True}


async def send_command(device_ids: list[str], name: str, args: dict) -> None:
    import ssl
    context = ssl.create_default_context(cafile=os.environ["MQTT_CA"])
    context.load_cert_chain(os.environ["MQTT_CERT"], os.environ["MQTT_KEY"])
    prefix = os.environ.get("TOPIC_PREFIX", "furnai/v1")
    async with aiomqtt.Client(os.environ["MQTT_HOST"], int(os.environ.get("MQTT_PORT", 8883)), tls_context=context) as client:
        for device_id in device_ids:
            await client.publish(f"{prefix}/{device_id}/cmd", json.dumps({"name": name, "args": args}), qos=1)
