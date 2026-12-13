from django.contrib import admin
from .models import (
    AdminActionLog,
    Besin,
    BesinAlias,
    BesinAramaIhtiyaci,
    BesinAramaLog,
    BesinKaliteBayragi,
    BesinKaynakKaydi,
    BesinPorsiyon,
    Icerik,
    Kategori,
    Rozet,
    Yorum,
)

admin.site.register(Kategori)


class BesinPorsiyonInline(admin.TabularInline):
    model = BesinPorsiyon
    extra = 0
    fields = ('isim', 'gram_esdegeri', 'varsayilan', 'sira')
    ordering = ('sira', 'id')


class BesinAliasInline(admin.TabularInline):
    model = BesinAlias
    extra = 0
    fields = ('isim', 'normalized', 'source')
    readonly_fields = ('normalized',)


class BesinKaliteBayragiInline(admin.TabularInline):
    model = BesinKaliteBayragi
    extra = 0
    fields = ('severity', 'code', 'detail', 'source', 'status', 'updated_at')
    readonly_fields = ('severity', 'code', 'detail', 'source', 'updated_at')
    ordering = ('-severity', 'code')


@admin.register(Besin)
class BesinAdmin(admin.ModelAdmin):
    list_display = ('isim', 'marka', 'kalori_100g', 'is_verified', 'quality_score', 'quality_status', 'source_type', 'updated_at')
    list_filter = ('is_verified', 'quality_status', 'source_type')
    search_fields = ('isim', 'isim_ingilizce', 'marka', 'barkod', 'kaynak_id')
    readonly_fields = ('updated_at',)
    inlines = (BesinPorsiyonInline, BesinAliasInline, BesinKaliteBayragiInline)


@admin.register(BesinPorsiyon)
class BesinPorsiyonAdmin(admin.ModelAdmin):
    list_display = ('besin', 'isim', 'gram_esdegeri', 'varsayilan', 'sira')
    list_filter = ('varsayilan',)
    search_fields = ('besin__isim', 'besin__marka', 'isim')
    ordering = ('besin__isim', 'sira', 'id')


@admin.register(BesinAlias)
class BesinAliasAdmin(admin.ModelAdmin):
    list_display = ('isim', 'besin', 'source', 'normalized', 'created_at')
    list_filter = ('source',)
    search_fields = ('isim', 'normalized', 'besin__isim', 'besin__marka')
    readonly_fields = ('normalized', 'created_at')


@admin.register(BesinKaynakKaydi)
class BesinKaynakKaydiAdmin(admin.ModelAdmin):
    list_display = ('isim', 'marka', 'source_type', 'source_id', 'quality_score', 'quality_status', 'durum', 'submitted_from', 'besin', 'updated_at')
    list_filter = ('source_type', 'quality_status', 'durum', 'submitted_from')
    search_fields = ('isim', 'marka', 'source_id', 'barkod', 'besin__isim')
    readonly_fields = ('raw_payload', 'normalized_payload', 'quality_issues', 'created_at', 'updated_at')
    raw_id_fields = ('besin', 'submitted_by', 'reviewed_by')
    actions = ['promote_selected', 'reject_selected', 'mark_needs_review', 'recompute_quality_selected']

    @admin.action(description="Seçilen staged kayıtları Besin olarak canlıya al")
    def promote_selected(self, request, queryset):
        from posts.besin_sources import promote_source_records
        stats = promote_source_records(queryset=queryset, min_score=85, reviewed_by=request.user)
        self.message_user(
            request,
            f"İşlem tamamlandı. Toplam: {stats['toplam']}, Aktarılan (Yeni): {stats['aktarilan']}, "
            f"Bağlanan (Mevcut): {stats['baglanan']}, Atlanan: {stats['atlanan']}"
        )

    @admin.action(description="Seçilen kayıtları reddedildi olarak işaretle")
    def reject_selected(self, request, queryset):
        from django.utils import timezone
        count = queryset.update(durum='rejected', reviewed_by=request.user, reviewed_at=timezone.now())
        self.message_user(request, f"{count} kayıt reddedildi olarak güncellendi.")

    @admin.action(description="Seçilen kayıtları inceleme gerekiyor olarak işaretle")
    def mark_needs_review(self, request, queryset):
        from django.utils import timezone
        count = queryset.update(durum='needs_review', reviewed_by=request.user, reviewed_at=timezone.now())
        self.message_user(request, f"{count} kayıt inceleme gerekiyor olarak güncellendi.")

    @admin.action(description="Seçilen kayıtların kalite skorlarını yeniden hesapla")
    def recompute_quality_selected(self, request, queryset):
        from posts.besin_quality import quality_result_for_record
        count = 0
        for record in queryset:
            if record.normalized_payload:
                res = quality_result_for_record(record.normalized_payload)
                record.quality_score = res['score']
                record.quality_status = res['status']
                record.quality_issues = res['issues']
                if record.durum in ('staged', 'needs_review'):
                    record.durum = 'needs_review' if res['status'] == 'needs_review' else 'staged'
                record.save()
                count += 1
        self.message_user(request, f"{count} kayıt için kalite skoru yeniden hesaplandı.")


