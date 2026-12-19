"""Bin measurement maths, status derivation and household bin provisioning."""
import logging
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from apps.audit.services import audit
from apps.core.models import get_setting

from .models import WORKFLOW_STATUSES, Bin, BinAssignment, BinStatus, WasteType

logger = logging.getLogger("ecosmart.bins")

HUNDRED = Decimal("100")
TWO_PLACES = Decimal("0.01")


def q2(value):
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


# --------------------------------------------------------------------- maths
def compute_fill_level(bin_height_cm, measured_distance_cm):
    """fill % = (height - distance) / height * 100, clamped to [0, 100] (prompt §8)."""
    height = Decimal(str(bin_height_cm))
    distance = Decimal(str(measured_distance_cm))
    if height <= 0:
        raise ValueError("Bin height must be positive")
    level = (height - distance) / height * HUNDRED
    return q2(min(max(level, Decimal("0")), HUNDRED))


def compute_weight_utilization(current_weight_kg, max_weight_kg):
    """weight utilisation % = current / max * 100. NOT clamped: >100 means overload."""
    maximum = Decimal(str(max_weight_kg))
    if maximum <= 0:
        raise ValueError("Maximum weight must be positive")
    return q2(Decimal(str(current_weight_kg)) / maximum * HUNDRED)


@dataclass(frozen=True)
class Thresholds:
    empty: Decimal
    filling: Decimal
    almost_full: Decimal
    full: Decimal


def get_thresholds():
    return Thresholds(
        empty=get_setting("bin.threshold.empty"),
        filling=get_setting("bin.threshold.filling"),
        almost_full=get_setting("bin.threshold.almost_full"),
        full=get_setting("bin.threshold.full"),
    )


def derive_level_status(fill_level, weight_utilization=None, thresholds=None):
    """Status from measurements.

    Fill level (volume) and weight utilisation are kept separate; the bin is considered
    as full as the *more constraining* of the two, so a bin of heavy waste that is not
    visually full still triggers collection before it is overloaded.
    """
    t = thresholds or get_thresholds()
    fill = Decimal(str(fill_level or 0))
    util = Decimal(str(weight_utilization)) if weight_utilization is not None else None
    level = max(fill, util) if util is not None else fill
    if level <= t.empty:
        return BinStatus.EMPTY
    if level >= t.full:
        return BinStatus.FULL
    if level >= t.almost_full:
        return BinStatus.ALMOST_FULL
    if level >= t.filling:
        return BinStatus.FILLING
    return BinStatus.NORMAL


# --------------------------------------------------------------------- state updates
def set_workflow_status(bin_obj, status):
    """Used by collection workflows (requested / assigned / collected)."""
    Bin.objects.filter(pk=bin_obj.pk).update(status=status, status_changed_at=timezone.now())
    bin_obj.status = status


def restore_level_status(bin_obj):
    """After a workflow ends without collecting (e.g. cancelled), fall back to the measured status."""
    bin_obj.refresh_from_db(fields=["level_status", "status"])
    set_workflow_status(bin_obj, bin_obj.level_status)


def mark_emptied(bin_obj, emptied_at, now=None):
    """The bin was emptied (household collection / truck pickup): show it as EMPTY (0 %, 0 kg) right away.

    ``bin_obj`` must be locked by the caller. Readings taken before ``emptied_at`` are ignored afterwards
    (see ``apply_valid_reading``), so a sensor message that was in flight cannot make the bin "full" again.
    The next fresh reading still verifies the bin (see ``collections.services.verify_after_collection``).
    If newer readings already arrived (offline confirmation synced late), they describe the real
    state and are kept. Returns True when the bin was reset.
    """
    now = now or timezone.now()
    bin_obj.last_collected_at = emptied_at
    bin_obj.status_changed_at = now
    fields = ["last_collected_at", "status_changed_at", "updated_at"]
    if bin_obj.last_reading_at and bin_obj.last_reading_at > emptied_at:
        bin_obj.status = bin_obj.level_status
        bin_obj.save(update_fields=fields + ["status"])
        return False
    bin_obj.current_weight_kg = Decimal("0")
    bin_obj.fill_level_percent = Decimal("0")
    bin_obj.weight_utilization_percent = Decimal("0")
    bin_obj.level_status = BinStatus.EMPTY
    bin_obj.status = BinStatus.EMPTY
    bin_obj.save(update_fields=fields + ["current_weight_kg", "fill_level_percent", "weight_utilization_percent", "level_status", "status"])
    transaction.on_commit(lambda: notify_device_emptied(bin_obj.pk))
    return True


