from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.models import Role, User
from apps.audit.services import audit
from apps.core import scoping
from apps.core.permissions import HasRole, IsAdminRole, ReadScopedWriteAdmin

from . import services
from .models import Bin, MainCollectionPoint


def open_request_info(bin_obj):
    """The bin's open collection request with who is assigned to it (collector, or truck driver for main bins)."""
    if bin_obj is None:
        return None
    if bin_obj.category == Bin.Category.HOUSEHOLD:
        from apps.collections.models import CollectionRequest

        r = bin_obj.collection_requests.filter(status__in=CollectionRequest.OPEN_STATUSES).select_related("assigned_collector").first()
        person, role = (r.assigned_collector, "Collector") if r else (None, None)
    else:
        from apps.collections.models import MainBinCollectionRequest

        r = bin_obj.truck_requests.filter(status__in=MainBinCollectionRequest.OPEN_STATUSES).select_related("driver").first()
        person, role = (r.driver, "Driver") if r else (None, None)
    if not r:
        return None
    return {"id": r.id, "code": r.code, "status": r.status, "role": role,
            "assignee_username": person.username if person else None,
            "assignee_name": person.display_name if person else None}


class BinSerializer(serializers.ModelSerializer):
    zone_name = serializers.CharField(source="zone.name", read_only=True)
    household_name = serializers.CharField(source="household.name", read_only=True, default=None)
    household_code = serializers.CharField(source="household.code", read_only=True, default=None)
    collection_point_name = serializers.CharField(source="collection_point.name", read_only=True, default=None)
    device_id = serializers.SerializerMethodField()
    device_status = serializers.SerializerMethodField()
    color_state = serializers.CharField(read_only=True)
    open_request = serializers.SerializerMethodField()
    assigned_collector_name = serializers.CharField(source="assigned_collector.display_name", read_only=True, default=None)

    class Meta:
        model = Bin
        fields = [
            "id", "code", "category", "waste_type", "label", "zone", "zone_name", "household", "household_name",
            "household_code", "collection_point", "collection_point_name", "latitude", "longitude", "max_weight_kg",
            "height_cm", "volume_liters", "current_weight_kg", "fill_level_percent", "weight_utilization_percent",
            "temperature_c", "status", "level_status", "color_state", "status_changed_at", "last_reading_at",
            "last_collected_at", "ledger_weight_kg", "device_id", "device_status", "open_request", "is_active",
            "installed_at", "created_at", "assigned_collector", "assigned_collector_name",
        ]
        read_only_fields = [
            "code", "current_weight_kg", "fill_level_percent", "weight_utilization_percent", "temperature_c", "status",
            "level_status", "status_changed_at", "last_reading_at", "last_collected_at", "ledger_weight_kg", "is_active",
        ]
        extra_kwargs = {"zone": {"required": False}}  # derived from the household / collection point

    def get_device_id(self, obj):
        d = obj.device
        return d.device_id if d else None

    def get_device_status(self, obj):
        d = obj.device
        return d.connection_status if d else None

    def get_open_request(self, obj):
        return open_request_info(obj)

    def validate_assigned_collector(self, user):
        return validate_collector(user)

    def validate(self, attrs):
        if attrs.get("assigned_collector") and (attrs.get("category") or getattr(self.instance, "category", None)) == Bin.Category.MAIN:
            raise serializers.ValidationError({"assigned_collector": "Main bins are emptied by trucks; assign collectors to household bins."})
        if attrs.get("assigned_collector") and self.instance is not None:
            try:
                validate_collector(attrs["assigned_collector"], zone=self.instance.zone)
            except serializers.ValidationError as exc:
                raise serializers.ValidationError({"assigned_collector": exc.detail})
        instance = Bin(**{**({f.name: getattr(self.instance, f.name) for f in Bin._meta.fields} if self.instance else {}), **attrs})
        if instance.category == Bin.Category.HOUSEHOLD and instance.household_id and not attrs.get("zone"):
            attrs["zone"] = instance.household.zone
            instance.zone = attrs["zone"]
        if instance.category == Bin.Category.MAIN and instance.collection_point_id and not attrs.get("zone"):
            attrs["zone"] = instance.collection_point.zone
            instance.zone = attrs["zone"]
        from django.core.exceptions import ValidationError

        if not attrs.get("zone") and not (self.instance and self.instance.zone_id):
            raise serializers.ValidationError({"zone": "Provide a household (household bin) or collection point (main bin)."})
        try:
            instance.clean()
        except ValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs


def validate_collector(user, zone=None):
    """An active waste collector; with ``zone``, one who works in that zone (Zone assignment)."""
    if user is None:
        return user
    if user.role != Role.WASTE_COLLECTOR or not user.is_active:
        raise serializers.ValidationError("Choose an active waste collector.")
    if zone is not None and not user.zone_assignments.filter(zone=zone, is_active=True, assignment_role="WASTE_COLLECTOR").exists():
        raise serializers.ValidationError(
            f"{user.display_name} does not work in {zone.name}. Choose a collector of this zone, or add them to the zone first (Zone assignment).")
    return user


