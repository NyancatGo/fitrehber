import csv
import json

from django.contrib import messages
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.models import BannedIP
from posts.models import (
    AdminActionLog,
    Besin,
    GuvenlikIhlali,
    Icerik,
    Kategori,
    Profil,
    Rozet,
    YAYIN_DURUMU_SECENEKLERI,
    Yorum,
)

from .audit import log_admin_action
from .forms import BannedIPForm, BesinForm, ExportForm, KategoriForm, RozetForm, StatusForm, TimeoutForm
from .permissions import (
    EXPORT_DATA,
    HARD_DELETE,
    MANAGE_FOODS,
    MANAGE_SECURITY,
    MANAGE_TAXONOMY,
    MANAGE_USERS,
    MODERATE_CONTENT,
    yonetim_required,
)
from .queries import comment_queryset, content_queryset, dashboard_metrics, food_queryset, recent_context, taxonomy_context, user_queryset
from .services import (
    delete_user,
    log_ip_ban_change,
    set_comment_status,
    set_content_status,
    set_user_active,
    set_user_ban,
    set_user_timeout,
)


PAGE_SIZE = 30


def _page(request, queryset, per_page=PAGE_SIZE):
    return Paginator(queryset, per_page).get_page(request.GET.get('sayfa') or 1)


def _handle_validation_error(request, exc):
    for message in getattr(exc, 'messages', [str(exc)]):
        messages.error(request, message)


def _safe_next(request, fallback):
    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return fallback


@yonetim_required()
def dashboard(request):
    context = {
        'active_nav': 'dashboard',
        'metrics': dashboard_metrics(),
        **recent_context(),
    }
    return render(request, 'yonetim/dashboard.html', context)


@yonetim_required(MANAGE_USERS)
def users(request):
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', 'hepsi')
    context = {
        'active_nav': 'users',
        'users': _page(request, user_queryset(query=query, status=status)),
        'q': query,
        'status': status,
        'now': timezone.now(),
    }
    return render(request, 'yonetim/users.html', context)


@yonetim_required(MANAGE_USERS)
def user_detail(request, user_id):
    from datetime import timedelta
    from django.db.models import Count
    from posts.models import Aktivite, GunlukAktivite
    
    target = get_object_or_404(User.objects.select_related('profil'), pk=user_id)
    profile, _created = Profil.objects.get_or_create(user=target)
    target.profil = profile
    
    now = timezone.now()
    
    # Istatistikler
    begenilenler = target.begendigi_yorumlar.all().select_related('icerik', 'yazar__profil').order_by('-tarih')
    kaydedilenler = target.kaydedilen_icerikler.all().select_related('yazar__profil', 'kategori').order_by('-tarih')
    
    toplam_icerik = Icerik.objects.filter(yazar=target).count()
    toplam_yorum = Yorum.objects.filter(yazar=target).count()
    toplam_kayit = kaydedilenler.count()
    toplam_begeni_yapilan = begenilenler.count()
    
    alinan_begeni = Yorum.objects.filter(yazar=target).aggregate(
        total=Count('begenenler', distinct=True)
    )['total'] or 0
    
    # Aktivite Haritasi (son 30 gun)
    today = timezone.localtime(now).date()
    join_date = timezone.localtime(target.date_joined).date()
    thirty_days_ago = today - timedelta(days=29)
    start_date = max(join_date, thirty_days_ago)
    days_to_show = (today - start_date).days + 1
    
    son_gunler = [today - timedelta(days=i) for i in range(days_to_show - 1, -1, -1)]
    
    aktiviteler_heatmap = GunlukAktivite.objects.filter(
        user=target, tarih__gte=son_gunler[0]
    ).values('tarih', 'sure_dk')
    aktivite_sozlugu = {a['tarih']: a['sure_dk'] for a in aktiviteler_heatmap}
    
    aylar_tr = {
        1: 'Oca', 2: 'Sub', 3: 'Mar', 4: 'Nis', 5: 'May', 6: 'Haz',
        7: 'Tem', 8: 'Agu', 9: 'Eyl', 10: 'Eki', 11: 'Kas', 12: 'Ara'
    }
    
    gunluk_veriler = []
    for tarih in son_gunler:
        sure = aktivite_sozlugu.get(tarih, 0)
        gunluk_veriler.append({
            'tarih': f"{tarih.day} {aylar_tr[tarih.month]}",
            'gun': tarih.day,
            'ay': aylar_tr[tarih.month],
            'sure': sure
        })
    
    toplam_sure = sum(d['sure'] for d in gunluk_veriler)
    bolen = len(gunluk_veriler) if gunluk_veriler else 1
    gunluk_ortalama = int(toplam_sure / bolen)
    
    # Son Aktiviteler
    son_aktiviteler = Aktivite.objects.filter(user=target).select_related('icerik', 'yorum').order_by('-tarih')[:30]

    context = {
        'active_nav': 'users',
        'target_user': target,
        'timeout_form': TimeoutForm(),
        'contents': Icerik.objects.filter(yazar=target).select_related('kategori').order_by('-tarih')[:12],
        'comments': Yorum.objects.filter(yazar=target).select_related('icerik').order_by('-tarih')[:12],
        'actions': AdminActionLog.objects.filter(target_model='auth.User', target_id=str(target.pk)).select_related('actor')[:12],
        'now': now,
        
        # Istatisik & Aktivite bilgileri
        'toplam_icerik': toplam_icerik,
        'toplam_yorum': toplam_yorum,
        'toplam_kayit': toplam_kayit,
        'toplam_begeni_yapilan': toplam_begeni_yapilan,
        'alinan_begeni': alinan_begeni,
        'gunluk_veriler': gunluk_veriler,
        'gunluk_ortalama': gunluk_ortalama,
        'son_aktiviteler': son_aktiviteler,
    }
    return render(request, 'yonetim/user_detail.html', context)


