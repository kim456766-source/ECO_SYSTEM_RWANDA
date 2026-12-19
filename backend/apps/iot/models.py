import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models

from apps.core.codes import CodedModel
from apps.core.models import TimeStampedModel


class IoTDevice(TimeStampedModel):
    class DeviceType(models.TextChoices):
        HOUSEHOLD_BIN_NODE = "HOUSEHOLD_BIN_NODE", "Household bin node (ESP32)"
        MAIN_BIN_NODE = "MAIN_BIN_NODE", "Main bin node (ESP32)"

    class Mode(models.TextChoices):
        PHYSICAL = "PHYSICAL", "Physical hardware"
        SIMULATED = "SIMULATED", "Simulation (Wokwi / software)"

    class ConnectionStatus(models.TextChoices):
        NEVER_SEEN = "NEVER_SEEN", "Never seen"
        ONLINE = "ONLINE", "Online"
        OFFLINE = "OFFLINE", "Offline"

    class PowerSource(models.TextChoices):
        SOLAR = "SOLAR", "Solar panel + battery"
        BATTERY = "BATTERY", "Battery only"
        MAINS = "MAINS", "Mains (USB / adapter)"

    class PowerMode(models.TextChoices):
        NORMAL = "NORMAL", "Normal"
        SAVER = "SAVER", "Power saver (slower reporting)"
        CRITICAL = "CRITICAL", "Critical (sleeping until recharged)"

    device_id = models.CharField(max_length=50, unique=True, help_text="Identifier flashed into the firmware, e.g. ESP32-001")
    name = models.CharField(max_length=120)
    device_type = models.CharField(max_length=20, choices=DeviceType.choices, default=DeviceType.HOUSEHOLD_BIN_NODE)
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.SIMULATED)
    hardware_id = models.CharField(max_length=50, blank=True, help_text="ESP32 MAC address / chip id")
    bin = models.OneToOneField("bins.Bin", on_delete=models.SET_NULL, null=True, blank=True, related_name="iot_device")
    api_key_hash = models.CharField(max_length=128, blank=True, help_text="Hashed key for the HTTP ingest endpoint")
    mqtt_username = models.CharField(max_length=60, blank=True, help_text="Broker username (password lives in Mosquitto only)")
    certificate_reference = models.CharField(max_length=255, blank=True, help_text="TLS client certificate fingerprint/reference")
    firmware_version = models.CharField(max_length=30, blank=True)
    connection_status = models.CharField(
        max_length=12, choices=ConnectionStatus.choices, default=ConnectionStatus.NEVER_SEEN, db_index=True
    )
    last_seen_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_reading_at = models.DateTimeField(null=True, blank=True)
    battery_percentage = models.PositiveSmallIntegerField(null=True, blank=True)
    power_source = models.CharField(max_length=8, choices=PowerSource.choices, default=PowerSource.SOLAR)
    battery_voltage = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    solar_voltage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, help_text="Solar panel voltage (V)")
    is_charging = models.BooleanField(null=True, blank=True, help_text="Battery is being charged by the solar panel")
    power_mode = models.CharField(max_length=8, choices=PowerMode.choices, default=PowerMode.NORMAL)
    signal_rssi = models.SmallIntegerField(null=True, blank=True)
    health = models.JSONField(default=dict, blank=True, help_text="Last reported health info (uptime, free heap, errors)")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["device_id"]
        verbose_name = "IoT device"

    def __str__(self):
        return self.device_id

    @property
    def zone(self):
        return self.bin.zone if self.bin_id else None

    # credential helpers ------------------------------------------------
    def rotate_api_key(self):
        """Generate a new HTTP ingest key; returns the plaintext once (only the hash is stored)."""
        raw = secrets.token_urlsafe(32)
        self.api_key_hash = make_password(raw)
        self.save(update_fields=["api_key_hash", "updated_at"])
        return raw

    def check_api_key(self, raw):
        return bool(self.api_key_hash) and check_password(raw, self.api_key_hash)


