from django.core.management.base import BaseCommand

from posts.models import Besin, OgunKaydi


STALE_WASPCO_IDS = {
    # IDs from the reverted OpenFoodFacts-based seed. These either duplicate a
    # now verified official Waspco row or do not have a complete official label.
    '8682125461397': '8682125461009',
    '8682125461113': '86821254611130',
    '8682125461403': '8682124443121',
    '8682125461410': '8682124443122',
    '8682125461427': '8682125462232',
    '8682125461052': '8682124443110',
    '8682125461212': None,
}


class Command(BaseCommand):
    help = (
        'Remove stale Waspco seed rows introduced by the reverted OFF-based import. '
        'Dry-run by default; pass --apply to delete unused stale rows.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Delete stale Waspco rows that are not referenced by meal records.',
        )

    def handle(self, *args, **options):
        apply = options['apply']
        deleted = 0
        skipped_used = 0
        missing = 0
        stale_found = 0

        for stale_id, replacement_id in STALE_WASPCO_IDS.items():
            stale = Besin.objects.filter(kaynak_id=stale_id).first()
            if stale is None:
                missing += 1
                continue

            stale_found += 1
            meal_count = OgunKaydi.objects.filter(besin=stale).count()
            replacement_exists = bool(
                replacement_id and Besin.objects.filter(kaynak_id=replacement_id).exists()
            )

            if meal_count:
                skipped_used += 1
                self.stdout.write(
                    self.style.WARNING(
                        f'skip used stale_id={stale_id} meals={meal_count} '
                        f'replacement={replacement_id or "-"} replacement_exists={replacement_exists}'
                    )
                )
                continue

            if apply:
                stale.delete()
                deleted += 1
                self.stdout.write(
                    self.style.SUCCESS(
                        f'deleted stale_id={stale_id} replacement={replacement_id or "-"}'
                    )
                )
            else:
                self.stdout.write(
                    f'[DRY-RUN] delete stale_id={stale_id} replacement={replacement_id or "-"} '
                    f'replacement_exists={replacement_exists}'
                )

        mode = 'APPLY' if apply else 'DRY-RUN'
        self.stdout.write(
            f'{mode} tamamlandi -> stale_found {stale_found}, deleted {deleted}, '
            f'skipped_used {skipped_used}, missing {missing}'
        )
