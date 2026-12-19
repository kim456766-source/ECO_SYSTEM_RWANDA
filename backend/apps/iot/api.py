from django.db import IntegrityError
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status, viewsets
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import action
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.audit.services import audit
from apps.core import scoping
from apps.core.permissions import SUPERVISOR_ROLES, HasRole, IsAdminRole, IsMonitorRole, ReadScopedWriteAdmin

from . import services
from .models import DeviceEvent, IoTDevice, Sensor, SensorReading


class SensorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sensor
        fields = ["id", "device", "sensor_type", "model_name", "calibration_factor", "zero_offset", "calibrated_at", "is_active", "last_error"]


class IoTDeviceSerializer(serializers.ModelSerializer):
    bin_code = serializers.CharField(source="bin.code", read_only=True, default=None)
    zone_code = serializers.CharField(source="bin.zone.code", read_only=True, default=None)
    zone_name = serializers.CharField(source="bin.zone.name", read_only=True, default=None)
    waste_type = serializers.CharField(source="bin.waste_type", read_only=True, default=None)
    bin_height_cm = serializers.DecimalField(source="bin.height_cm", max_digits=6, decimal_places=1, read_only=True, default=None)
    current_weight_kg = serializers.DecimalField(source="bin.current_weight_kg", max_digits=8, decimal_places=2, read_only=True, default=None)
    fill_level_percent = serializers.DecimalField(source="bin.fill_level_percent", max_digits=5, decimal_places=2, read_only=True, default=None)
    weight_utilization_percent = serializers.DecimalField(source="bin.weight_utilization_percent", max_digits=6, decimal_places=2, read_only=True, default=None)
    temperature_c = serializers.DecimalField(source="bin.temperature_c", max_digits=5, decimal_places=2, read_only=True, default=None)
    bin_status = serializers.CharField(source="bin.status", read_only=True, default=None)
    sensors = SensorSerializer(many=True, read_only=True)
    has_api_key = serializers.SerializerMethodField()
    open_request = serializers.SerializerMethodField()

    def get_open_request(self, obj):
        from apps.bins.api import open_request_info

        return open_request_info(obj.bin) if obj.bin_id else None

    class Meta:
        model = IoTDevice
        fields = [
            "id", "device_id", "name", "device_type", "mode", "hardware_id", "bin", "bin_code", "zone_code", "zone_name",
            "waste_type", "bin_height_cm", "mqtt_username", "certificate_reference", "firmware_version", "connection_status",
            "last_seen_at", "last_reading_at", "battery_percentage", "power_source", "battery_voltage", "solar_voltage",
            "is_charging", "power_mode", "signal_rssi", "health", "is_active",
            "current_weight_kg", "fill_level_percent", "weight_utilization_percent", "temperature_c", "bin_status", "open_request", "sensors", "has_api_key", "created_at",
        ]
        extra_kwargs = {"bin": {"validators": []}}  # one device per bin is checked in validate() (virtual sensors can be replaced)
        read_only_fields = ["connection_status", "last_seen_at", "last_reading_at", "battery_percentage", "battery_voltage",
                            "solar_voltage", "is_charging", "power_mode", "signal_rssi", "health", "firmware_version"]

    def get_has_api_key(self, obj):
        return bool(obj.api_key_hash)

    def validate_bin(self, bin_obj):
        if bin_obj is None:
            return bin_obj
        if not bin_obj.is_active:
            raise serializers.ValidationError("Bin is decommissioned.")
        return bin_obj

    def validate(self, attrs):
        bin_obj = attrs.get("bin")
        if bin_obj is not None:
            mode = attrs.get("mode") or getattr(self.instance, "mode", None) or IoTDevice.Mode.SIMULATED
            other = IoTDevice.objects.filter(bin=bin_obj).exclude(pk=getattr(self.instance, "pk", None)).first()
            # a physical device replaces a simulated one, any device replaces the automatic virtual sensor
            if other and not services.can_replace(other, mode):
                raise serializers.ValidationError({"bin": f"Bin already has device {other.device_id}."})
        dtype = attrs.get("device_type") or getattr(self.instance, "device_type", None)
        if bin_obj and dtype:
            expected = IoTDevice.DeviceType.MAIN_BIN_NODE if bin_obj.category == "MAIN" else IoTDevice.DeviceType.HOUSEHOLD_BIN_NODE
            if dtype != expected:
                raise serializers.ValidationError({"device_type": f"A {bin_obj.get_category_display()} needs a {expected.label}."})
        return attrs


