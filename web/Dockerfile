# FitRehber WEB - yerel demo/gelistirme imaji (production icin degildir).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 8000

# Ilk calismada veritabanini kurar (besin verisi migration'larla gelir),
# sahte demo hesaplarini olusturur ve gelistirme sunucusunu baslatir.
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py createcachetable && python manage.py seed_demo --password \"$FITREHBER_DEMO_SIFRE\" && python manage.py runserver 0.0.0.0:8000"]
