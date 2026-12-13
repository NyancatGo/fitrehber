"""Sonuçsuz veya zayıf aramaları BesinAramaIhtiyaci tablosunda toplar/agrege eder.

Kullanım:
    python manage.py aggregate_arama_ihtiyaclari
    python manage.py aggregate_arama_ihtiyaclari --since 2026-01-01
    python manage.py aggregate_arama_ihtiyaclari --min-count 5
    python manage.py aggregate_arama_ihtiyaclari --dry-run
"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Avg, Min, Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from posts.models import BesinAramaLog, BesinAramaIhtiyaci


class Command(BaseCommand):
    help = "Zayıf veya sonuçsuz aramaları BesinAramaIhtiyaci modelinde toplar."

    def add_arguments(self, parser):
        parser.add_argument(
            '--since',
            type=str,
            default=None,
            help="Yalnızca belirtilen ISO tarihinden sonraki aramaları işle (örn: 2026-06-18 veya 2026-06-18T22:00:00).",
        )
        parser.add_argument(
            '--min-count',
            type=int,
            default=3,
            help="İhtiyaç kaydı oluşturmak için gereken minimum arama sayısı (varsayılan: 3).",
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help="Veritabanına yazmadan sadece raporla.",
        )

    def handle(self, *args, **options):
        since_str = options.get('since')
        min_count = options.get('min_count')
        dry_run = options.get('dry_run')

        if min_count <= 0:
            raise CommandError("--min-count pozitif bir tam sayı olmalıdır.")

        since = None
        if since_str:
            since = parse_datetime(since_str)
            if not since:
                # Sadece tarih girildiyse (YYYY-MM-DD) saat ekle
                if len(since_str) == 10:
                    since = parse_datetime(f"{since_str}T00:00:00")
            if not since:
                raise CommandError("--since geçerli bir ISO tarih formatında olmalıdır (YYYY-MM-DD veya YYYY-MM-DDTHH:MM:SS).")
            if timezone.is_naive(since):
                since = timezone.make_aware(since, timezone.get_default_timezone())

        # result_count <= 2 olan sorguları filtrele. --since yalnızca hangi
        # sorguların yeniden hesaplanacağını belirler; sayılar daima tüm
        # geçmişten hesaplanır ki incremental çalıştırma mevcut toplamları
        # yanlışlıkla küçültmesin.
        all_logs_qs = BesinAramaLog.objects.filter(result_count__lte=2)
        candidate_qs = all_logs_qs
        if since:
            candidate_qs = candidate_qs.filter(created_at__gte=since)

        candidate_queries = candidate_qs.values_list('normalized_query', flat=True).distinct()
        logs_qs = all_logs_qs.filter(normalized_query__in=candidate_queries)

        # normalized_query bazında grupla
        grouped = (
            logs_qs
            .values('normalized_query')
            .annotate(
                total_searches=Count('id'),
                distinct_users=Count('user', distinct=True),
                avg_results=Avg('result_count'),
                first_search=Min('created_at'),
                last_search=Max('created_at')
            )
        )

        stats = {'toplam': 0, 'yeni': 0, 'guncellenen': 0, 'atlanan': 0}

        for group in grouped:
            count = group['total_searches']
            normalized = group['normalized_query']

            if count < min_count:
                stats['atlanan'] += 1
                continue

            # En sık aranan ham metni (representative_query) bul
            rep_query_val = (
                all_logs_qs
                .filter(normalized_query=normalized)
                .values('query')
                .annotate(qcount=Count('id'))
                .order_by('-qcount', '-created_at')
                .first()
            )
            representative_query = rep_query_val['query'] if rep_query_val else normalized

            stats['toplam'] += 1

            if not dry_run:
                obj, created = BesinAramaIhtiyaci.objects.get_or_create(
                    normalized_query=normalized,
                    defaults={
                        'representative_query': representative_query,
                        'search_count': count,
                        'unique_users': group['distinct_users'],
                        'avg_result_count': group['avg_results'],
                        'first_searched_at': group['first_search'],
                        'last_searched_at': group['last_search'],
                        'durum': 'new',
                    }
                )
                if created:
                    stats['yeni'] += 1
                else:
                    obj.search_count = count
                    obj.unique_users = group['distinct_users']
                    obj.avg_result_count = group['avg_results']
                    obj.last_searched_at = group['last_search']
                    obj.representative_query = representative_query
                    obj.save()
                    stats['guncellenen'] += 1
            else:
                # Dry run durumunda mevcudiyet kontrolü
                exists = BesinAramaIhtiyaci.objects.filter(normalized_query=normalized).exists()
                if exists:
                    stats['guncellenen'] += 1
                else:
                    stats['yeni'] += 1

        label = "[DRY-RUN] " if dry_run else ""
        self.stdout.write(self.style.SUCCESS(
            f"{label}Tamamlandı -> Toplam İşlenen: {stats['toplam']}, Yeni: {stats['yeni']}, "
            f"Güncellenen: {stats['guncellenen']}, Eşik Altı Atlanan: {stats['atlanan']}"
        ))