class Sensor(TimeStampedModel):
    class SensorType(models.TextChoices):
        LOAD_CELL = "LOAD_CELL", "Load cell + HX711"
        ULTRASONIC = "ULTRASONIC", "HC-SR04 ultrasonic"
        TEMPERATURE = "TEMPERATURE", "Temperature"
        SIMULATED_WEIGHT = "SIMULATED_WEIGHT", "Simulated weight (potentiometer/software)"

    device = models.ForeignKey(IoTDevice, on_delete=models.CASCADE, related_name="sensors")
    sensor_type = models.CharField(max_length=20, choices=SensorType.choices)
    model_name = models.CharField(max_length=60, blank=True)
    calibration_factor = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    zero_offset = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    calibrated_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    last_error = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "sensor_type"], name="uniq_sensor_type_per_device")]

    def __str__(self):
        return f"{self.device_id}:{self.sensor_type}"


class SensorReading(models.Model):
    """Immutable history of every telemetry message received (valid or not)."""

    class Source(models.TextChoices):
        MQTT = "MQTT", "MQTT"
        HTTP = "HTTP", "HTTP"
        MANUAL = "MANUAL", "Manual entry / dashboard simulator"

    class Disposition(models.TextChoices):
        ACCEPTED = "ACCEPTED", "Accepted"
        FLAGGED = "FLAGGED", "Flagged for review"
        REJECTED = "REJECTED", "Rejected"
        OUT_OF_ORDER = "OUT_OF_ORDER", "Stored, older than latest reading"

    device = models.ForeignKey(IoTDevice, on_delete=models.PROTECT, related_name="readings")
    bin = models.ForeignKey("bins.Bin", on_delete=models.PROTECT, related_name="readings", null=True, blank=True)
    message_id = models.CharField(max_length=64, blank=True)
    source = models.CharField(max_length=6, choices=Source.choices, default=Source.MQTT)
    recorded_at = models.DateTimeField(db_index=True, help_text="Device timestamp")
    received_at = models.DateTimeField(auto_now_add=True)
    weight_kg = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    distance_cm = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True)
    fill_level_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    weight_utilization_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    temperature_c = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    battery_percentage = models.PositiveSmallIntegerField(null=True, blank=True)
    solar_voltage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    is_charging = models.BooleanField(null=True, blank=True)
    disposition = models.CharField(max_length=12, choices=Disposition.choices, db_index=True)
    issues = models.JSONField(default=list, blank=True)
    derived_status = models.CharField(max_length=25, blank=True)
    raw_payload = models.JSONField(default=dict)

    class Meta:
        ordering = ["-recorded_at"]
        indexes = [
            models.Index(fields=["bin", "-recorded_at"]),
            models.Index(fields=["device", "-recorded_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["device", "message_id"], condition=~models.Q(message_id=""), name="uniq_device_message_id"
            )
        ]

    def __str__(self):
        return f"{self.device_id} @ {self.recorded_at:%Y-%m-%d %H:%M:%S} ({self.disposition})"

    @property
    def is_valid(self):
        return self.disposition in {self.Disposition.ACCEPTED, self.Disposition.OUT_OF_ORDER}


class DeviceEvent(models.Model):
    """Connectivity changes, alerts, invalid messages and commands for audit/diagnostics."""

    class EventType(models.TextChoices):
        ONLINE = "ONLINE", "Came online"
        OFFLINE = "OFFLINE", "Went offline"
        STATUS = "STATUS", "Status/heartbeat"
        ALERT = "ALERT", "Device alert"
        INVALID_MESSAGE = "INVALID_MESSAGE", "Invalid message"
        ABNORMAL_READING = "ABNORMAL_READING", "Abnormal reading"
        COMMAND_SENT = "COMMAND_SENT", "Command sent"
        AUTH_FAILURE = "AUTH_FAILURE", "Authentication / assignment failure"

    device = models.ForeignKey(IoTDevice, on_delete=models.CASCADE, related_name="events", null=True, blank=True)
    claimed_device_id = models.CharField(max_length=50, blank=True, help_text="Device id from an unauthenticated message")
    event_type = models.CharField(max_length=20, choices=EventType.choices, db_index=True)
    message = models.CharField(max_length=500)
    payload = models.JSONField(default=dict, blank=True)
    topic = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.event_type}: {self.message[:60]}"


