"""Dedicated MQTT integration service (Paho MQTT v2).

* ``MqttListener`` subscribes to device topics and hands each message to a worker
  thread (so the network loop is never blocked by DB work), reconnecting with
  exponential back-off when the broker goes away.
* ``publish`` sends one-off messages (device commands) from Django code.

Credentials come from settings.MQTT (environment variables), never from code.
"""
import json
import logging
import queue
import ssl
import threading
import time

import paho.mqtt.client as mqtt
from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger("ecosmart.mqtt")


def _configure(client, cfg):
    if cfg["USERNAME"]:
        client.username_pw_set(cfg["USERNAME"], cfg["PASSWORD"] or None)
    if cfg["USE_TLS"]:
        client.tls_set(ca_certs=cfg["CA_CERTS"] or None, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.reconnect_delay_set(min_delay=1, max_delay=60)


def listener_client_id(cfg=None):
    """Client id of the listener: the configured id plus this computer's name.

    The broker allows one connection per client id and drops the older one when a second connects.
    Adding the host name means a listener on another machine with the same .env (e.g. a deployed
    server) cannot knock this one off; on one machine run_mqtt_listener allows a single instance.
    The id stays the same across restarts, so the broker keeps the persistent session (queued QoS 1).
    """
    import re
    import socket

    cfg = cfg or settings.MQTT
    host = re.sub(r"[^A-Za-z0-9-]", "-", socket.gethostname())[:24] or "host"
    return f"{cfg['CLIENT_ID']}-{host}"[:64]


def subscription_topics(prefix=None):
    prefix = prefix or settings.MQTT["TOPIC_PREFIX"]
    return [
        f"{prefix}/zones/+/bins/+/telemetry",
        f"{prefix}/zones/+/bins/+/status",
        f"{prefix}/zones/+/bins/+/alerts",
    ]


class MqttListener:
    def __init__(self, cfg=None, handler=None, workers=2):
        self.cfg = cfg or settings.MQTT
        if handler is None:
            from apps.iot.services import dispatch_mqtt_message

            handler = dispatch_mqtt_message
        self.handler = handler
        self.queue = queue.Queue(maxsize=10000)
        self.workers = workers
        self.stats = {"received": 0, "processed": 0, "errors": 0, "connects": 0, "disconnects": 0}
        self._stop = threading.Event()
        self.connected = threading.Event()
        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=listener_client_id(self.cfg),
            clean_session=False,  # persistent session: broker queues QoS1 messages while we are down
        )
        _configure(self.client, self.cfg)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

    # ---- callbacks (network thread)
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            logger.error("MQTT connection refused: %s", reason_code)
            return
        self.stats["connects"] += 1
        self._connected_at = time.time()
        for topic in subscription_topics(self.cfg["TOPIC_PREFIX"]):
            client.subscribe(topic, qos=self.cfg["QOS"])
        self.connected.set()
        logger.info("Connected to MQTT %s:%s and subscribed", self.cfg["HOST"], self.cfg["PORT"])

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected.clear()
        self.stats["disconnects"] += 1
        if not self._stop.is_set():
            logger.warning("MQTT disconnected (%s); Paho will reconnect automatically", reason_code)
            # dropped within seconds of connecting, again and again: another client uses our client id
            quick = time.time() - getattr(self, "_connected_at", 0) < 5
            self._quick_drops = getattr(self, "_quick_drops", 0) + 1 if quick else 0
            if self._quick_drops == 3:
                logger.error("The broker keeps dropping this listener right after it connects. Another client is "
                             "using the client id %r: stop the other run_mqtt_listener (or change MQTT_CLIENT_ID).",
                             listener_client_id(self.cfg))

    def _on_message(self, client, userdata, msg):
        self.stats["received"] += 1
        try:
            self.queue.put_nowait((msg.topic, msg.payload))
        except queue.Full:
            self.stats["errors"] += 1
            logger.error("MQTT work queue full; dropping message on %s", msg.topic)

    # ---- worker threads
    def _worker(self):
        while not self._stop.is_set() or not self.queue.empty():
            try:
                topic, payload = self.queue.get(timeout=0.5)
            except queue.Empty:
                continue
            close_old_connections()
            try:
                result = self.handler(topic, payload)
                self.stats["processed"] += 1
                if result is not None and not result.accepted:
                    logger.info("Message on %s: %s %s", topic, result.disposition, result.issues)
            except Exception:
                self.stats["errors"] += 1
                logger.exception("Failed to process MQTT message on %s", topic)
            finally:
                self.queue.task_done()

    # ---- lifecycle
    def start(self):
        for i in range(self.workers):
            threading.Thread(target=self._worker, name=f"mqtt-worker-{i}", daemon=True).start()
        delay = 1
        while not self._stop.is_set():
            try:
                self.client.connect(self.cfg["HOST"], self.cfg["PORT"], keepalive=self.cfg["KEEPALIVE"])
                break
            except OSError as exc:
                logger.error("Cannot reach MQTT broker %s:%s (%s); retrying in %ss", self.cfg["HOST"], self.cfg["PORT"], exc, delay)
                time.sleep(delay)
                delay = min(delay * 2, 60)
        self.client.loop_start()

    def stop(self, drain_timeout=10):
        self._stop.set()
        self.client.loop_stop()
        self.client.disconnect()
        deadline = time.time() + drain_timeout
        while not self.queue.empty() and time.time() < deadline:
            time.sleep(0.1)


def publish(topic, payload, qos=None, retain=False, cfg=None, timeout=5):
    """Publish a single message. Returns (ok, info) and never raises on broker errors."""
    cfg = cfg or settings.MQTT
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id=f"{cfg['CLIENT_ID']}-pub-{int(time.time() * 1000)}")
    _configure(client, cfg)
    body = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    try:
        client.connect(cfg["HOST"], cfg["PORT"], keepalive=30)
        client.loop_start()
        info = client.publish(topic, body, qos=cfg["QOS"] if qos is None else qos, retain=retain)
        info.wait_for_publish(timeout=timeout)
        ok = info.is_published()
        return ok, "published" if ok else "timeout"
    except Exception as exc:
        logger.error("MQTT publish to %s failed: %s", topic, exc)
        return False, str(exc)
    finally:
        try:
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass
