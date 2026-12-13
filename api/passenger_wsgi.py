import os
import sys

# Proje dizinini yola ekle (cPanel/Passenger)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'fitrehber_api.settings')

from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
