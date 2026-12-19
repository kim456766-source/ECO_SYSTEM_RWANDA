"""Role-aware dashboard summary and map features (shared by web and mobile)."""
from datetime import timedelta

from django.db.models import Sum
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Role
from apps.bins.api import BinSerializer
from apps.collections.api import CollectionRequestSerializer, MainBinRequestSerializer
from apps.collections.models import CollectionRequest, MainBinCollectionRequest
from apps.core import scoping
from apps.notifications.services import unread_count
from apps.reports import services as reports


def _kg(qs):
    """Sum of weight_kg as a 2-decimal string (SQLite returns long float tails)."""
    return f"{(qs.aggregate(s=Sum('weight_kg'))['s'] or 0):.2f}"


@extend_schema(responses=OpenApiTypes.OBJECT, tags=["dashboard"])
class DashboardSummaryView(APIView):
    def get(self, request):
        user = request.user
        ctx = {"request": request}
        data = {"role": user.role, "unread_notifications": unread_count(user)}
        if user.is_monitor_role or user.role == Role.ZONE_MANAGER:
            zones = scoping.zone_ids_for(user)
            data["kpis"] = reports.dashboard_kpis(zones)
            data["fill_distribution"] = reports.fill_distribution(zones)
            data["open_requests"] = CollectionRequestSerializer(
                scoping.collection_requests(user).filter(status__in=CollectionRequest.OPEN_STATUSES)[:10], many=True, context=ctx).data
            data["open_truck_requests"] = MainBinRequestSerializer(
                scoping.main_bin_requests(user).filter(status__in=MainBinCollectionRequest.OPEN_STATUSES)[:10], many=True, context=ctx).data
        elif user.role == Role.HOUSEHOLD:
            bins = scoping.bins(user).filter(is_active=True)
            data["bins"] = BinSerializer(bins, many=True, context=ctx).data
            # Current request(s): at most one open request per bin. Finished ones live in the collection history.
            mine = scoping.collection_requests(user)
            open_qs = mine.filter(status__in=CollectionRequest.OPEN_STATUSES)
            data["open_requests"] = CollectionRequestSerializer(open_qs, many=True, context=ctx).data
            # Just collected (last 12 h, bin not requested again): lets the app show the tracker's final
            # "Collected" step before the request moves to the history.
            busy_bins = set(open_qs.values_list("bin_id", flat=True))
            recent, seen = [], set()
            for r in (mine.filter(status__in=["COLLECTED", "TRANSFERRED", "COMPLETED"],
                                  collected_at__gte=timezone.now() - timedelta(hours=12))
                      .exclude(bin_id__in=busy_bins).order_by("-collected_at")):
                if r.bin_id not in seen:
                    seen.add(r.bin_id)
                    recent.append(r)
            data["recent_collections"] = CollectionRequestSerializer(recent, many=True, context=ctx).data
            from apps.collections.api import CollectionScheduleSerializer
            from apps.collections.models import CollectionSchedule

            data["schedule"] = CollectionScheduleSerializer(
                CollectionSchedule.objects.filter(zone_id__in=scoping.zone_ids_for(user), is_active=True), many=True).data
            from apps.billing.api import household_of
            from apps.billing.services import household_summary

            household = household_of(user)
            data["household"] = ({"id": household.id, "code": household.code, "name": household.name,
                                  "address": household.address_line, "zone": household.zone.name} if household else None)
            data["billing"] = household_summary(household) if household else None
            from apps.households.registration import status_for

            data["registration"] = status_for(user)
            records = scoping.collection_records(user).filter(collected_at__date__gte=timezone.localdate().replace(day=1))
            data["month_stats"] = {"collections": records.count(), "weight_kg": _kg(records)}
        elif user.role == Role.WASTE_COLLECTOR:
            mine = scoping.collection_requests(user)
            data["tasks"] = CollectionRequestSerializer(
                mine.filter(status__in=CollectionRequest.OPEN_STATUSES + ("COLLECTED",)).order_by("-created_at"), many=True, context=ctx).data
            data["completed_today"] = mine.filter(status__in=["TRANSFERRED", "COMPLETED"], collected_at__date=timezone.localdate()).count()
            records = scoping.collection_records(user)
            today = timezone.localdate()
            today_records = records.filter(collected_at__date=today)
            week_records = records.filter(collected_at__date__gte=today - timedelta(days=6))
            data["stats"] = {
                "kg_today": _kg(today_records),
                "collections_week": week_records.count(),
                "kg_week": _kg(week_records),
                "collections_total": records.count(),
            }
            data["main_bins"] = BinSerializer(scoping.bins(user).filter(category="MAIN", is_active=True), many=True, context=ctx).data
            data["zones"] = [{"id": z.id, "code": z.code, "name": z.name} for z in scoping.zones(user)]
        elif user.role == Role.MAIN_BIN_MANAGER:
            data["main_bins"] = BinSerializer(scoping.bins(user).filter(is_active=True), many=True, context=ctx).data
            data["truck_requests"] = MainBinRequestSerializer(
                scoping.main_bin_requests(user).filter(status__in=MainBinCollectionRequest.OPEN_STATUSES + ("PICKED_UP",)), many=True, context=ctx).data
        elif user.role == Role.DRIVER:
            from apps.vehicles.api import VehicleSerializer

            data["vehicle"] = (VehicleSerializer(scoping.vehicles(user), many=True).data or [None])[0]
            trips = scoping.main_bin_requests(user)
            data["assignments"] = MainBinRequestSerializer(
                trips.filter(status__in=["ASSIGNED", "ACCEPTED", "ON_ROUTE", "PICKED_UP"]).order_by("assigned_at", "created_at"),
                many=True, context=ctx).data
            # Finished today: shown as "Completed" (read-only) so the driver sees which pickups are done.
            data["completed_assignments"] = MainBinRequestSerializer(
                trips.filter(status__in=["DELIVERED", "COMPLETED"], completed_at__date=timezone.localdate()).order_by("-completed_at"),
                many=True, context=ctx).data
        return Response(data)


