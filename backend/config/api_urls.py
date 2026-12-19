from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from apps.accounts import views as accounts
from apps.audit.api import AuditLogViewSet
from apps.bins.api import BinViewSet, MainBinViewSet, MainCollectionPointViewSet
from apps.collections.api import (
    CollectionRecordViewSet, CollectionRequestViewSet, CollectionScheduleViewSet, MainBinRequestViewSet,
)
from apps.complaints.api import ComplaintViewSet
from apps.core.api import SystemSettingViewSet
from apps.dashboard.api import DashboardSummaryView, MapFeaturesView
from apps.households.api import HouseholdMemberViewSet, HouseholdRegistrationViewSet, HouseholdViewSet
from apps.iot.api import (
    DeviceEventViewSet, IoTDeviceViewSet, SensorReadingViewSet, SensorViewSet, SimulateView, StatusIngestView, TelemetryIngestView,
)
from apps.iot.esp_fleet_api import EspFleetLevelView, EspFleetStartView, EspFleetStopView, EspFleetView
from apps.iot.simulation_api import (
    SimulationResetView, SimulationResultViewSet, SimulationRunView, SimulationRunViewSet, SimulationSensorsView,
    SimulationSessionStartView, SimulationSessionStopView, SimulationSessionView,
)
from apps.locations import api as locations
from apps.notifications.api import NotificationViewSet
from apps.reports import api as reports
from apps.transfers.api import WasteTransferViewSet
from apps.vehicles.api import DisposalFacilityViewSet, DriverViewSet, VehicleAssignmentViewSet, VehicleViewSet
from apps.zones.api import ZoneAssignmentViewSet, ZoneViewSet
from apps.billing.api import BillingSummaryView, MonthlyBillViewSet, PaymentViewSet
from apps.core.api import HealthView

router = DefaultRouter()
router.register("users", accounts.UserViewSet, basename="user")
router.register("locations/provinces", locations.ProvinceViewSet)
router.register("locations/districts", locations.DistrictViewSet)
router.register("locations/sectors", locations.SectorViewSet)
router.register("locations/cells", locations.CellViewSet)
router.register("locations/villages", locations.VillageViewSet)
router.register("zones", ZoneViewSet, basename="zone")
router.register("zone-assignments", ZoneAssignmentViewSet, basename="zone-assignment")
router.register("households", HouseholdViewSet, basename="household")
router.register("household-members", HouseholdMemberViewSet, basename="household-member")
router.register("household-registrations", HouseholdRegistrationViewSet, basename="household-registration")
router.register("bins", BinViewSet, basename="bin")
router.register("main-bins", MainBinViewSet, basename="main-bin")
router.register("collection-points", MainCollectionPointViewSet, basename="collection-point")
router.register("iot/devices", IoTDeviceViewSet, basename="iot-device")
router.register("iot/simulation/runs", SimulationRunViewSet, basename="iot-simulation-run")
router.register("iot/simulation/results", SimulationResultViewSet, basename="iot-simulation-result")
router.register("iot/sensors", SensorViewSet, basename="iot-sensor")
router.register("iot/readings", SensorReadingViewSet, basename="iot-reading")
router.register("iot/events", DeviceEventViewSet, basename="iot-event")
router.register("collections/requests", CollectionRequestViewSet, basename="collection-request")
router.register("collections/records", CollectionRecordViewSet, basename="collection-record")
router.register("collections/schedules", CollectionScheduleViewSet, basename="collection-schedule")
router.register("collections/main-bin-requests", MainBinRequestViewSet, basename="main-bin-request")
router.register("transfers", WasteTransferViewSet, basename="transfer")
router.register("vehicles", VehicleViewSet, basename="vehicle")
router.register("drivers", DriverViewSet, basename="driver")
router.register("vehicle-assignments", VehicleAssignmentViewSet, basename="vehicle-assignment")
router.register("facilities", DisposalFacilityViewSet, basename="facility")
router.register("notifications", NotificationViewSet, basename="notification")
router.register("complaints", ComplaintViewSet, basename="complaint")
router.register("audit-logs", AuditLogViewSet, basename="audit-log")
router.register("settings", SystemSettingViewSet, basename="setting")
router.register("billing/bills", MonthlyBillViewSet, basename="bill")
router.register("billing/payments", PaymentViewSet, basename="payment")

auth_patterns = [
    path("register/", accounts.RegisterView.as_view(), name="auth-register"),
    path("register/options/", accounts.RegisterOptionsView.as_view(), name="auth-register-options"),
    path("registration/", accounts.MyRegistrationView.as_view(), name="auth-registration"),
    path("login/", accounts.LoginView.as_view(), name="auth-login"),
    path("logout/", accounts.LogoutView.as_view(), name="auth-logout"),
    path("refresh/", TokenRefreshView.as_view(), name="auth-refresh"),
    path("profile/", accounts.ProfileView.as_view(), name="auth-profile"),
    path("change-password/", accounts.ChangePasswordView.as_view(), name="auth-change-password"),
    path("password-reset/", accounts.PasswordResetRequestView.as_view(), name="auth-password-reset"),
    path("password-reset/confirm/", accounts.PasswordResetConfirmView.as_view(), name="auth-password-reset-confirm"),
    path("location/", accounts.LocationView.as_view(), name="auth-location"),
]

report_patterns = [
    path("waste/", reports.WasteReportView.as_view(), name="report-waste"),
    path("collections/", reports.CollectionReportView.as_view(), name="report-collections"),
    path("zones/", reports.ZoneReportView.as_view(), name="report-zones"),
    path("iot/", reports.IoTReportView.as_view(), name="report-iot"),
    path("main-bins/", reports.MainBinReportView.as_view(), name="report-main-bins"),
    path("households/", reports.HouseholdReportView.as_view(), name="report-households"),
    path("reconciliation/", reports.ReconciliationReportView.as_view(), name="report-reconciliation"),
]

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("billing/summary/", BillingSummaryView.as_view(), name="billing-summary"),
    path("auth/", include(auth_patterns)),
    path("reports/", include(report_patterns)),
    path("dashboard/summary/", DashboardSummaryView.as_view(), name="dashboard-summary"),
    path("map/features/", MapFeaturesView.as_view(), name="map-features"),
    path("iot/ingest/", TelemetryIngestView.as_view(), name="iot-ingest"),
    path("iot/ingest/status/", StatusIngestView.as_view(), name="iot-ingest-status"),
    path("iot/simulate/", SimulateView.as_view(), name="iot-simulate"),
    path("iot/simulation/sensors/", SimulationSensorsView.as_view(), name="iot-simulation-sensors"),
    path("iot/simulation/run/", SimulationRunView.as_view(), name="iot-simulation-run-create"),
    path("iot/simulation/reset/", SimulationResetView.as_view(), name="iot-simulation-reset"),
    path("iot/simulation/session/", SimulationSessionView.as_view(), name="iot-simulation-session"),
    path("iot/simulation/session/start/", SimulationSessionStartView.as_view(), name="iot-simulation-session-start"),
    path("iot/simulation/session/stop/", SimulationSessionStopView.as_view(), name="iot-simulation-session-stop"),
    path("iot/esp-fleet/", EspFleetView.as_view(), name="iot-esp-fleet"),
    path("iot/esp-fleet/start/", EspFleetStartView.as_view(), name="iot-esp-fleet-start"),
    path("iot/esp-fleet/stop/", EspFleetStopView.as_view(), name="iot-esp-fleet-stop"),
    path("iot/esp-fleet/level/", EspFleetLevelView.as_view(), name="iot-esp-fleet-level"),
    path("", include(router.urls)),
]