def set_bin_collector(bins, collector, actor):
    """Make ``collector`` (or nobody) responsible for ``bins`` and hand over requests already waiting for one."""
    from apps.collections.automation import assign_pending

    ids = [b.pk for b in bins]
    if collector is not None:
        for zone in {b.zone for b in bins}:
            validate_collector(collector, zone=zone)
    Bin.objects.filter(pk__in=ids, category=Bin.Category.HOUSEHOLD).update(assigned_collector=collector)
    audit("bin.collector_assigned", actor=actor, changes={"bins": [b.code for b in bins], "collector": getattr(collector, "username", None)})
    return assign_pending(bins=ids) if collector is not None else 0


class AssignCollectorSerializer(serializers.Serializer):
    bins = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=500)
    collector = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), allow_null=True)

    def validate_collector(self, user):
        return validate_collector(user)


class BinReadingSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    recorded_at = serializers.DateTimeField()
    received_at = serializers.DateTimeField()
    weight_kg = serializers.DecimalField(max_digits=8, decimal_places=2, allow_null=True)
    distance_cm = serializers.DecimalField(max_digits=7, decimal_places=1, allow_null=True)
    fill_level_percent = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    weight_utilization_percent = serializers.DecimalField(max_digits=6, decimal_places=2, allow_null=True)
    temperature_c = serializers.DecimalField(max_digits=5, decimal_places=2, allow_null=True)
    battery_percentage = serializers.IntegerField(allow_null=True)
    disposition = serializers.CharField()
    issues = serializers.ListField()
    derived_status = serializers.CharField()
    source = serializers.CharField()


class MainCollectionPointSerializer(serializers.ModelSerializer):
    zone_name = serializers.CharField(source="zone.name", read_only=True)
    manager_name = serializers.CharField(source="manager.display_name", read_only=True, default=None)
    bins = serializers.SerializerMethodField()

    class Meta:
        model = MainCollectionPoint
        fields = ["id", "code", "name", "zone", "zone_name", "village", "address_line", "latitude", "longitude",
                  "manager", "manager_name", "is_active", "bins", "created_at"]
        read_only_fields = ["code"]

    def get_bins(self, obj):
        return [{"id": b.id, "code": b.code, "waste_type": b.waste_type, "status": b.status,
                 "fill_level_percent": str(b.fill_level_percent), "current_weight_kg": str(b.current_weight_kg)}
                for b in obj.bins.filter(is_active=True)]

    def validate_manager(self, manager):
        if manager and manager.role != Role.MAIN_BIN_MANAGER:
            raise serializers.ValidationError("Manager must have the MAIN_BIN_MANAGER role.")
        return manager


class _BinHistoryMixin:
    @action(detail=True)
    def readings(self, request, pk=None):
        bin_obj = self.get_object()
        qs = bin_obj.readings.all()
        if request.query_params.get("valid_only") in ("1", "true"):
            qs = qs.filter(disposition__in=["ACCEPTED", "OUT_OF_ORDER"])
        if request.query_params.get("since"):
            qs = qs.filter(recorded_at__gte=request.query_params["since"])
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(BinReadingSerializer(page, many=True).data)

    @action(detail=True)
    def history(self, request, pk=None):
        """Collection / pickup history of the bin."""
        bin_obj = self.get_object()
        if bin_obj.category == Bin.Category.HOUSEHOLD:
            from apps.collections.api import CollectionRequestSerializer

            qs = scoping.collection_requests(request.user).filter(bin=bin_obj)
            page = self.paginate_queryset(qs)
            return self.get_paginated_response(CollectionRequestSerializer(page, many=True, context={"request": request}).data)
        from apps.collections.api import MainBinRequestSerializer

        qs = bin_obj.truck_requests.all()
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(MainBinRequestSerializer(page, many=True, context={"request": request}).data)