class SensorReadingSerializer(serializers.ModelSerializer):
    device_code = serializers.CharField(source="device.device_id", read_only=True)
    bin_code = serializers.CharField(source="bin.code", read_only=True, default=None)

    class Meta:
        model = SensorReading
        fields = ["id", "device", "device_code", "bin", "bin_code", "message_id", "source", "recorded_at", "received_at",
                  "weight_kg", "distance_cm", "fill_level_percent", "weight_utilization_percent", "temperature_c",
                  "battery_percentage", "solar_voltage", "is_charging", "disposition", "issues", "derived_status"]


class DeviceEventSerializer(serializers.ModelSerializer):
    device_code = serializers.CharField(source="device.device_id", read_only=True, default=None)

    class Meta:
        model = DeviceEvent
        fields = ["id", "device", "device_code", "claimed_device_id", "event_type", "message", "topic", "created_at", "resolved_at"]


class IoTDeviceViewSet(viewsets.ModelViewSet):
    serializer_class = IoTDeviceSerializer
    permission_classes = [ReadScopedWriteAdmin]
    filterset_fields = ["connection_status", "mode", "device_type", "is_active", "bin__zone", "bin__waste_type", "bin__category"]
    search_fields = ["device_id", "name", "hardware_id", "bin__code"]
    ordering_fields = ["device_id", "last_seen_at"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]

    def get_queryset(self):
        return scoping.devices(self.request.user).prefetch_related("sensors")

    def _free_bin(self, serializer):
        bin_obj = serializer.validated_data.get("bin")
        if bin_obj is not None:
            mode = serializer.validated_data.get("mode", getattr(serializer.instance, "mode", None)) or IoTDevice.Mode.SIMULATED
            services.retire_virtual_device(bin_obj, replacement=serializer.instance, actor=self.request.user, new_mode=mode)

    def perform_create(self, serializer):
        self._free_bin(serializer)
        device = serializer.save()
        services.create_default_sensors(device)
        audit("device.registered", actor=self.request.user, obj=device, changes={"bin": getattr(device.bin, "code", None)})

    def perform_update(self, serializer):
        self._free_bin(serializer)
        device = serializer.save()
        audit("device.updated", actor=self.request.user, obj=device, changes=serializer.validated_data)

    @action(detail=True)
    def status(self, request, pk=None):
        d = self.get_object()
        return Response({
            "device_id": d.device_id, "connection_status": d.connection_status, "last_seen_at": d.last_seen_at,
            "last_reading_at": d.last_reading_at, "battery_percentage": d.battery_percentage, "signal_rssi": d.signal_rssi,
            "firmware_version": d.firmware_version, "health": d.health,
            "open_events": DeviceEventSerializer(d.events.filter(resolved_at__isnull=True)[:20], many=True).data,
        })

    @action(detail=True)
    def readings(self, request, pk=None):
        qs = self.get_object().readings.select_related("device", "bin")
        disposition = request.query_params.get("disposition")
        if disposition:
            qs = qs.filter(disposition=disposition)
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(SensorReadingSerializer(page, many=True).data)

    @action(detail=True)
    def events(self, request, pk=None):
        page = self.paginate_queryset(self.get_object().events.all())
        return self.get_paginated_response(DeviceEventSerializer(page, many=True).data)

    @action(detail=True, methods=["post"], permission_classes=[IsAdminRole], url_path="rotate-key")
    def rotate_key(self, request, pk=None):
        device = self.get_object()
        key = device.rotate_api_key()
        audit("device.key_rotated", actor=request.user, obj=device)
        return Response({"device_id": device.device_id, "api_key": key, "detail": "Store this key now; it will not be shown again."})

    @action(detail=False, methods=["post"], permission_classes=[IsMonitorRole], url_path="check-heartbeats")
    def check_heartbeats(self, request):
        """Run offline detection now (normally run by the listener / run_periodic_tasks)."""
        changed = services.check_heartbeats()
        return Response({"marked_offline": [d.device_id for d in changed]})

    @action(detail=True, methods=["post"], permission_classes=[IsAdminRole])
    def command(self, request, pk=None):
        ok, info = services.publish_command(self.get_object(), request.data.get("command", ""), request.data.get("params"), actor=request.user)
        return Response({"sent": ok, "detail": info}, status=status.HTTP_200_OK if ok else status.HTTP_502_BAD_GATEWAY)


