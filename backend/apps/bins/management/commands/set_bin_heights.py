"""Set the internal depth (sensor to floor) of all active bins by category.

    python manage.py set_bin_heights                         # household 150 cm, main 400 cm
    python manage.py set_bin_heights --household 150 --main 400
    python manage.py set_bin_heights --dry-run

The fill level is computed from this depth (fill = (depth - distance) / depth), so the ESP32 firmware
(config.h BIN_HEIGHT_CM) and the Wokwi diagrams must use the same values.
"""
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.audit.services import audit
from apps.bins.models import Bin


class Command(BaseCommand):
    help = "Set the depth (height_cm) of all active household and main bins."

    def add_arguments(self, parser):
        parser.add_argument("--household", type=Decimal, default=Decimal("150"))
        parser.add_argument("--main", type=Decimal, default=Decimal("400"))
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **opts):
        targets = {"HOUSEHOLD": opts["household"], "MAIN": opts["main"]}
        changed = []
        with transaction.atomic():
            for b in Bin.objects.select_for_update().filter(is_active=True, category__in=targets).order_by("code"):
                new = targets[b.category]
                if b.height_cm != new:
                    changed.append((b.code, b.category, b.height_cm, new))
                    if not opts["dry_run"]:
                        old = b.height_cm
                        b.height_cm = new
                        b.save(update_fields=["height_cm", "updated_at"])
                        audit("bin.height_changed", obj=b, changes={"height_cm": [str(old), str(new)]})
            if opts["dry_run"]:
                transaction.set_rollback(True)
        for code, cat, old, new in changed:
            self.stdout.write(f"{code:<12} {cat:<10} {old} cm -> {new} cm")
        verb = "would change" if opts["dry_run"] else "changed"
        self.stdout.write(self.style.SUCCESS(f"{len(changed)} bin(s) {verb}. Household {targets['HOUSEHOLD']} cm, main {targets['MAIN']} cm."))
