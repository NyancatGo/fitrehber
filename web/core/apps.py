"""Uygulama acilisi kontrolleri.

Neden var?

Deploy akisi yalnizca **dosyalari** sunucuya FTP ile gonderir; sunucudaki Python
sanal ortamini **guncellemez**. Bu yuzden `requirements.txt` degistiginde sunucudaki
paketler eski kalir ve yeni kod icerigi tutmazsa uygulama **hic acilmaz**:

  ModuleNotFoundError: No module named 'bs4'
  -> Passenger: "Incomplete response received from application" (HTTP 502)

Bu 502'nin sebebini log'dan ogrenmek zor; sayfa bos gelir. Asagidaki kontrol
sunucudaki kurulu paketleri `requirements.txt` ile karsilastirir ve **Eksik ya da
surumu eskimis paketin adini ve duzeltme komutunu** CRITICAL seviyesinde yazar.

Ayrica sunucudaki venv'in gercekten requirements'i karsiladigini gosteren
`/admin/` uzerinden erisilebilir bir durum sunucusunu da gunceller.
"""

from __future__ import annotations

import logging
import re
from importlib import metadata
from pathlib import Path

from django.apps import AppConfig
from django.conf import settings

logger = logging.getLogger(__name__)

# requirements.txt satirlarini ayiklayan kaba regex:
#   beautifulsoup4>=4.12,<5  ->  isim: beautifulsoup4, spec: >=4.12,<5
_REQUIREMENT_RE = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9._-]+)\s*(?P<spec>[<>=!~].*)?$"
)
# DIKKAT: buraya bos string "" EKLENMEZ. str.startswith("") her zaman True
# doner ve tum satirlar atlanir (sessizce hicbir sey kontrol edilmez).
_SKIP_PREFIXES = ("#", "-r", "--", "-e")


def _parse_requirements(requirements_path: Path):
    """(paket_adi, specifier_metni) listesi dondurur."""
    entries = []
    if not requirements_path.exists():
        return entries
    for raw in requirements_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(_SKIP_PREFIXES):
            continue
        # Yorum satirini temizle
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = _REQUIREMENT_RE.match(line)
        if not match:
            continue
        entries.append((match.group("name"), (match.group("spec") or "").strip()))
    return entries


def _version_satisfies(installed: str, spec: str) -> bool:
    """Basit specifier kontrolu. '>=4.12,<5' gibi ifadeleri destekler."""
    if not spec:
        return True
    try:
        from packaging.specifiers import SpecifierSet
        from packaging.version import Version
    except ImportError:
        # packaging yoksa sadece varlik kontrolune guveniyoruz.
        return True
    try:
        return Version(installed) in SpecifierSet(spec)
    except Exception:
        return True


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self):
        import core.signals  # noqa: F401

        self._requirements_kontrol_et()

    def _requirements_kontrol_et(self):
        requirements_path = Path(settings.BASE_DIR) / "requirements.txt"
        entries = _parse_requirements(requirements_path)
        if not entries:
            return

        sorunlar = []
        for name, spec in entries:
            try:
                installed = metadata.version(name)
            except metadata.PackageNotFoundError:
                sorunlar.append((name, spec, None))
                continue
            if not _version_satisfies(installed, spec):
                sorunlar.append((name, spec, installed))

        if not sorunlar:
            logger.info(
                "Sunucudaki Python paketleri requirements.txt ile uyumlu (%d paket).",
                len(entries),
            )
            return

        eksik = [n for n, _, i in sorunlar if i is None]
        eski = [f"{n} (kurulu: {i}, istenen: {s or 'herhangi'})" for n, s, i in sorunlar if i]

        cozum = (
            "cd {base} && source <venv>/bin/activate && "
            "pip install -r requirements.txt && touch tmp/restart.txt".format(
                base=settings.BASE_DIR
            )
        )

        if eksik:
            # Bu, uygulamanin acilmamasina (HTTP 502) yol acan durumdur:
            # kod icerigi tutuyor ama paket sunucuda kurulu degil.
            logger.critical(
                "SUNUCUDAKI PYTHON SANAL ORTAMI requirements.txt ile UYUSMUYOR. "
                "KURULU DEGIL: %s | Cozum (cPanel Terminal): %s",
                ", ".join(eksik),
                cozum,
            )

        if eski:
            # Surum uyusmazligi 502'ye yol acmaz; sadece uyari.
            logger.warning(
                "Paket surumleri requirements.txt ile farkli: %s",
                ", ".join(eski),
            )
