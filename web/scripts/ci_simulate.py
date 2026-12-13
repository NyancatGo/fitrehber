#!/usr/bin/env python
"""CI'ı YERELDE birebir simüle eder.

Neden var?

Bu repo'da `requirements.txt` ile kurulan bir bagimlilik eksikligi (bs4)
kadar guvenli bir degisiklik bile CI'da uc adimin ucunu (test, check,
makemigrations) birden basarisiz kildi ve deploy HICBIR HATA BILDIRMEDEN
gerceklesmedi: site eski kodla calismaya devam etti.

Yerel ortamda paket zaten kurulu oldugu icin bu tur hatalar gözden
kaçar. Bu script TEMIZ bir sanal ortam kurup CI'in yaptigi her adimi
calistirir; boylece "push etmeden once CI gecer mi?" sorusu tek komutla
yanitlanir.

Kullanim:

    python scripts/ci_simulate.py            # tam simülasyon
    python scripts/ci_simulate.py --fast     # sadece bagimlilik kontrolu

CI ile ayni adimlar (bkz. kökteki .github/workflows/ci.yml):

  1. pip install -r requirements.txt
  2. python manage.py test --settings=core.test_settings
  3. python manage.py check --deploy --fail-level WARNING
  4. python manage.py makemigrations --check --dry-run
  5. python manage.py collectstatic --noinput --clear
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

# Windows konsol varsayilan kodlamasi (cp1254/cp437) emoji ve Unicode isaretleri
# yazamaz -> UnicodeEncodeError. CI'da calistigi makinede ayni hatayi almayalim.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS = ROOT / "requirements.txt"

# CI'da kullanilan ortam degiskenleri (testler gercek DB/secret gerektirmez).
CI_ENV = {
    "SECRET_KEY": "ci-only-placeholder-key-not-used-in-production-0000000000",
    "DEBUG": "False",
}

IGNORE_DIRS = {".git", "__pycache__", "venv_temp", ".venv", "node_modules"}
IGNORE_FILES = {".env", "db.sqlite3"}


def _run(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> int:
    merged = {**os.environ, **(env or {})}
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=merged, text=True)
    return proc.returncode


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _copy_worktree(dest: Path) -> None:
    """Repo'yu .env ve derleme artiklari olmadan kopyalar (CI'daki gibi)."""
    for item in ROOT.iterdir():
        if item.name in IGNORE_DIRS or item.name in IGNORE_FILES:
            continue
        if item.name.startswith("."):
            continue
        target = dest / item.name
        if item.is_dir():
            shutil.copytree(item, target, ignore=shutil.ignore_patterns(*IGNORE_DIRS))
        else:
            shutil.copy2(item, target)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Sadece bagimlilik kurulumunu dogrular, testleri calistirmaz.",
    )
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="fitrehber-ci-sim-"))
    venv_dir = tmp / "venv"
    worktree = tmp / "src"

    try:
        print("=" * 72)
        print("CI SIMULASYONU — temiz sanal ortam, CI ile ayni adimlar")
        print("=" * 72)

        print("\n[1/5] Sanal ortam kuruluyor...")
        venv.create(venv_dir, with_pip=True, clear=True)
        py = _venv_python(venv_dir)

        print("[2/5] requirements.txt kuruluyor (CI'daki .pin'lerle)...")
        rc = _run([str(py), "-m", "pip", "install", "-q", "-r", str(REQUIREMENTS)])
        if rc != 0:
            print("\n❌ Bagimlilik kurulumu basarisiz.")
            return rc

        print("[3/5] Depo .env olmadan kopyalaniyor...")
        worktree.mkdir(parents=True, exist_ok=True)
        _copy_worktree(worktree)

        # Bagimliliklarin gercekten import edilebildigini dogrula. Sabit bir
        # import listesi yerine Django'nun GERCEK import zincirini calistiriyoruz:
        # URLConf -> posts.forms -> posts.html_sanitizer -> bs4
        # Boylece "requirements.txt'te eksik paket" turu hatalari yakalanir
        # (bs4 olmadan URLConf yuklenemiyor ve CI'in uc adimi birden kilitleniyor).
        print("[4/5] Uygulamanin gercek import zinciri calisiyor mu?")
        probe = (
            "import os, django\n"
            "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')\n"
            "django.setup()\n"
            "import core.settings, core.security_headers\n"
            "import posts.forms, posts.html_sanitizer, posts.templatetags.posts_image_tags\n"
            "print('  import zinciri OK')\n"
        )
        rc = _run([str(py), "-c", probe], cwd=worktree, env=CI_ENV)
        if rc != 0:
            print(
                "\n❌ Import zinciri basarisiz. requirements.txt eksik olabilir.\n"
                "   (Yerel ortamda kurulu oldugu icin bu hata gözden kaçabilir.)"
            )
            return rc

        if args.fast:
            print("\n✅ --fast: bagimliliklar OK.")
            return 0

        print("[5/5] CI adimlari calistiriliyor...\n")
        steps = [
            ("Test suite", [str(py), "manage.py", "test", "--settings=core.test_settings", "--verbosity=1"]),
            ("check --deploy", [str(py), "manage.py", "check", "--deploy", "--fail-level=WARNING"]),
            ("makemigrations --check", [str(py), "manage.py", "makemigrations", "--check", "--dry-run"]),
            ("collectstatic", [str(py), "manage.py", "collectstatic", "--noinput", "--clear"]),
        ]

        failed = False
        for name, cmd in steps:
            print(f"--- {name} " + "-" * max(0, 60 - len(name)))
            rc = _run(cmd, cwd=worktree, env=CI_ENV)
            print(f"    exit: {rc}\n")
            if rc != 0:
                failed = True
                print(f"❌ '{name}' basarisiz — CI'da da basarisiz olur, deploy olmaz.\n")

        if failed:
            print("=" * 72)
            print("❌ CI SIMULASYONU BASARISIZ — push etmeyin.")
            print("=" * 72)
            return 1

        print("=" * 72)
        print("✅ CI SIMULASYONU BASARILI — push edebilirsiniz.")
        print("=" * 72)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