def notify_device_emptied(bin_pk):
    """Tell the bin's IoT node it was emptied (simulators reset their level; real nodes just report now)."""
    from apps.iot.models import IoTDevice, VirtualSensorState

    device = IoTDevice.objects.filter(bin_id=bin_pk, is_active=True).first()
    if device is None:
        return
    # Web "Sensor simulator": the virtual sensor's actual level becomes 0 %, so the next cycle reports an empty bin.
    VirtualSensorState.objects.filter(device=device).update(actual_fill_percent=Decimal("0"), sensor_reading="NOT_FULL")
    # Virtual ESP32 fleet (IoT monitoring): the server-side ESP32 node starts again from 0 %.
    from apps.iot.esp_fleet import on_bin_emptied

    on_bin_emptied(device)
    from django.conf import settings

    if getattr(settings, "MQTT_COMMANDS_ON_COLLECTION", True):
        import threading

        from apps.iot.services import publish_command

        # Never block the collector's request on the broker: publish in the background.
        threading.Thread(target=_publish_quietly, args=(publish_command, device), daemon=True).start()


def _publish_quietly(publish_command, device):
    from django.db import close_old_connections

    try:
        publish_command(device, "BIN_EMPTIED")
    except Exception:  # broker down etc.: the next real reading still updates the bin
        logger.warning("Could not send BIN_EMPTIED to %s", device.device_id, exc_info=True)
    finally:
        close_old_connections()


@transaction.atomic
def apply_valid_reading(bin_obj, reading):
    """Update a bin's latest state from an accepted SensorReading and fire workflows.

    Returns a dict describing what happened (used by tests and the ingestion result).
    """
    from apps.collections import services as collection_services
    from apps.notifications import services as notify

    locked = Bin.objects.select_for_update().get(pk=bin_obj.pk)
    previous_level = locked.level_status
    previous_status = locked.status

    if locked.last_collected_at and reading.recorded_at < locked.last_collected_at:
        # Measured before the bin was emptied (message in flight / buffered): it no longer describes the bin.
        reading.derived_status = derive_level_status(reading.fill_level_percent, reading.weight_utilization_percent)
        reading.save(update_fields=["derived_status"])
        bin_obj.refresh_from_db()
        return {"level_status": locked.level_status, "previous_level": previous_level, "request": None,
                "verified": False, "stale": True}

    if reading.weight_kg is not None:
        locked.current_weight_kg = reading.weight_kg
        locked.weight_utilization_percent = compute_weight_utilization(reading.weight_kg, locked.max_weight_kg)
    if reading.fill_level_percent is not None:
        locked.fill_level_percent = reading.fill_level_percent
    if reading.temperature_c is not None:
        locked.temperature_c = reading.temperature_c
    locked.last_reading_at = reading.recorded_at

    new_level = derive_level_status(locked.fill_level_percent, locked.weight_utilization_percent)
    locked.level_status = new_level
    reading.derived_status = new_level
    reading.save(update_fields=["derived_status"])

    outcome = {"level_status": new_level, "previous_level": previous_level, "request": None, "verified": False}

    if previous_status == BinStatus.COLLECTED or (
        locked.category == Bin.Category.HOUSEHOLD and locked.last_collected_at
        and collection_services.has_unverified_collection(locked)
    ):
        # First reading after a confirmed collection: this verifies the bin's real condition (prompt §10).
        outcome["verified"] = True
    if previous_status not in WORKFLOW_STATUSES:
        locked.status = new_level
    if locked.status != previous_status:
        locked.status_changed_at = timezone.now()
    locked.save()

    if outcome["verified"]:
        collection_services.verify_after_collection(locked, reading)

    if new_level == BinStatus.FULL:
        if locked.category == Bin.Category.HOUSEHOLD:
            outcome["request"] = collection_services.ensure_collection_request(locked, reading=reading)
        else:
            outcome["request"] = collection_services.ensure_main_bin_request(locked, reading=reading)
    elif new_level == BinStatus.ALMOST_FULL and previous_level != BinStatus.ALMOST_FULL:
        notify.bin_almost_full(locked)
    bin_obj.refresh_from_db()
    return outcome


