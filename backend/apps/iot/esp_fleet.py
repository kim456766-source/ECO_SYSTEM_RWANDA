"""Virtual ESP32 fleet: the server plays one ESP32 bin node per bin and talks MQTT like the firmware.

Every running node publishes the firmware's telemetry payload on
``<prefix>/zones/<ZONE>/bins/<BIN>/telemetry`` every ``INTERVAL_SECONDS`` through the broker, so the
readings are ingested by ``run_mqtt_listener`` (source MQTT) exactly like a Wokwi or real ESP32:
validation, bin status, LEDs on the dashboard, collection requests and notifications all follow.

* start / stop all nodes or selected ones, at a chosen filling speed;
* set a node's level (published at once, also when the node is stopped: a single reading);
* a collector's confirmation (BIN_EMPTIED) resets the node to 0 %;
* one background thread per server process, a database lease makes sure only one process publishes;
  the thread ends when nothing runs and is started again on demand (also after a server restart).

Only SIMULATED devices attached to an active bin take part; physical devices are never touched.
"""
import json
import logging
import os
import random
import threading
import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit.services import audit
from apps.core import scoping

from .models import IoTDevice, VirtualEspNode, VirtualEspWorker
from .simulator import solar_voltage_at

logger = logging.getLogger("ecosmart.iot.esp_fleet")

FIRMWARE_VERSION = "virtual-esp32-1.0"
INTERVAL_SECONDS = 5     # a reading per node every 5 s (like the Wokwi projects)
TICK_SECONDS = 1
LEASE_SECONDS = 15
IDLE_EXIT_SECONDS = 30
SPEEDS = {"fast": 5, "normal": 30, "slow": 120}  # minutes for a household non-perishable bin to fill

_OWNER = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
_thread = None
_lock = threading.Lock()


# ------------------------------------------------------------------ selection
def eligible_devices(user=None):
    qs = IoTDevice.objects.filter(is_active=True, mode=IoTDevice.Mode.SIMULATED, bin__isnull=False, bin__is_active=True)
    if user is not None:
        qs = qs.filter(bin__zone__in=scoping.zones(user))
    return qs.select_related("bin__zone").order_by("bin__code")


def _fill_minutes(device, speed_minutes):
    b = device.bin
    minutes = float(speed_minutes)
    if b.category == "MAIN":
        minutes *= 2
    if b.waste_type == "PERISHABLE":
        minutes /= 1.4
    return round(minutes * random.uniform(0.7, 1.3), 2)


def _node(device, speed_minutes=SPEEDS["normal"]):
    node, _ = VirtualEspNode.objects.get_or_create(device=device, defaults={
        "fill_percent": float(device.bin.fill_level_percent or 0), "fill_minutes": _fill_minutes(device, speed_minutes),
        "temperature_c": round(random.uniform(24, 30), 1), "battery_percent": round(random.uniform(70, 100), 1),
        "density": round(random.uniform(0.45, 0.9), 2),
    })
    return node


# ------------------------------------------------------------------ admin actions
def start(user, device_ids=None, speed="normal"):
    if speed not in SPEEDS:
        raise ValidationError({"speed": f"Choose one of: {', '.join(SPEEDS)}"})
    devices = eligible_devices(user)
    if device_ids:
        devices = devices.filter(id__in=device_ids)
    now = timezone.now()
    started = 0
    for device in devices:
        node = _node(device, SPEEDS[speed])
        node.fill_minutes = _fill_minutes(device, SPEEDS[speed])
        node.running, node.publish_now, node.last_tick_at, node.started_by, node.last_error = True, True, now, user, ""
        node.save()
        started += 1
    if not started:
        raise ValidationError({"devices": ["No virtual (SIMULATED) device with an active bin in your scope."]})
    audit("iot.esp_fleet_started", actor=user, changes={"nodes": started, "speed": speed, "devices": device_ids or "all"})
    ensure_worker()
    return started


def stop(user, device_ids=None):
    qs = VirtualEspNode.objects.filter(running=True, device__in=eligible_devices(user))
    if device_ids:
        qs = qs.filter(device_id__in=device_ids)
    stopped = qs.update(running=False, updated_at=timezone.now())
    audit("iot.esp_fleet_stopped", actor=user, changes={"nodes": stopped, "devices": device_ids or "all"})
    return stopped