@yonetim_required(MANAGE_USERS)
@require_POST
def user_ban_toggle(request, user_id):
    target = get_object_or_404(User.objects.select_related('profil'), pk=user_id)
    profile, _created = Profil.objects.get_or_create(user=target)
    target.profil = profile
    try:
        is_banned = set_user_ban(request, target)
    except ValidationError as exc:
        _handle_validation_error(request, exc)
    else:
        messages.success(request, f"{target.username} {'banlandi' if is_banned else 'bani kaldirildi'}.")
    return redirect(_safe_next(request, reverse('yonetim:users')))


@yonetim_required(MANAGE_USERS)
@require_POST
def user_timeout(request, user_id):
    target = get_object_or_404(User.objects.select_related('profil'), pk=user_id)
    profile, _created = Profil.objects.get_or_create(user=target)
    target.profil = profile
    form = TimeoutForm(request.POST)
    if form.is_valid():
        try:
            timeout_until = set_user_timeout(request, target, form.cleaned_data['duration'])
        except ValidationError as exc:
            _handle_validation_error(request, exc)
        else:
            if timeout_until:
                messages.success(request, f"{target.username} susturuldu.")
            else:
                messages.success(request, f"{target.username} susturmasi kaldirildi.")
    else:
        messages.error(request, 'Gecersiz susturma formu.')
    return redirect(_safe_next(request, reverse('yonetim:user_detail', args=[target.pk])))


