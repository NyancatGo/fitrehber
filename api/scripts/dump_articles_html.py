import urllib.request
import json
from collections import Counter
from bs4 import BeautifulSoup

url = 'https://api.fitrehber.com.tr/api/icerikler/?tur=haber&page=1'
print(f"Fetching articles list from {url}...")

try:
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req) as response:
        data = json.loads(response.read().decode('utf-8'))
        
    results = data.get('results', [])
    print(f"Fetched {len(results)} articles.")
    
    for art in results:
        art_id = art.get('id')
        detail_url = f'https://api.fitrehber.com.tr/api/icerikler/{art_id}/'
        print(f"\nFetching detail for ID: {art_id} | Title: {art.get('baslik')}...")
        
        detail_req = urllib.request.Request(detail_url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(detail_req) as detail_response:
            detail_data = json.loads(detail_response.read().decode('utf-8'))
            
        yazi_temiz = detail_data.get('yazi_temiz', '')
        yazi = detail_data.get('yazi', '')
        
        print("yazi_temiz length:", len(yazi_temiz))
        print("yazi length:", len(yazi))
        
        # Let's inspect the tags in yazi_temiz
        soup = BeautifulSoup(yazi_temiz, 'html.parser')
        tags = [tag.name for tag in soup.find_all(True)]
        tag_counts = Counter(tags)
        print("Tags in yazi_temiz:", dict(tag_counts))
        
        # Let's see some of the classes in yazi_temiz
        classes = []
        for tag in soup.find_all(True):
            if tag.get('class'):
                classes.extend(tag.get('class'))
        print("Classes in yazi_temiz:", set(classes))
        
        # Print a sample of yazi_temiz
        print("Sample of yazi_temiz:")
        print(yazi_temiz[:1000])

except Exception as e:
    print("Error:", e)
