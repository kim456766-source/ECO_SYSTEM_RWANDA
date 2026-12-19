"""REST API of the virtual ESP32 fleet (see ``apps.iot.esp_fleet``).

GET  /api/iot/esp-fleet/         status: running nodes, per-device level, broker/listener hints
POST /api/iot/esp-fleet/start/   {"devices": [ids] (optional, default all), "speed": "fast|normal|slow"}
POST /api/iot/esp-fleet/stop/    {"devices": [ids] (optional, default all)}
POST /api/iot/esp-fleet/level/   {"device": id, "fill_percent": 0..100}  (published at once)
"""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from . import esp_fleet
from .simulation_api import CanUseSimulator


class FleetStartSerializer(serializers.Serializer):
    devices = serializers.ListField(child=serializers.IntegerField(min_value=1), required=False, default=list)
    speed = serializers.ChoiceField(choices=list(esp_fleet.SPEEDS), default="normal")


class FleetStopSerializer(serializers.Serializer):
    devices = serializers.ListField(child=serializers.IntegerField(min_value=1), required=False, default=list)


class FleetLevelSerializer(serializers.Serializer):
    device = serializers.IntegerField(min_value=1)
    fill_percent = serializers.FloatField(min_value=0, max_value=100)


@extend_schema(responses=OpenApiTypes.OBJECT, tags=["iot-esp-fleet"])
class EspFleetView(APIView):
    permission_classes = [CanUseSimulator]

    def get(self, request):
        return Response(esp_fleet.status(request.user))


@extend_schema(request=FleetStartSerializer, responses=OpenApiTypes.OBJECT, tags=["iot-esp-fleet"])
class EspFleetStartView(APIView):
    permission_classes = [CanUseSimulator]

    def post(self, request):
        s = FleetStartSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        started = esp_fleet.start(request.user, s.validated_data["devices"], s.validated_data["speed"])
        return Response({"started": started, **esp_fleet.status(request.user)})


@extend_schema(request=FleetStopSerializer, responses=OpenApiTypes.OBJECT, tags=["iot-esp-fleet"])
class EspFleetStopView(APIView):
    permission_classes = [CanUseSimulator]

    def post(self, request):
        s = FleetStopSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        stopped = esp_fleet.stop(request.user, s.validated_data["devices"])
        return Response({"stopped": stopped, **esp_fleet.status(request.user)})


@extend_schema(request=FleetLevelSerializer, responses=OpenApiTypes.OBJECT, tags=["iot-esp-fleet"])
class EspFleetLevelView(APIView):
    permission_classes = [CanUseSimulator]

    def post(self, request):
        s = FleetLevelSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        node = esp_fleet.set_level(request.user, s.validated_data["device"], s.validated_data["fill_percent"])
        return Response({"device": node.device_id, "fill_percent": node.fill_percent, "running": node.running})