def set_level(user, device_id, fill_percent):
    device = eligible_devices(user).filter(id=device_id).first()
    if device is None:
        raise ValidationError({"device": ["Unknown device, not a virtual device, or outside your zones."]})
    node = _node(device)
    node.fill_percent = max(0.0, min(100.0, float(fill_percent)))
    node.publish_now = True
    node.last_tick_at = timezone.now()
    node.save()
    audit("iot.esp_fleet_level", actor=user, obj=device, changes={"fill_percent": node.fill_percent})
    ensure_worker()
    return node


def on_bin_emptied(device):
    """A collector confirmed the collection (BIN_EMPTIED): the virtual node starts again from 0 %."""
    VirtualEspNode.objects.filter(device=device).update(fill_percent=0, publish_now=True, updated_at=timezone.now())
    if VirtualEspNode.objects.filter(device=device).exists():
        ensure_worker()


# ------------------------------------------------------------------ status for the dashboard
def status(user):
    now = timezone.now()
    worker = VirtualEspWorker.objects.filter(pk=1).first()
    worker_alive = bool(worker and worker.heartbeat_at and now - worker.heartbeat_at < timedelta(seconds=LEASE_SECONDS))
    nodes = {}
    waiting_for_listener = 0
    for n in VirtualEspNode.objects.filter(device__in=eligible_devices(user)).select_related("device"):
        recently = n.last_published_at and now - n.last_published_at < timedelta(seconds=60)
        seen = n.device.last_reading_at
        if n.running and recently and n.seq >= 3 and (seen is None or seen < n.last_published_at - timedelta(seconds=20)):
            waiting_for_listener += 1
        nodes[n.device_id] = {"running": n.running, "fill_percent": round(n.fill_percent, 1), "fill_minutes": n.fill_minutes,
                              "last_published_at": n.last_published_at, "error": n.last_error}
    running = sum(1 for v in nodes.values() if v["running"])
    if running and not worker_alive:
        ensure_worker()  # e.g. after a server restart
    return {
        "running": running, "nodes": nodes, "eligible": eligible_devices(user).count(), "worker_alive": worker_alive,
        "listener_suspect": waiting_for_listener > 0, "interval_seconds": INTERVAL_SECONDS, "speeds": SPEEDS,
        "broker": f"{settings.MQTT['HOST']}:{settings.MQTT['PORT']}",
    }


# ------------------------------------------------------------------ worker
def ensure_worker():
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _thread = threading.Thread(target=_loop, name="ecosmart-esp-fleet", daemon=True)
        _thread.start()


def _acquire_lease(now):
    VirtualEspWorker.objects.get_or_create(pk=1)
    stale = now - timedelta(seconds=LEASE_SECONDS)
    return VirtualEspWorker.objects.filter(pk=1).filter(
        Q(owner=_OWNER) | Q(heartbeat_at__isnull=True) | Q(heartbeat_at__lt=stale)
    ).update(owner=_OWNER, heartbeat_at=now) == 1


def _connect():
    import paho.mqtt.client as mqtt

    from .mqtt.client import _configure

    cfg = settings.MQTT
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"{cfg['CLIENT_ID']}-esp-fleet-{uuid.uuid4().hex[:6]}")
    _configure(client, cfg)
    client.connect(cfg["HOST"], cfg["PORT"], keepalive=30)
    client.loop_start()
    for _ in range(100):  # up to 10 s
        if client.is_connected():
            return client
        time.sleep(0.1)
    client.loop_stop()
    raise ConnectionError(f"MQTT broker {cfg['HOST']}:{cfg['PORT']} did not answer")


