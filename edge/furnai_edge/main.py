"""FurnAI edge ajanı: adaptörler → anlık görüntü → pencere/segment/anomali → outbox → MQTT.

Çalıştırma: python -m furnai_edge.main /etc/furnai/edge.yaml
"""
from __future__ import annotations

import asyncio
import collections
import logging
import signal
import sys
import time

from . import config as config_module
from . import logjson
from .buffer import Outbox
from .jobs import ManifestCache
from .model import StateStore
from .processing.anomaly import ToolBaseline
from .processing.features import SecondWindow
from .processing.segmenter import Segmenter
from .uplink import Uplink

log = logging.getLogger("edge")
AGENT_VERSION = "0.1.0"


def build_adapters(cfg: dict, store: StateStore) -> list:
    adapters = []
    controller = cfg.get("controller", {}).get("kind", "none")
    if controller == "sinumerik":
        from .adapters.sinumerik import SinumerikAdapter
        adapters.append(SinumerikAdapter(cfg["controller"]))
    elif controller == "mach_udp":
        from .adapters.mach_udp import MachUdpAdapter
        adapters.append(MachUdpAdapter(cfg["controller"]))
    if cfg.get("modbus"):
        from .adapters.modbus import ModbusDevice
        adapters.extend(ModbusDevice(item) for item in cfg["modbus"])
    sensors = cfg.get("sensors", {})
    if sensors.get("onewire"):
        from .adapters.sensors import OneWireTemperatures
        adapters.append(OneWireTemperatures(sensors["onewire"]))
    if sensors.get("max31865"):
        from .adapters.sensors import Pt100
        adapters.append(Pt100(sensors["max31865"]))
    if sensors.get("digital_inputs"):
        from .adapters.sensors import DigitalInputs
        adapters.append(DigitalInputs(sensors["digital_inputs"]))
    if sensors.get("vibration", {}).get("driver") == "mcc172":
        from .adapters.vibration import Mcc172Vibration
        adapters.append(Mcc172Vibration(sensors["vibration"], lambda: store.snapshot().get("spindle_rpm")))
    return adapters


async def publish_identity(adapters: list, outbox: Outbox, device_id: str) -> None:
    identity = {"agent_version": AGENT_VERSION, "device": device_id, "t": time.time(), "components": {}}
    for adapter in adapters:
        if hasattr(adapter, "identity"):
            try:
                identity["components"].update(await adapter.identity())
            except Exception as error:
                log.warning("Kimlik okunamadı", extra={"adapter": getattr(adapter, "name", "?"), "error": str(error)})
    outbox.put("identity", identity)


async def pipeline(cfg: dict, queue: asyncio.Queue, store: StateStore, outbox: Outbox, manifests: ManifestCache,
                   baseline: ToolBaseline) -> None:
    sampling = cfg.get("sampling", {})
    tick = 1.0 / sampling.get("fast_hz", 10)
    batch_seconds = cfg["uplink"].get("batch_seconds", 10)
    raw_window = collections.deque(maxlen=int(sampling.get("raw_window_seconds", 60) / tick))
    segmenter, window = Segmenter(), SecondWindow()
    rows: list[dict] = []
    last = time.time()
    next_second, next_batch = last + 1, last + batch_seconds

    while True:
        # Kuyruktaki bütün örnekleri durum deposuna uygula.
        while not queue.empty():
            store.apply(queue.get_nowait())
        now = time.time()
        dt, last = now - last, now
        snap = store.snapshot(now)
        manifest = await manifests.get(snap.get("gcode_sha256"))
        closed, events = segmenter.update(snap, now, dt, manifest)
        window.add(snap)
        raw_window.append({"t": round(now, 3), "state": segmenter.state, **snap})

        for segment in closed:
            outbox.put("segment", segment)
            alert = baseline.observe(segment)
            if alert:
                events.append(alert)
        for event in events:
            event.setdefault("severity", "info")
            outbox.put("event", event)
            if event["severity"] in ("medium", "high") or event["kind"] == "alarm":
                outbox.put("raw", {"reason": event["kind"], "rows": list(raw_window)})

        if now >= next_second:
            rows.append(window.flush(now, segmenter.state))
            next_second += 1
        if now >= next_batch:
            if rows:
                outbox.put("telemetry", {"rows": rows, "idle_w": segmenter.idle_w})
                rows = []
            next_batch += batch_seconds
        await asyncio.sleep(max(0.0, tick - (time.time() - now)))


async def main(path: str) -> None:
    cfg = config_module.load(path)
    logjson.setup("furnai-edge", cfg["device"].get("log_level", "INFO"))
    device_id = cfg["device"]["id"]
    store = StateStore(cfg.get("sampling", {}).get("stale_seconds", 3))
    outbox = Outbox(cfg["buffer"]["path"], cfg["buffer"].get("max_mb", 1024))
    manifests = ManifestCache(cfg["uplink"])
    baseline = ToolBaseline()
    uplink = Uplink(cfg["uplink"], device_id, outbox)
    adapters = build_adapters(cfg, store)
    queue: asyncio.Queue = asyncio.Queue(maxsize=10000)

    async def reset_tool(args: dict) -> None:
        baseline.reset_tool(args["tool"])

    async def reload_manifest(args: dict) -> None:
        manifests.forget(args["sha256"])

    async def send_identity(args: dict) -> None:
        await publish_identity(adapters, outbox, device_id)

    async def ping(args: dict) -> None:
        outbox.put("event", {"kind": "pong", "t": time.time(), "pending": outbox.pending()})

    uplink.on_command("reset_tool_baseline", reset_tool)
    uplink.on_command("reload_manifest", reload_manifest)
    uplink.on_command("send_identity", send_identity)
    uplink.on_command("ping", ping)

    log.info("Edge başlıyor", extra={"device": device_id, "adapters": [type(item).__name__ for item in adapters]})
    async with asyncio.TaskGroup() as group:
        for adapter in adapters:
            group.create_task(adapter.run(queue))
        group.create_task(uplink.run())
        group.create_task(pipeline(cfg, queue, store, outbox, manifests, baseline))

        async def identity_later() -> None:
            await asyncio.sleep(15)          # adaptörler bağlansın
            await publish_identity(adapters, outbox, device_id)
        group.create_task(identity_later())


if __name__ == "__main__":
    loop = asyncio.new_event_loop()
    task = loop.create_task(main(sys.argv[1] if len(sys.argv) > 1 else "/etc/furnai/edge.yaml"))
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    try:
        loop.run_until_complete(task)
    except asyncio.CancelledError:
        pass