class SensorViewSet(viewsets.ModelViewSet):
    serializer_class = SensorSerializer
    permission_classes = [IsAdminRole]
    queryset = Sensor.objects.select_related("device")
    filterset_fields = ["device", "sensor_type", "is_active"]
    http_method_names = ["get", "post", "patch", "head", "options"]


class SensorReadingViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = SensorReadingSerializer
    filterset_fields = {
        "device": ["exact"], "bin": ["exact"], "disposition": ["exact"], "bin__zone": ["exact"],
        "bin__waste_type": ["exact"], "bin__category": ["exact"], "recorded_at": ["gte", "lte"],
    }
    ordering_fields = ["recorded_at"]

    def get_queryset(self):
        return scoping.readings(self.request.user)


class DeviceEventViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = DeviceEventSerializer
    filterset_fields = ["device", "event_type"]

    def get_queryset(self):
        user = self.request.user
        qs = DeviceEvent.objects.select_related("device")
        if user.is_monitor_role:
            return qs
        return qs.filter(device__in=scoping.devices(user))


# ------------------------------------------------------------------ device HTTP ingest
class DeviceKeyAuthentication(BaseAuthentication):
    """Headers: ``X-Device-Id`` + ``X-Device-Key`` (key is stored hashed)."""

    def authenticate(self, request):
        device_id = request.headers.get("X-Device-Id")
        key = request.headers.get("X-Device-Key")
        if not device_id or not key:
            raise AuthenticationFailed("Device credentials required.")
        device = IoTDevice.objects.select_related("bin__zone").filter(device_id=device_id, is_active=True).first()
        if device is None or not device.check_api_key(key):
            DeviceEvent.objects.create(event_type=DeviceEvent.EventType.AUTH_FAILURE, claimed_device_id=device_id[:50],
                                       message="HTTP ingest authentication failed")
            raise AuthenticationFailed("Invalid device credentials.")
        request.device = device
        return (None, device)

    def authenticate_header(self, request):
        return "DeviceKey"


class _IngestBase(APIView):
    authentication_classes = [DeviceKeyAuthentication]
    permission_classes = [AllowAny]  # authentication above is mandatory
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "device"


@extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT, tags=["iot-ingest"], description="Device telemetry over HTTP. Headers X-Device-Id and X-Device-Key required.")
class TelemetryIngestView(_IngestBase):
    """HTTP alternative to MQTT for devices/simulators (same payload, same pipeline)."""

    def post(self, request):
        try:
            result = services.ingest_telemetry(request.data, SensorReading.Source.HTTP, authenticated_device=request.device)
        except IntegrityError:
            return Response({"accepted": False, "duplicate": True}, status=status.HTTP_200_OK)
        code = status.HTTP_201_CREATED if result.accepted else (status.HTTP_200_OK if result.duplicate else status.HTTP_422_UNPROCESSABLE_ENTITY)
        return Response(result.as_dict(), status=code)


@extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT, tags=["iot-ingest"])
class StatusIngestView(_IngestBase):
    def post(self, request):
        result = services.ingest_status(request.data, authenticated_device=request.device)
        return Response({"accepted": result.accepted, "issues": result.issues},
                        status=status.HTTP_200_OK if result.accepted else status.HTTP_422_UNPROCESSABLE_ENTITY)


