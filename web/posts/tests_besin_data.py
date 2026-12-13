import json
from collections import Counter
from pathlib import Path

from django.test import SimpleTestCase

from .besin_quality import MANUAL_REVIEW_SOURCE_IDS


class BrandSeedDataTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        data_path = Path(__file__).resolve().parent / 'data' / 'foods_brands_tr.json'
        cls.rows = json.loads(data_path.read_text(encoding='utf-8'))
        cls.by_id = {str(row['id']): row for row in cls.rows}

    def test_brand_seed_ids_are_unique(self):
        counts = Counter(str(row.get('id')) for row in self.rows)
        duplicates = [food_id for food_id, count in counts.items() if count > 1]
        self.assertEqual(duplicates, [])

    def test_selected_missing_brands_are_backfilled(self):
        expected = {
            '8695077154002': 'Aknaz',
            '8690637944109': 'Algida',
            '8692971024158': 'Alpella',
            '8692886412095': 'Alt\u0131nk\u0131l\u0131\u00e7',
        }

        for food_id, brand in expected.items():
            self.assertEqual(self.by_id[food_id]['brand'], brand)

    def test_manual_review_records_keep_quality_guard_after_name_cleanup(self):
        guarded_ids = {
            '8691520103122',
            '8692806085569',
            '8696646205651',
        }
        self.assertTrue(guarded_ids.issubset(MANUAL_REVIEW_SOURCE_IDS))

        aytac = self.by_id['8691520103122']
        self.assertEqual(aytac['isim'], 'Ayta\u00e7 \u015eip\u015fak Hindi F\u0131st\u0131kl\u0131 Salam 50g')
        self.assertEqual(aytac['brand'], 'Ayta\u00e7')
        self.assertEqual(aytac['kalori100g'], 2.0)

        golda = self.by_id['8696646205651']
        self.assertEqual(golda['isim'], 'Golda Bittix Vanilya Kremal\u0131 Gofret 30g')
        self.assertEqual(golda['brand'], 'Golda')
        self.assertEqual(golda['kalori100g'], 3.0)

    def test_waspco_official_bar_records_are_present(self):
        expected_ids = {
            '8682125461009',
            '8682125461008',
            '86821254611060',
            '86821254611200',
            '86821254611130',
            '8682125462232',
            '8682124443122',
            '8682125461045',
            '8682124443121',
            '8682124443110',
            '8682125461663',
            '8682125461670',
            '8682125461687',
        }
        self.assertTrue(expected_ids.issubset(self.by_id.keys()))

    def test_waspco_serving_values_are_converted_to_100g(self):
        cookie_bar = self.by_id['8682125461009']
        self.assertEqual(cookie_bar['kalori100g'], 350)
        self.assertEqual(cookie_bar['protein100g'], 20.0)
        self.assertEqual(cookie_bar['karbonhidrat100g'], 45.5)
        self.assertEqual(cookie_bar['yag100g'], 16.5)
        self.assertEqual(cookie_bar['sodyum100g'], 100.0)

        pistachio_bar = self.by_id['8682125462232']
        self.assertEqual(pistachio_bar['kalori100g'], 408)
        self.assertEqual(pistachio_bar['protein100g'], 30.0)
        self.assertEqual(pistachio_bar['sodyum100g'], 80.0)

    def test_waspco_names_keep_turkish_characters(self):
        names = [self.by_id[food_id]['isim'] for food_id in (
            '8682125461008',
            '8682125462232',
            '8682125461687',
        )]
        self.assertIn('Waspco \u00c7ilekli Protein Bar 40g', names)
        self.assertIn('Waspco Antep F\u0131st\u0131kl\u0131 Y\u00fcksek Protein Bar 50g', names)
        self.assertIn('Waspco F\u0131st\u0131k Ezmeli \u00c7ikolata Par\u00e7al\u0131 Vegan Protein Bar 40g', names)
        self.assertFalse(any('?' in name for name in names))