@admin.register(BesinAramaIhtiyaci)
class BesinAramaIhtiyaciAdmin(admin.ModelAdmin):
    list_display = (
        'representative_query', 'normalized_query', 'search_count', 
        'unique_users', 'avg_result_count', 'durum', 'last_searched_at', 'linked_besin'
    )
    list_filter = ('durum', 'last_searched_at')
    search_fields = ('normalized_query', 'representative_query')
    list_editable = ('durum',)
    readonly_fields = (
        'normalized_query', 'search_count', 'unique_users', 
        'avg_result_count', 'first_searched_at', 'last_searched_at', 'created_at', 'updated_at'
    )
    ordering = ('-search_count',)
    raw_id_fields = ('linked_besin', 'linked_kaynak')
    actions = ['mark_ignored', 'mark_staged']

    @admin.action(description="Seçilen ihtiyaçları yok sayıldı olarak işaretle")
    def mark_ignored(self, request, queryset):
        count = queryset.update(durum='ignored')
        self.message_user(request, f"{count} ihtiyaç yok sayıldı olarak güncellendi.")

    @admin.action(description="Seçilen ihtiyaçları staged (beklemede) olarak işaretle")
    def mark_staged(self, request, queryset):
        count = queryset.update(durum='staged')
        self.message_user(request, f"{count} ihtiyaç staged olarak güncellendi.")


@admin.register(BesinKaliteBayragi)
class BesinKaliteBayragiAdmin(admin.ModelAdmin):
    list_display = ('besin', 'severity', 'code', 'status', 'updated_at')
    list_filter = ('severity', 'code', 'status')
    search_fields = ('besin__isim', 'besin__marka', 'code', 'detail')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(BesinAramaLog)
class BesinAramaLogAdmin(admin.ModelAdmin):
    list_display = ('query', 'result_count', 'top_result', 'source', 'user', 'created_at')
    list_filter = ('source', 'created_at')
    search_fields = ('query', 'normalized_query')
    readonly_fields = ('query', 'normalized_query', 'result_count', 'top_result', 'source', 'user', 'created_at')


@admin.register(Icerik)
class IcerikAdmin(admin.ModelAdmin):
    list_display = ('baslik', 'tur', 'durum', 'yazar', 'kategori', 'tarih')
    list_filter = ('tur', 'durum', 'kategori')
    search_fields = ('baslik', 'yazi', 'yazar__username', 'yazar__email')
    readonly_fields = ('slug', 'durum_guncelleyen', 'durum_guncelleme_tarihi')


@admin.register(Yorum)
class YorumAdmin(admin.ModelAdmin):
    list_display = ('id', 'icerik', 'yazar', 'durum', 'tarih')
    list_filter = ('durum', 'tarih')
    search_fields = ('mesaj', 'yazar__username', 'icerik__baslik')
    readonly_fields = ('durum_guncelleyen', 'durum_guncelleme_tarihi')


@admin.register(AdminActionLog)
class AdminActionLogAdmin(admin.ModelAdmin):
    list_display = ('tarih', 'actor', 'action', 'target_model', 'target_id', 'ip_adresi')
    list_filter = ('action', 'tarih')
    search_fields = ('actor__username', 'target_label', 'target_model', 'target_id')
    readonly_fields = ('actor', 'action', 'target_model', 'target_id', 'target_label', 'metadata', 'ip_adresi', 'user_agent', 'tarih')
    ordering = ('-tarih',)


@admin.register(Rozet)
class RozetAdmin(admin.ModelAdmin):
    list_display = ('isim', 'key', 'ikon', 'hedef_soru', 'hedef_yorum', 'hedef_begeni', 'aktif', 'sira')
    list_editable = ('aktif', 'sira')
    search_fields = ('isim', 'key')
