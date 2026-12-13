from django import forms

from core.models import BannedIP
from posts.models import Besin, Icerik, Kategori, Rozet, YAYIN_DURUMU_SECENEKLERI, Yorum


class StatusForm(forms.Form):
    durum = forms.ChoiceField(choices=YAYIN_DURUMU_SECENEKLERI)
    moderasyon_notu = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))


class TimeoutForm(forms.Form):
    duration = forms.ChoiceField(
        choices=(
            ('1', '1 gun'),
            ('3', '3 gun'),
            ('7', '7 gun'),
            ('30', '30 gun'),
            ('remove', 'Susturmayi kaldir'),
        )
    )


class ExportForm(forms.Form):
    module = forms.ChoiceField(
        choices=(
            ('users', 'Kullanicilar'),
            ('contents', 'Icerikler'),
            ('comments', 'Yorumlar'),
            ('categories', 'Kategoriler'),
            ('foods', 'Besinler'),
            ('audit', 'Admin islem gunlugu'),
        )
    )
    format = forms.ChoiceField(choices=(('csv', 'CSV'), ('json', 'JSON')))


class BannedIPForm(forms.ModelForm):
    class Meta:
        model = BannedIP
        fields = ['ip_address', 'reason']
        widgets = {
            'ip_address': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '192.0.2.10'}),
            'reason': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Sebep'}),
        }


class KategoriForm(forms.ModelForm):
    class Meta:
        model = Kategori
        fields = ['isim']
        widgets = {'isim': forms.TextInput(attrs={'class': 'form-control'})}


class RozetForm(forms.ModelForm):
    class Meta:
        model = Rozet
        fields = ['key', 'isim', 'ikon', 'aciklama', 'hedef_soru', 'hedef_yorum', 'hedef_begeni', 'aktif', 'sira']
        widgets = {
            'key': forms.TextInput(attrs={'class': 'form-control'}),
            'isim': forms.TextInput(attrs={'class': 'form-control'}),
            'ikon': forms.Select(attrs={'class': 'form-select'}),
            'aciklama': forms.TextInput(attrs={'class': 'form-control'}),
            'hedef_soru': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'hedef_yorum': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'hedef_begeni': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'aktif': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'sira': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
        }


class BesinForm(forms.ModelForm):
    class Meta:
        model = Besin
        fields = [
            'isim',
            'isim_ingilizce',
            'marka',
            'barkod',
            'kalori_100g',
            'protein_100g',
            'karbonhidrat_100g',
            'yag_100g',
            'sodyum_100g',
            'potasyum_100g',
            'kolesterol_100g',
            'lif_100g',
            'seker_100g',
            'doymus_yag_100g',
            'is_verified',
        ]
        widgets = {
            'isim': forms.TextInput(attrs={'class': 'form-control'}),
            'isim_ingilizce': forms.TextInput(attrs={'class': 'form-control'}),
            'marka': forms.TextInput(attrs={'class': 'form-control'}),
            'barkod': forms.TextInput(attrs={'class': 'form-control'}),
            'kalori_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
            'protein_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'karbonhidrat_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'yag_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'sodyum_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'potasyum_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'kolesterol_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'lif_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'seker_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'doymus_yag_100g': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.1'}),
            'is_verified': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class IcerikQuickEditForm(forms.ModelForm):
    class Meta:
        model = Icerik
        fields = ['baslik', 'kategori', 'tur']


class YorumQuickEditForm(forms.ModelForm):
    class Meta:
        model = Yorum
        fields = ['mesaj']