@extend_schema(responses=OpenApiTypes.OBJECT, tags=["dashboard"])
class MapFeaturesView(APIView):
    """GeoJSON-like features filtered by role; household locations only for authorised roles."""

    def get(self, request):
        user = request.user
        params = request.query_params
        features = []

        bins = scoping.bins(user).filter(is_active=True, latitude__isnull=False)
        if params.get("zone"):
            bins = bins.filter(zone_id=params["zone"])
        if params.get("waste_type"):
            bins = bins.filter(waste_type=params["waste_type"])
        if params.get("status"):
            bins = bins.filter(status=params["status"])
        for b in bins.select_related("household", "collection_point"):
            features.append({
                "type": "main_bin" if b.category == "MAIN" else "household_bin",
                "id": b.id, "code": b.code, "lat": float(b.latitude), "lng": float(b.longitude), "waste_type": b.waste_type,
                "status": b.status, "color": b.color_state, "fill": float(b.fill_level_percent), "weight": float(b.current_weight_kg),
                "label": str(b.collection_point) if b.category == "MAIN" else (b.household.name if b.household_id else b.code),
            })

        features.extend(self._households(user, params))

        if user.is_monitor_role or user.role in (Role.ZONE_MANAGER, Role.WASTE_COLLECTOR):
            requests = scoping.collection_requests(user).filter(status__in=CollectionRequest.OPEN_STATUSES, household__latitude__isnull=False)
            if params.get("collection_status"):
                requests = requests.filter(status=params["collection_status"])
            for r in requests.select_related("household"):
                features.append({"type": "collection_request", "id": r.id, "code": r.code, "lat": float(r.household.latitude),
                                 "lng": float(r.household.longitude), "status": r.status, "label": r.household.name})

        if user.is_monitor_role or user.role == Role.ZONE_MANAGER:
            for z in scoping.zones(user).exclude(boundary_geojson__isnull=True):
                features.append({"type": "zone", "id": z.id, "code": z.code, "label": z.name, "geometry": z.boundary_geojson})
            # live locations only for users who opted in (prompt §18)
            from apps.accounts.models import User

            zone_ids = scoping.zone_ids_for(user)
            collectors = User.objects.filter(role=Role.WASTE_COLLECTOR, is_active=True, profile__location_sharing_enabled=True,
                                             profile__last_known_latitude__isnull=False)
            if zone_ids is not None:
                collectors = collectors.filter(zone_assignments__zone_id__in=zone_ids, zone_assignments__is_active=True).distinct()
            for c in collectors.select_related("profile"):
                features.append({"type": "collector", "id": c.id, "label": c.display_name, "lat": float(c.profile.last_known_latitude),
                                 "lng": float(c.profile.last_known_longitude), "at": c.profile.last_location_at})
            vehicles = scoping.vehicles(user).filter(last_latitude__isnull=False)
            if params.get("vehicle_status"):
                vehicles = vehicles.filter(status=params["vehicle_status"])
            for v in vehicles:
                features.append({"type": "vehicle", "id": v.id, "label": v.registration_number, "status": v.status,
                                 "lat": float(v.last_latitude), "lng": float(v.last_longitude), "at": v.last_location_at})
        households = scoping.households(user)
        if params.get("zone"):
            households = households.filter(zone_id=params["zone"])
        return Response({"features": features, "summary": {
            "households": households.count(), "households_without_location": households.filter(latitude__isnull=True).count(),
        }})

    COLOR_RANK = {"red": 3, "orange": 2, "gray": 1, "green": 0}

    @staticmethod
    def _location_path(hh):
        v = hh.village  # village -> cell -> sector -> district (loaded by scoping.households)
        if v is None:
            return ""
        return " / ".join([v.name, v.cell.name, v.cell.sector.name, v.cell.sector.district.name])

    def _households(self, user, params):
        """Homes on the map, with their bins, open collection request and responsible collector."""
        from apps.bins.models import Bin

        households = scoping.households(user).filter(latitude__isnull=False)
        if params.get("zone"):
            households = households.filter(zone_id=params["zone"])
        households = list(households)
        bins_by_hh = {}
        for b in (Bin.objects.filter(household__in=households, is_active=True)
                  .select_related("assigned_collector").order_by("waste_type", "code")):
            bins_by_hh.setdefault(b.household_id, []).append(b)
        open_requests = {r.household_id: r for r in CollectionRequest.objects.filter(
            household__in=households, status__in=CollectionRequest.OPEN_STATUSES).select_related("assigned_collector").order_by("created_at")}
        show_contact = user.is_monitor_role or user.role in (Role.ZONE_MANAGER, Role.WASTE_COLLECTOR, Role.HOUSEHOLD)
        out = []
        for hh in households:
            bins = bins_by_hh.get(hh.id, [])
            if params.get("waste_type") or params.get("status"):  # bin filters: keep homes with a matching bin
                if not any((not params.get("waste_type") or b.waste_type == params["waste_type"])
                           and (not params.get("status") or b.status == params["status"]) for b in bins):
                    continue
            req = open_requests.get(hh.id)
            if params.get("collection_status") and (req is None or req.status != params["collection_status"]):
                continue
            colors = [b.color_state for b in bins] or ["gray"]
            out.append({
                "type": "household", "id": hh.id, "code": hh.code, "label": hh.name, "lat": float(hh.latitude), "lng": float(hh.longitude),
                "status": hh.status, "zone": hh.zone.name, "address": hh.address_line, "location": self._location_path(hh),
                "representative": hh.representative_name, "phone": hh.contact_number if show_contact else None,
                "color": max(colors, key=self.COLOR_RANK.get),
                "bins": [{"id": b.id, "code": b.code, "waste_type": b.waste_type, "fill": float(b.fill_level_percent),
                          "weight": float(b.current_weight_kg), "status": b.status, "color": b.color_state,
                          "collector": b.assigned_collector.display_name if b.assigned_collector_id else None} for b in bins],
                "open_request": {"id": req.id, "code": req.code, "status": req.status,
                                 "collector": req.assigned_collector.display_name if req.assigned_collector_id else None} if req else None,
            })
        return out
