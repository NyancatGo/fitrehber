import os


def main():
    import django

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'fitrehber_api.settings')
    django.setup()

    from api.ai_views import _call_mimo

    print('Testing _call_mimo within Django environment...')
    try:
        answer, usage, finish_reason = _call_mimo([
            {
                'role': 'user',
                'content': (
                    'Kiloma gore almam gereken gunluk kalori fazlasini '
                    'hesapla'
                ),
            }
        ])
        print('SUCCESS!')
        print('Answer:', answer)
        print('Usage:', usage)
        print('Finish reason:', finish_reason)
    except Exception as exc:
        print('ERROR:', type(exc).__name__, str(exc))


if __name__ == '__main__':
    main()