# ---------------------------------------------------------------------------------------------
# Virtual sensor scenario simulator (test environment)
#
# The scenario simulator compares the ACTUAL condition of a waste bin (known only to the tester)
# with what the VIRTUAL SENSOR reports. The two values are configured independently so sensor
# failures can be reproduced on purpose. Runs are stored here and never write SensorReading rows
# or bin state, so production telemetry is not polluted by test data.
# ---------------------------------------------------------------------------------------------
class SensorDetection(models.TextChoices):
    FULL = "FULL", "Full"
    NOT_FULL = "NOT_FULL", "Not full"


class BinCondition(models.TextChoices):
    EMPTY = "EMPTY", "Empty (0%)"
    PARTIALLY_FILLED = "PARTIALLY_FILLED", "Partially filled (1-79%)"
    NEARLY_FULL = "NEARLY_FULL", "Nearly full (80-99%)"
    FULL = "FULL", "Full (100%)"


class SimulationOutcome(models.TextChoices):
    FULL_BIN_DETECTED = "FULL_BIN_DETECTED", "Full bin detected"
    MISSED_DETECTION = "MISSED_DETECTION", "Missed detection"
    FALSE_POSITIVE = "FALSE_POSITIVE", "False positive"
    NORMAL_OPERATION = "NORMAL_OPERATION", "Normal operation"


class SimulationRun(CodedModel):
    CODE_PREFIX = "SIM"

    class Scope(models.TextChoices):
        ALL_ZONES = "ALL_ZONES", "All zones"
        SELECTED_ZONES = "SELECTED_ZONES", "Selected zones"

    class Trigger(models.TextChoices):
        MANUAL = "MANUAL", "Single run"
        CONTINUOUS = "CONTINUOUS", "Continuous simulation"

    scope = models.CharField(max_length=15, choices=Scope.choices, db_index=True)
    trigger = models.CharField(max_length=10, choices=Trigger.choices, default=Trigger.MANUAL)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    zones = models.ManyToManyField("zones.Zone", blank=True, related_name="+", help_text="Zones in the scope of the run")
    zones_simulated = models.PositiveIntegerField(default=0)
    sensors_simulated = models.PositiveIntegerField(default=0)
    correct_detections = models.PositiveIntegerField(default=0)
    full_bin_alerts = models.PositiveIntegerField(default=0)
    missed_detections = models.PositiveIntegerField(default=0)
    false_positives = models.PositiveIntegerField(default=0)
    normal_operations = models.PositiveIntegerField(default=0)
    notifications_created = models.PositiveIntegerField(default=0)
    notifications_suppressed = models.PositiveIntegerField(default=0, help_text="Alerts not re-sent because the condition was unchanged")
    applied_to_platform = models.BooleanField(
        default=False, help_text="Sensor readings were also sent through the live IoT pipeline (bins, monitoring, collection requests)",
    )
    zone_breakdown = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.code or f"Simulation run {self.pk}"


class SimulationResult(models.Model):
    """One virtual sensor evaluated in one run (kept for every run, even when no alert is sent)."""

    class NotificationStatus(models.TextChoices):
        SENT = "SENT", "Notification sent"
        SUPPRESSED = "SUPPRESSED", "Duplicate suppressed (condition unchanged)"
        NONE = "NONE", "No notification"

    run = models.ForeignKey(SimulationRun, on_delete=models.CASCADE, related_name="results")
    zone = models.ForeignKey("zones.Zone", on_delete=models.PROTECT, related_name="+")
    bin = models.ForeignKey("bins.Bin", on_delete=models.PROTECT, related_name="simulation_results")
    device = models.ForeignKey(IoTDevice, on_delete=models.PROTECT, related_name="simulation_results")
    actual_fill_percent = models.DecimalField(max_digits=5, decimal_places=2)
    actual_condition = models.CharField(max_length=16, choices=BinCondition.choices)
    sensor_reading = models.CharField(max_length=8, choices=SensorDetection.choices)
    outcome = models.CharField(max_length=17, choices=SimulationOutcome.choices, db_index=True)
    notification_status = models.CharField(max_length=10, choices=NotificationStatus.choices, db_index=True)
    notifications_created = models.PositiveSmallIntegerField(default=0)
    message = models.CharField(max_length=300, blank=True)
    # what the live platform received (only when the run was applied to the platform)
    reported_fill_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                                help_text="Fill level the virtual sensor reported to the platform")
    reading = models.ForeignKey(SensorReading, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    reading_disposition = models.CharField(max_length=12, blank=True)
    bin_status_after = models.CharField(max_length=25, blank=True)
    collection_request_code = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["device", "-created_at"]), models.Index(fields=["zone", "-created_at"])]

    def __str__(self):
        return f"{self.run_id}:{self.device_id} {self.outcome}"

    @property
    def is_correct(self):
        return self.outcome in {SimulationOutcome.FULL_BIN_DETECTED, SimulationOutcome.NORMAL_OPERATION}


