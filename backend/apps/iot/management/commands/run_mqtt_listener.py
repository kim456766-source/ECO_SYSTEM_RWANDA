import os
import signal
import socket
import time

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core.periodic import run_periodic_checks
from apps.iot.mqtt.client import MqttListener, listener_client_id, subscription_topics

# Two listeners with the same MQTT client id knock each other off the broker every second
# (connect / disconnect loop). Holding this local port makes a second listener on the same
# computer stop at once with a clear message instead.
LOCK_PORT = int(os.environ.get("MQTT_LISTENER_LOCK_PORT", "47883"))


class Command(BaseCommand):
    help = "Run the MQTT ingestion service (subscribes to device topics and processes telemetry)."

    def add_arguments(self, parser):
        parser.add_argument("--workers", type=int, default=2)
        parser.add_argument("--periodic-interval", type=int, default=30,
                            help="Seconds between heartbeat/delay checks (0 disables; use run_periodic_tasks instead)")
        parser.add_argument("--run-seconds", type=int, default=0, help="Stop after N seconds (testing)")

    def handle(self, *args, **opts):
        cfg = settings.MQTT
        lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            lock.bind(("127.0.0.1", LOCK_PORT))
        except OSError:
            self.stderr.write(self.style.ERROR(
                "Another run_mqtt_listener is already running on this computer (only one may run, otherwise they "
                "knock each other off the broker). Use the one that is running, or stop it first (Ctrl+C in its terminal)."))
            return
        self.stdout.write(f"MQTT client id: {listener_client_id(cfg)}")
        self.stdout.write(f"MQTT broker {cfg['HOST']}:{cfg['PORT']} tls={cfg['USE_TLS']} topics={subscription_topics()}")
        listener = MqttListener(workers=opts["workers"])
        stop = {"flag": False}

        def _signal(*_):
            stop["flag"] = True

        signal.signal(signal.SIGINT, _signal)
        signal.signal(signal.SIGTERM, _signal)
        listener.start()
        started = time.time()
        last_periodic = 0
        try:
            while not stop["flag"]:
                if opts["periodic_interval"] and time.time() - last_periodic >= opts["periodic_interval"]:
                    summary = run_periodic_checks()
                    if any(summary.values()):
                        self.stdout.write(f"periodic: {summary}")
                    last_periodic = time.time()
                if opts["run_seconds"] and time.time() - started >= opts["run_seconds"]:
                    break
                time.sleep(0.5)
        finally:
            listener.stop()
            lock.close()
            self.stdout.write(f"MQTT listener stopped. stats={listener.stats}")