@yonetim_required(MANAGE_USERS)
@require_POST
def user_active_toggle(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    active = request.POST.get('active') == '1'
    try:
        set_user_active(request, target, active)
    except ValidationError as exc:
        _handle_validation_error(request, exc)
    else:
        messages.success(request, f"{target.username} {'aktiflestirildi' if active else 'devre disi birakildi'}.")
    return redirect(_safe_next(request, reverse('yonetim:users')))


@yonetim_required(HARD_DELETE)
@require_POST
def user_delete(request, user_id):
    target = get_object_or_404(User, pk=user_id)
    try:
        username = delete_user(request, target)
    except ValidationError as exc:
        _handle_validation_error(request, exc)
    else:
        messages.success(request, f"'{username}' kullanicisi ve tum verileri kalici olarak silindi.")
    return redirect(reverse('yonetim:users'))


@yonetim_required(MODERATE_CONTENT)
def contents(request):
    query = request.GET.get('q', '').strip()
    durum = request.GET.get('durum', '')
    tur = request.GET.get('tur', '')
    kategori = request.GET.get('kategori', '')
    context = {
        'active_nav': 'contents',
        'contents': _page(request, content_queryset(query=query, durum=durum, tur=tur, kategori=kategori)),
        'q': query,
        'durum': durum,
        'tur': tur,
        'kategori': kategori,
        'durumler': YAYIN_DURUMU_SECENEKLERI,
        'kategoriler': Kategori.objects.order_by('isim'),
        'status_form': StatusForm(),
    }
    return render(request, 'yonetim/contents.html', context)


@yonetim_required(MODERATE_CONTENT)
@require_POST
def content_status(request, content_id):
    content = get_object_or_404(Icerik, pk=content_id)
    form = StatusForm(request.POST)
    if form.is_valid():
        try:
            set_content_status(request, content, form.cleaned_data['durum'], form.cleaned_data['moderasyon_notu'])
        except ValidationError as exc:
            _handle_validation_error(request, exc)
        else:
            messages.success(request, 'Icerik durumu guncellendi.')
    else:
        messages.error(request, 'Gecersiz durum formu.')
    return redirect(_safe_next(request, reverse('yonetim:contents')))


@yonetim_required(MODERATE_CONTENT)
def comments(request):
    query = request.GET.get('q', '').strip()
    durum = request.GET.get('durum', '')
    context = {
        'active_nav': 'comments',
        'comments': _page(request, comment_queryset(query=query, durum=durum)),
        'q': query,
        'durum': durum,
        'durumler': YAYIN_DURUMU_SECENEKLERI,
        'status_form': StatusForm(),
    }
    return render(request, 'yonetim/comments.html', context)


@yonetim_required(MODERATE_CONTENT)
@require_POST
def comment_status(request, comment_id):
    comment = get_object_or_404(Yorum.objects.select_related('icerik'), pk=comment_id)
    form = StatusForm(request.POST)
    if form.is_valid():
        try:
            set_comment_status(request, comment, form.cleaned_data['durum'], form.cleaned_data['moderasyon_notu'])
        except ValidationError as exc:
            _handle_validation_error(request, exc)
        else:
            messages.success(request, 'Yorum durumu guncellendi.')
    else:
        messages.error(request, 'Gecersiz durum formu.')
    return redirect(_safe_next(request, reverse('yonetim:comments')))


@yonetim_required(MANAGE_TAXONOMY)
def taxonomy(request):
    if request.method == 'POST':
        kind = request.POST.get('kind')
        form = KategoriForm(request.POST) if kind == 'kategori' else RozetForm(request.POST)
        if form.is_valid():
            item = form.save()
            log_admin_action(request, 'taxonomy_change', target=item, metadata={'kind': kind, 'operation': 'create'})
            messages.success(request, 'Kayit olusturuldu.')
            return redirect('yonetim:taxonomy')
        messages.error(request, 'Formda hata var.')
    else:
        form = None
    context = {
        'active_nav': 'taxonomy',
        'kategori_form': KategoriForm(),
        'rozet_form': RozetForm(),
        'form_errors': form.errors if form else None,
        **taxonomy_context(),
    }
    return render(request, 'yonetim/taxonomy.html', context)


@yonetim_required(MANAGE_TAXONOMY)
def category_edit(request, category_id):
    item = get_object_or_404(Kategori, pk=category_id)
    form = KategoriForm(request.POST or None, instance=item)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_admin_action(request, 'taxonomy_change', target=item, metadata={'kind': 'kategori', 'operation': 'update'})
        messages.success(request, 'Kategori guncellendi.')
        return redirect('yonetim:taxonomy')
    return render(request, 'yonetim/form.html', {'active_nav': 'taxonomy', 'title': 'Kategori duzenle', 'form': form})


@yonetim_required(MANAGE_TAXONOMY)
@require_POST
def category_delete(request, category_id):
    item = get_object_or_404(Kategori, pk=category_id)
    if Icerik.objects.filter(kategori=item).exists():
        messages.error(request, 'Bu kategoriye bagli icerik var; silme yerine adini duzenleyin.')
    else:
        log_admin_action(request, 'taxonomy_change', target=item, metadata={'kind': 'kategori', 'operation': 'delete'})
        item.delete()
        messages.success(request, 'Kategori silindi.')
    return redirect('yonetim:taxonomy')


@yonetim_required(MANAGE_TAXONOMY)
def badge_edit(request, badge_id):
    item = get_object_or_404(Rozet, pk=badge_id)
    form = RozetForm(request.POST or None, instance=item)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_admin_action(request, 'taxonomy_change', target=item, metadata={'kind': 'rozet', 'operation': 'update'})
        messages.success(request, 'Rozet guncellendi.')
        return redirect('yonetim:taxonomy')
    return render(request, 'yonetim/form.html', {'active_nav': 'taxonomy', 'title': 'Rozet duzenle', 'form': form})


@yonetim_required(MANAGE_TAXONOMY)
@require_POST
def badge_delete(request, badge_id):
    item = get_object_or_404(Rozet, pk=badge_id)
    log_admin_action(request, 'taxonomy_change', target=item, metadata={'kind': 'rozet', 'operation': 'delete'})
    item.delete()
    messages.success(request, 'Rozet silindi.')
    return redirect('yonetim:taxonomy')


@yonetim_required(MANAGE_SECURITY)
def security(request):
    form = BannedIPForm(request.POST or None)
    if request.method == 'POST':
        if form.is_valid():
            banned_ip = form.save()
            log_ip_ban_change(request, banned_ip)
            messages.success(request, 'IP ban kaydi guncellendi.')
            return redirect('yonetim:security')
        messages.error(request, 'IP ban formunda hata var.')
    context = {
        'active_nav': 'security',
        'ip_form': form,
        'ip_bans': BannedIP.objects.order_by('-created_at'),
        'violations': _page(request, GuvenlikIhlali.objects.select_related('user').order_by('-tarih'), 25),
    }
    return render(request, 'yonetim/security.html', context)


@yonetim_required(MANAGE_SECURITY)
@require_POST
def ip_ban_delete(request, ip_id):
    banned_ip = get_object_or_404(BannedIP, pk=ip_id)
    ip_address = banned_ip.ip_address
    log_ip_ban_change(request, banned_ip)
    banned_ip.delete()
    messages.success(request, f'{ip_address} IP bani kaldirildi.')
    return redirect('yonetim:security')


@yonetim_required(EXPORT_DATA)
def export(request):
    form = ExportForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        module = form.cleaned_data['module']
        fmt = form.cleaned_data['format']
        log_admin_action(request, 'export', metadata={'module': module, 'format': fmt})
        headers, rows = _export_rows(module)
        filename = f'fitrehber_{module}.{fmt}'
        if fmt == 'json':
            payload = [dict(zip(headers, row)) for row in rows]
            response = HttpResponse(json.dumps(payload, ensure_ascii=False, default=str), content_type='application/json; charset=utf-8')
        else:
            response = HttpResponse(content_type='text/csv; charset=utf-8')
            writer = csv.writer(response)
            writer.writerow(headers)
            writer.writerows(rows)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
    context = {'active_nav': 'export', 'form': form}
    return render(request, 'yonetim/export.html', context)


def _export_rows(module):
    if module == 'users':
        headers = ['id', 'username', 'email', 'is_active', 'date_joined', 'is_banned', 'timeout_until']
        rows = (
            [u.id, u.username, u.email, u.is_active, u.date_joined, getattr(u.profil, 'is_banned', False), getattr(u.profil, 'timeout_until', None)]
            for u in User.objects.select_related('profil').order_by('-date_joined')
        )
    elif module == 'contents':
        headers = ['id', 'baslik', 'tur', 'durum', 'yazar', 'kategori', 'tarih']
        rows = (
            [c.id, c.baslik, c.tur, c.durum, c.yazar.username, c.kategori.isim if c.kategori else '', c.tarih]
            for c in Icerik.objects.select_related('yazar', 'kategori').order_by('-tarih')
        )
    elif module == 'comments':
        headers = ['id', 'icerik_id', 'icerik', 'yazar', 'durum', 'tarih', 'mesaj']
        rows = (
            [y.id, y.icerik_id, y.icerik.baslik, y.yazar.username, y.durum, y.tarih, y.mesaj]
            for y in Yorum.objects.select_related('icerik', 'yazar').order_by('-tarih')
        )
    elif module == 'categories':
        headers = ['id', 'isim']
        rows = ([k.id, k.isim] for k in Kategori.objects.order_by('isim'))
    elif module == 'foods':
        headers = ['id', 'isim', 'marka', 'barkod', 'kalori_100g', 'protein_100g', 'karbonhidrat_100g', 'yag_100g', 'is_verified']
        rows = (
            [b.id, b.isim, b.marka, b.barkod, b.kalori_100g, b.protein_100g, b.karbonhidrat_100g, b.yag_100g, b.is_verified]
            for b in Besin.objects.order_by('isim')
        )
    else:
        headers = ['id', 'actor', 'action', 'target_model', 'target_id', 'target_label', 'tarih', 'metadata']
        rows = (
            [a.id, a.actor.username if a.actor else '', a.action, a.target_model, a.target_id, a.target_label, a.tarih, json.dumps(a.metadata, ensure_ascii=False)]
            for a in AdminActionLog.objects.select_related('actor').order_by('-tarih')
        )
    return headers, rows


@yonetim_required(MANAGE_FOODS)
def foods(request):
    query = request.GET.get('q', '').strip()
    verified = request.GET.get('verified', '')
    form = BesinForm(request.POST or None)
    if request.method == 'POST':
        if form.is_valid():
            food = form.save()
            log_admin_action(request, 'food_change', target=food, metadata={'operation': 'create'})
            messages.success(request, 'Besin olusturuldu.')
            return redirect('yonetim:foods')
        messages.error(request, 'Besin formunda hata var.')
    context = {
        'active_nav': 'foods',
        'foods': _page(request, food_queryset(query=query, verified=verified), 40),
        'q': query,
        'verified': verified,
        'form': form,
    }
    return render(request, 'yonetim/foods.html', context)


@yonetim_required(MANAGE_FOODS)
def food_edit(request, food_id):
    food = get_object_or_404(Besin, pk=food_id)
    form = BesinForm(request.POST or None, instance=food)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_admin_action(request, 'food_change', target=food, metadata={'operation': 'update'})
        messages.success(request, 'Besin guncellendi.')
        return redirect('yonetim:foods')
    return render(request, 'yonetim/form.html', {'active_nav': 'foods', 'title': 'Besin duzenle', 'form': form})