class BinViewSet(_BinHistoryMixin, viewsets.ModelViewSet):
    serializer_class = BinSerializer
    permission_classes = [ReadScopedWriteAdmin]
    filterset_fields = ["category", "waste_type", "zone", "status", "level_status", "household", "collection_point", "is_active",
                        "assigned_collector"]
    search_fields = ["code", "label", "household__name", "household__code"]
    ordering_fields = ["code", "fill_level_percent", "current_weight_kg", "last_reading_at"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]

    def get_queryset(self):
        return scoping.bins(self.request.user)

    def perform_create(self, serializer):
        bin_obj = serializer.save()
        if bin_obj.category == Bin.Category.HOUSEHOLD:
            from django.utils import timezone

            from .models import BinAssignment

            BinAssignment.objects.create(bin=bin_obj, household=bin_obj.household, assigned_at=timezone.now(), assigned_by=self.request.user)
        audit("bin.created", actor=self.request.user, obj=bin_obj)
        from apps.iot.services import ensure_virtual_sensor

        ensure_virtual_sensor(bin_obj, actor=self.request.user)

    def perform_update(self, serializer):
        previous = serializer.instance.assigned_collector_id
        bin_obj = serializer.save()
        audit("bin.updated", actor=self.request.user, obj=bin_obj, changes=serializer.validated_data)
        if bin_obj.assigned_collector_id and bin_obj.assigned_collector_id != previous:
            from apps.collections.automation import assign_pending

            assign_pending(bins=[bin_obj.pk])  # a full bin that was waiting for a collector gets one now

    @action(detail=False, methods=["post"], permission_classes=[IsAdminRole], url_path="assign-collector")
    def assign_collector(self, request):
        """Make one collector responsible for many household bins (``collector: null`` removes it)."""
        s = AssignCollectorSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        bins = list(self.get_queryset().filter(pk__in=s.validated_data["bins"], category=Bin.Category.HOUSEHOLD))
        missing = set(s.validated_data["bins"]) - {b.pk for b in bins}
        if missing:
            return Response({"bins": [f"Not household bins in your scope: {sorted(missing)}"]}, status=status.HTTP_400_BAD_REQUEST)
        try:
            assigned = set_bin_collector(bins, s.validated_data["collector"], request.user)
        except serializers.ValidationError as exc:
            return Response({"collector": exc.detail}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"updated": len(bins), "requests_assigned": assigned})

    @action(detail=True, methods=["post"], permission_classes=[IsAdminRole])
    def replace(self, request, pk=None):
        new_bin = services.replace_household_bin(self.get_object(), actor=request.user, reason=request.data.get("reason", "Replacement"))
        from apps.iot.services import ensure_virtual_sensor

        ensure_virtual_sensor(new_bin, actor=request.user)
        return Response(BinSerializer(new_bin, context={"request": request}).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], permission_classes=[IsAdminRole])
    def maintenance(self, request, pk=None):
        bin_obj = self.get_object()
        enable = request.data.get("enable", True) not in (False, "false", "0", 0)
        services.set_workflow_status(bin_obj, "MAINTENANCE" if enable else bin_obj.level_status)
        audit("bin.maintenance", actor=request.user, obj=bin_obj, changes={"enable": enable})
        return Response(BinSerializer(bin_obj, context={"request": request}).data)

    @action(detail=True, methods=["post"], permission_classes=[IsAdminRole])
    def decommission(self, request, pk=None):
        from django.utils import timezone

        bin_obj = self.get_object()
        bin_obj.is_active = False
        bin_obj.decommissioned_at = timezone.now()
        bin_obj.save(update_fields=["is_active", "decommissioned_at", "updated_at"])
        audit("bin.decommissioned", actor=request.user, obj=bin_obj)
        return Response(BinSerializer(bin_obj, context={"request": request}).data)


class MainBinViewSet(_BinHistoryMixin, viewsets.ReadOnlyModelViewSet):
    """Main collection bins (prompt §12). Registration goes through /api/bins/ with category=MAIN."""

    serializer_class = BinSerializer
    filterset_fields = ["waste_type", "zone", "status", "level_status", "collection_point"]
    search_fields = ["code", "label", "collection_point__name"]

    def get_queryset(self):
        return scoping.bins(self.request.user).filter(category=Bin.Category.MAIN, is_active=True)

    @action(detail=True, url_path="collection-requests")
    def collection_requests(self, request, pk=None):
        from apps.collections.api import MainBinRequestSerializer

        qs = scoping.main_bin_requests(request.user).filter(main_bin=self.get_object())
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(MainBinRequestSerializer(page, many=True, context={"request": request}).data)

    @action(detail=True)
    def transfers(self, request, pk=None):
        from apps.transfers.api import WasteTransferSerializer

        qs = scoping.transfers(request.user).filter(destination_main_bin=self.get_object())
        if request.user.role in (Role.WASTE_COLLECTOR,):
            qs = qs.filter(collector=request.user)
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(WasteTransferSerializer(page, many=True, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="request-truck",
            permission_classes=[HasRole.of(Role.MAIN_BIN_MANAGER, Role.SUPER_ADMIN, Role.ADMIN, Role.PLATFORM_STAFF)])
    def request_truck(self, request, pk=None):
        from apps.collections import services as cs
        from apps.collections.api import MainBinRequestSerializer

        main_bin = self.get_object()
        mbr = cs.manual_main_bin_request(main_bin, request.user, notes=request.data.get("notes", ""))
        if mbr.status == "PENDING":
            mbr = cs.request_truck(mbr, request.user, notes=request.data.get("notes", ""))
        return Response(MainBinRequestSerializer(mbr, context={"request": request}).data, status=status.HTTP_201_CREATED)


class MainCollectionPointViewSet(viewsets.ModelViewSet):
    serializer_class = MainCollectionPointSerializer
    permission_classes = [ReadScopedWriteAdmin]
    filterset_fields = ["zone", "manager", "is_active"]
    search_fields = ["name", "code", "address_line"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]

    def get_queryset(self):
        return scoping.collection_points(self.request.user)

    def perform_create(self, serializer):
        audit("collection_point.created", actor=self.request.user, obj=serializer.save())

    def perform_update(self, serializer):
        audit("collection_point.updated", actor=self.request.user, obj=serializer.save())
