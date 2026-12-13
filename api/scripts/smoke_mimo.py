import json
import os
import urllib.error
import urllib.request


SYSTEM_PROMPT = """Sen FitRehber mobil uygulamasinin Turkce konusan fitness ve beslenme asistanisin.
Yanitlarin kisa, net, uygulanabilir ve bilimsel temelli olsun.
Kullanici profil ozeti: cinsiyet: erkek, boy: 180 cm, kilo: 80 kg, hedef kilo: 85 kg, fitness hedefi: kas kutlesi kazanmak. Onerileri bu profile gore kisilestir; yine de tibbi sinirlari koru."""


def main():
    api_key = os.getenv('MIMO_API_KEY')
    if not api_key:
        print('MIMO_API_KEY missing; live smoke test skipped.')
        return

    request = urllib.request.Request(
        'https://api.xiaomimimo.com/v1/chat/completions',
        data=json.dumps({
            'model': os.getenv('MIMO_MODEL', 'mimo-v2.5'),
            'messages': [
                {'role': 'system', 'content': SYSTEM_PROMPT},
                {
                    'role': 'user',
                    'content': (
                        'Kiloma gore almam gereken gunluk kalori fazlasini '
                        'hesapla'
                    ),
                },
            ],
            'max_completion_tokens': int(
                os.getenv('MIMO_MAX_COMPLETION_TOKENS', '1100')
            ),
            'temperature': float(os.getenv('MIMO_TEMPERATURE', '0.7')),
            'top_p': 0.95,
            'stream': False,
        }).encode('utf-8'),
        headers={'api-key': api_key, 'Content-Type': 'application/json'},
        method='POST',
    )

    try:
        print('Sending request... (Timeout: 30s)')
        response = urllib.request.urlopen(request, timeout=30)
        raw_body = response.read().decode('utf-8')
        print('SUCCESS! Response body:')
        print(raw_body)
    except urllib.error.HTTPError as exc:
        print('HTTP ERROR:', exc.code, exc.read().decode())
    except Exception as exc:
        print('ERROR:', type(exc).__name__, str(exc))


if __name__ == '__main__':
    main()
