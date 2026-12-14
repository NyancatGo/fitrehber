"""HTML temizleyici golden-vector'ları (web/ ve api/ arası parite).

Bu vektörler `api/api/html_sanitizer_fixtures.py` ile BİREBİR aynı
olmalıdır. `web/` ve `api/` production'da ayrı cPanel hesaplarında ayrı ayrı deploy edildiği için
ortak bir Python paketi paylaşılamıyor; bunun yerine projenin mevcut parite
deseni kullanılıyor (``MIRROR_SUTUNLARI`` gibi).

Kural: bir tarafta davranış değişirse O tarafın testi kırar. İki tarafın
vektör kopyaları senkron tutulmalıdır.

Her satır: (girdi, beklenen çıktı)
"""

SANITIZER_GOLDEN_VECTORS = [
    # --- Zararlı etiketler kaldırılır ---
    (
        '<script>alert(1)</script><p>sonra</p>',
        '<p>sonra</p>',
    ),
    (
        '<style>body{color:red}</style><p>metin</p>',
        '<p>metin</p>',
    ),
    (
        '<iframe src="https://evil.com"></iframe><p>metin</p>',
        '<p>metin</p>',
    ),
    (
        '<embed src="x.swf">',
        '',
    ),
    (
        '<object data="x"></object>',
        '',
    ),
    (
        '<meta http-equiv="refresh" content="0;url=https://evil.com">',
        '',
    ),
    (
        '<form action="/x"><input name="a"></form>',
        '',
    ),
    # --- Olay özellikleri (on*) silinir ---
    (
        '<p onclick="steal()">tiklanma</p>',
        '<p>tiklanma</p>',
    ),
    (
        '<img src="x" onerror="alert(1)">',
        '<img src="x"/>',
    ),
    # --- Tehlikeli URL şemaları engellenir ---
    (
        '<a href="javascript:alert(1)">tikla</a>',
        '<a>tikla</a>',
    ),
    (
        '<img src="data:text/html;base64,PHNjcmlwdD4=">',
        '<img/>',
    ),
    # --- Zararsız içerik KORUNUR ---
    (
        '<p>Merhaba <strong>guzel</strong> dunya</p>',
        '<p>Merhaba <strong>guzel</strong> dunya</p>',
    ),
    # --- Yapısal (blok) etiketler KORUNUR ---
    # Yazarin makalesi bir sayfa kopyasi olabiliyor; sayfanin semantik
    # tasarim etiketleri ve CSS kancalari (`.hero`, `.article-shell`, ...)
    # korunmali. Once atiliyordu -> makale "bozuk" gorunuyordu.
    (
        '<section class="hero"><div class="c">x</div></section>',
        '<section class="hero"><div class="c">x</div></section>',
    ),
    (
        '<article class="article-shell"><p>y</p></article>',
        '<article class="article-shell"><p>y</p></article>',
    ),
    (
        '<header class="hero"><h1>T</h1></header>',
        '<header class="hero"><h1>T</h1></header>',
    ),
    (
        '<nav class="box box-toc"><a href="#a">A</a></nav>',
        '<nav class="box box-toc"><a href="#a">A</a></nav>',
    ),
    (
        '<aside class="not">q</aside>',
        '<aside class="not">q</aside>',
    ),
    (
        '<footer class="foot">f</footer>',
        '<footer class="foot">f</footer>',
    ),
    # `<main>` ic ice olmamali (site kabugunda zaten bir <main> var) -> `<div>`.
    (
        '<main class="layout"><p>z</p></main>',
        '<div class="layout"><p>z</p></div>',
    ),
    # --- Sayfa kabugu etiketleri ATILIR, icerikleri korunur ---
    (
        '<html><body><p>govde</p></body></html>',
        '<p>govde</p>',
    ),
    (
        '<head><title>Baslik</title></head><p>x</p>',
        '<p>x</p>',
    ),
    # --- Allowlist disi etiketler ATILIR ---
    (
        '<textarea>x</textarea><p>m</p>',
        '<p>m</p>',
    ),
    (
        '<video controls src="v.mp4"></video>',
        '',
    ),
    # --- Yorumlar ve id/name atilir ---
    (
        '<p>yorum<!-- gizli --></p>',
        '<p>yorum</p>',
    ),
    (
        '<div id="body" name="x">m</div>',
        '<div>m</div>',
    ),
    (
        '<p>Metin <b>kalin</b> <i>italik</i></p><ul><li>bir</li></ul>',
        '<p>Metin <b>kalin</b> <i>italik</i></p><ul><li>bir</li></ul>',
    ),
    (
        '<div class="kutu" data-x="1"><table><tr><td>hucre</td></tr></table></div>',
        '<div class="kutu" data-x="1"><table><tr><td>hucre</td></tr></table></div>',
    ),
    (
        '<a href="https://ornek.com">normal</a>',
        '<a href="https://ornek.com">normal</a>',
    ),
    (
        '<a href="/giris/">diger sayfa</a>',
        '<a href="/giris/">diger sayfa</a>',
    ),
    (
        '<p style="color:red">stilli</p>',
        '<p style="color:red">stilli</p>',
    ),
    (
        '<img src="data:image/png;base64,iVBORw0KGgo=">',
        '<img src="data:image/png;base64,iVBORw0KGgo="/>',
    ),
    (
        '<p>Metin &amp; kacis &lt;test&gt;</p>',
        '<p>Metin &amp; kacis &lt;test&gt;</p>',
    ),
    (
        '',
        '',
    ),
]