def payload(node, device, now):
    """The ESP32 firmware's telemetry message for this node."""
    b = device.bin
    fill = node.fill_percent
    height = float(b.height_cm)
    solar = solar_voltage_at(now)
    charging = solar > 4.5 and node.battery_percent < 100
    battery = int(node.battery_percent)
    data = {
        "device_id": device.device_id, "bin_id": b.code, "zone_id": b.zone.code, "waste_type": b.waste_type,
        "mode": "SIMULATED", "distance_cm": round(height * (1 - fill / 100), 1), "fill_level": round(fill, 1),
        "weight_kg": round(fill / 100 * float(b.max_weight_kg) * node.density, 2),
        "power_source": "SOLAR", "battery_percentage": battery, "battery_voltage": round(3.3 + 0.9 * battery / 100, 2),
        "solar_voltage": solar, "charging": charging,
        "power_mode": "CRITICAL" if battery < 10 and not charging else ("SAVER" if battery < 30 else "NORMAL"),
        "device_status": "ONLINE", "rssi": random.randint(-82, -58), "firmware_version": FIRMWARE_VERSION,
        "message_id": f"{device.device_id}-v{uuid.uuid4().hex[:10]}",
        "timestamp": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if b.waste_type == "PERISHABLE":
        data["temperature_c"] = round(node.temperature_c, 1)
    return data


def _step(node, now, client):
    device = node.device
    if device.bin_id is None or not device.is_active or device.mode != IoTDevice.Mode.SIMULATED:
        VirtualEspNode.objects.filter(pk=node.pk).update(running=False, publish_now=False)
        return
    seen_updated = node.updated_at
    dt = max(0.0, min(10.0, (now - (node.last_tick_at or now)).total_seconds()))
    if node.running:
        node.fill_percent = min(100.0, node.fill_percent + 100.0 / (node.fill_minutes * 60.0) * dt * random.uniform(0.5, 1.5))
        if device.bin.waste_type == "PERISHABLE":
            node.temperature_c = max(18.0, min(40.0, node.temperature_c + random.uniform(-0.05, 0.05) * dt))
        charging = solar_voltage_at(now) > 4.5
        node.battery_percent = max(5.0, min(100.0, node.battery_percent + (0.02 if charging else -0.01) * dt))
    fields = {"fill_percent": node.fill_percent, "temperature_c": node.temperature_c, "battery_percent": node.battery_percent,
              "last_tick_at": now, "updated_at": now}
    due = node.publish_now or (node.running and (node.last_published_at is None
                                                 or (now - node.last_published_at).total_seconds() >= INTERVAL_SECONDS))
    if due:
        if client is None:
            fields["last_error"] = "MQTT broker unreachable"
        else:
            b = device.bin
            topic = f"{settings.MQTT['TOPIC_PREFIX']}/zones/{b.zone.code}/bins/{b.code}/telemetry"
            info = client.publish(topic, json.dumps(payload(node, device, now)), qos=1)
            if info.rc == 0:
                fields.update(publish_now=False, last_published_at=now, seq=node.seq + 1, last_error="")
            else:
                fields["last_error"] = f"publish failed (rc {info.rc})"
    # optimistic: skip this tick if an admin changed the node meanwhile (their level wins)
    VirtualEspNode.objects.filter(pk=node.pk, updated_at=seen_updated).update(**fields)


def _loop():
    client = None
    idle = 0
    try:
        while True:
            close_old_connections()
            now = timezone.now()
            active = VirtualEspNode.objects.filter(Q(running=True) | Q(publish_now=True))
            if not active.exists():
                idle += 1
                if idle >= IDLE_EXIT_SECONDS:
                    return
                time.sleep(TICK_SECONDS)
                continue
            idle = 0
            if not _acquire_lease(now):
                time.sleep(TICK_SECONDS)
                continue
            if client is None or not client.is_connected():
                if client is not None:
                    client.loop_stop()
                try:
                    client = _connect()
                except Exception as exc:
                    logger.warning("Virtual ESP32 fleet: %s", exc)
                    client = None
            for node in active.select_related("device__bin__zone"):
                try:
                    _step(node, now, client)
                except Exception:
                    logger.exception("Virtual ESP32 %s failed", node.device_id)
            time.sleep(TICK_SECONDS)
    except Exception:
        logger.exception("Virtual ESP32 fleet worker stopped")
    finally:
        if client is not None:
            try:
                client.loop_stop()
                client.disconnect()
            except Exception:
                pass
        VirtualEspWorker.objects.filter(pk=1, owner=_OWNER).update(heartbeat_at=None)
        close_old_connections()