class SimulateSerializer(serializers.Serializer):
    ACTIONS = ["reading", "history", "zone", "offline"]
    action = serializers.ChoiceField(choices=ACTIONS, default="reading")
    bin = serializers.IntegerField(required=False)
    zone = serializers.IntegerField(required=False)
    fill_level = serializers.DecimalField(max_digits=6, decimal_places=2, required=False, allow_null=True, min_value=-50, max_value=150)
    distance_cm = serializers.DecimalField(max_digits=7, decimal_places=1, required=False, allow_null=True)
    weight_kg = serializers.DecimalField(max_digits=8, decimal_places=2, required=False, allow_null=True)
    auto_weight = serializers.BooleanField(default=True)
    temperature_c = serializers.DecimalField(max_digits=5, decimal_places=1, required=False, allow_null=True)
    battery_percentage = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=100)
    solar_voltage = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True, min_value=0, max_value=30)
    auto_solar = serializers.BooleanField(default=False)
    charging = serializers.BooleanField(required=False, allow_null=True, default=None)
    sensor_error = serializers.BooleanField(default=False)
    from_fill = serializers.DecimalField(max_digits=5, decimal_places=2, default=0, min_value=0, max_value=100)
    to_fill = serializers.DecimalField(max_digits=5, decimal_places=2, default=90, min_value=0, max_value=100)
    hours = serializers.IntegerField(default=24, min_value=1, max_value=720)
    count = serializers.IntegerField(default=12, min_value=2, max_value=200)
    min_fill = serializers.DecimalField(max_digits=5, decimal_places=2, default=10, min_value=0, max_value=100)
    max_fill = serializers.DecimalField(max_digits=5, decimal_places=2, default=100, min_value=0, max_value=100)

    def validate(self, attrs):
        if attrs["action"] == "zone":
            return attrs
        if not attrs.get("bin"):
            raise serializers.ValidationError({"bin": "Choose a bin."})
        if attrs["action"] == "reading" and all(attrs.get(k) is None for k in ("fill_level", "distance_cm", "weight_kg")) and not attrs["sensor_error"]:
            raise serializers.ValidationError({"fill_level": "Enter a fill level, a distance or a weight."})
        return attrs


@extend_schema(request=SimulateSerializer, responses=OpenApiTypes.OBJECT, tags=["iot-ingest"])
class SimulateView(APIView):
    """Dashboard sensor simulator (testing without hardware). Readings go through the real ingest pipeline."""

    permission_classes = [HasRole.of(*SUPERVISOR_ROLES)]

    def post(self, request):
        from apps.core.models import get_setting

        from . import simulator

        if not get_setting("iot.simulator_enabled"):
            return Response({"detail": "The sensor simulator is disabled (System settings → iot.simulator_enabled)."}, status=status.HTTP_403_FORBIDDEN)
        s = SimulateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        user = request.user
        if d["action"] == "zone":
            bins = scoping.bins(user).filter(is_active=True)
            if d.get("zone"):
                bins = bins.filter(zone_id=d["zone"])
            return Response(simulator.simulate_zone(bins, user, min_fill=d["min_fill"], max_fill=d["max_fill"]))
        bin_obj = scoping.bins(user).filter(pk=d["bin"], is_active=True).first()
        if bin_obj is None:
            return Response({"bin": ["Bin not found in your zones."]}, status=status.HTTP_404_NOT_FOUND)
        if d["action"] == "offline":
            return Response(simulator.force_offline(bin_obj, user))
        if d["action"] == "history":
            return Response(simulator.simulate_history(bin_obj, user, from_fill=d["from_fill"], to_fill=d["to_fill"], hours=d["hours"], count=d["count"]))
        return Response(simulator.simulate_reading(
            bin_obj, user, fill=d.get("fill_level"), distance=d.get("distance_cm"), weight=d.get("weight_kg"),
            auto_weight=d["auto_weight"], temperature=d.get("temperature_c"), battery=d.get("battery_percentage"),
            solar_voltage=d.get("solar_voltage"), auto_solar=d["auto_solar"], charging=d.get("charging"), sensor_error=d["sensor_error"],
        ), status=status.HTTP_201_CREATED)