def refresh_main_bin_from_ledger(main_bin):
    """Main bins without an IoT device derive their weight from the transfer ledger (documented fallback)."""
    if main_bin.device is not None and main_bin.device.is_active:
        return None
    with transaction.atomic():
        locked = Bin.objects.select_for_update().get(pk=main_bin.pk)
        previous_level = locked.level_status
        locked.current_weight_kg = locked.ledger_weight_kg
        locked.weight_utilization_percent = compute_weight_utilization(locked.ledger_weight_kg, locked.max_weight_kg)
        new_level = derive_level_status(Decimal("0"), locked.weight_utilization_percent)
        locked.level_status = new_level
        if locked.status not in WORKFLOW_STATUSES:
            locked.status = new_level
        locked.save()
    from apps.collections import services as collection_services
    from apps.notifications import services as notify

    if new_level == BinStatus.FULL:
        return collection_services.ensure_main_bin_request(locked, reading=None)
    if new_level == BinStatus.ALMOST_FULL and previous_level != BinStatus.ALMOST_FULL:
        notify.bin_almost_full(locked)
    return None


# --------------------------------------------------------------------- provisioning
DEFAULT_HOUSEHOLD_BIN = {"max_weight_kg": Decimal("40"), "height_cm": Decimal("60"), "volume_liters": Decimal("60")}


@transaction.atomic
def provision_household_bins(household, actor=None, waste_types=None, **overrides):
    """Create (or return existing) household bins: by default one perishable and one non-perishable."""
    created = []
    for waste_type in (waste_types or (WasteType.PERISHABLE, WasteType.NON_PERISHABLE)):
        existing = household.bins.filter(waste_type=waste_type, is_active=True).first()
        if existing:
            created.append(existing)
            continue
        params = {**DEFAULT_HOUSEHOLD_BIN, **overrides}
        bin_obj = Bin(
            category=Bin.Category.HOUSEHOLD,
            waste_type=waste_type,
            zone=household.zone,
            household=household,
            latitude=household.latitude,
            longitude=household.longitude,
            label=f"{household.name} – {WasteType(waste_type).label}",
            installed_at=timezone.localdate(),
            **params,
        )
        bin_obj.full_clean(exclude=["code"])
        bin_obj.save()
        BinAssignment.objects.create(bin=bin_obj, household=household, assigned_at=timezone.now(), assigned_by=actor, reason="Initial issue")
        audit("bin.provisioned", actor=actor, obj=bin_obj, changes={"household": household.code})
        created.append(bin_obj)
    return created


@transaction.atomic
def replace_household_bin(old_bin, actor=None, reason="Replacement"):
    """Decommission a household bin and issue a new one of the same type; the IoT device moves across."""
    if old_bin.category != Bin.Category.HOUSEHOLD:
        raise ValueError("Only household bins can be replaced with this operation")
    from apps.collections.models import CollectionRequest
    from apps.core.exceptions import BusinessRuleError

    if CollectionRequest.objects.filter(bin=old_bin, status__in=CollectionRequest.OPEN_STATUSES).exists():
        raise BusinessRuleError("Finish or cancel the open collection request before replacing this bin.")
    now = timezone.now()
    household = old_bin.household
    new_bin = Bin.objects.create(
        category=old_bin.category, waste_type=old_bin.waste_type, zone=old_bin.zone, household=household,
        latitude=old_bin.latitude, longitude=old_bin.longitude, label=old_bin.label,
        max_weight_kg=old_bin.max_weight_kg, height_cm=old_bin.height_cm, volume_liters=old_bin.volume_liters,
        installed_at=timezone.localdate(),
    )
    device = old_bin.device
    old_bin.is_active = False
    old_bin.decommissioned_at = now
    old_bin.status = BinStatus.MAINTENANCE
    old_bin.save()
    BinAssignment.objects.filter(bin=old_bin, unassigned_at__isnull=True).update(unassigned_at=now, reason=reason)
    BinAssignment.objects.create(bin=new_bin, household=household, assigned_at=now, assigned_by=actor, reason=reason)
    if device:
        device.bin = new_bin
        device.save(update_fields=["bin", "updated_at"])
    audit("bin.replaced", actor=actor, obj=new_bin, changes={"old_bin": old_bin.code, "reason": reason})
    return new_bin