class VirtualSensorState(TimeStampedModel):
    """Saved configuration and latest simulated status of one virtual sensor.

    ``outcome_since`` marks the start of the current condition: alerts use it in their dedupe key,
    so an unchanged condition is not notified again on every run.
    """

    device = models.OneToOneField(IoTDevice, on_delete=models.CASCADE, related_name="virtual_state")
    actual_fill_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    sensor_reading = models.CharField(max_length=8, choices=SensorDetection.choices, default=SensorDetection.NOT_FULL)
    last_outcome = models.CharField(max_length=17, choices=SimulationOutcome.choices, blank=True)
    outcome_since = models.DateTimeField(null=True, blank=True)
    last_simulated_at = models.DateTimeField(null=True, blank=True)
    last_run = models.ForeignKey(SimulationRun, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    def __str__(self):
        return f"{self.device_id}: {self.last_outcome or 'untested'}"


class SimulationSession(TimeStampedModel):
    """A continuous simulation executed by the server (keeps running when the browser page is closed)."""

    class Status(models.TextChoices):
        RUNNING = "RUNNING", "Running"
        STOPPED = "STOPPED", "Stopped"
        COMPLETED = "COMPLETED", "Completed (duration reached)"
        FAILED = "FAILED", "Failed / interrupted"

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING, db_index=True)
    scope = models.CharField(max_length=15, choices=SimulationRun.Scope.choices)
    zone_ids = models.JSONField(default=list, blank=True)
    device_ids = models.JSONField(default=list, blank=True, help_text="Virtual sensors taking part")
    apply_to_platform = models.BooleanField(default=True)
    interval_seconds = models.PositiveIntegerField(default=5)
    fill_step = models.DecimalField(max_digits=5, decimal_places=2, default=0, help_text="Actual level added every cycle (%)")
    follow_level = models.BooleanField(default=False, help_text="Sensor reading follows the level (FULL at 100 %): a working sensor")
    duration_minutes = models.PositiveIntegerField(default=0, help_text="0 = until stopped")
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    stopped_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    ends_at = models.DateTimeField(null=True, blank=True)
    stopped_at = models.DateTimeField(null=True, blank=True)
    cycles = models.PositiveIntegerField(default=0)
    last_cycle_at = models.DateTimeField(null=True, blank=True)
    last_run = models.ForeignKey(SimulationRun, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Simulation session {self.pk} ({self.status})"


class VirtualEspNode(TimeStampedModel):
    """A virtual ESP32 bin node run by the server (``apps.iot.esp_fleet``).

    It publishes exactly the MQTT telemetry of the ESP32 firmware on the bin's topic, so readings travel
    broker -> run_mqtt_listener -> ingest (source MQTT) like a real board. The admin starts/stops nodes and
    sets levels from IoT monitoring; a running node fills by itself and is reset by BIN_EMPTIED.
    """

    device = models.OneToOneField(IoTDevice, on_delete=models.CASCADE, related_name="virtual_esp")
    running = models.BooleanField(default=False, db_index=True)
    fill_percent = models.FloatField(default=0)
    fill_minutes = models.FloatField(default=30, help_text="Minutes for an empty bin to become full while running")
    temperature_c = models.FloatField(default=26)
    battery_percent = models.FloatField(default=90)
    density = models.FloatField(default=0.6, help_text="Weight at 100 % as a fraction of the bin's max weight")
    seq = models.PositiveIntegerField(default=0)
    publish_now = models.BooleanField(default=False)
    last_tick_at = models.DateTimeField(null=True, blank=True)
    last_published_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    def __str__(self):
        return f"Virtual ESP32 {self.device.device_id}"


class VirtualEspWorker(models.Model):
    """Lease so that only one server process publishes for the virtual ESP32 fleet."""

    owner = models.CharField(max_length=80, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
