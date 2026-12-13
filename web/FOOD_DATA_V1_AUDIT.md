# Food Data V1 Audit

This document records the first quality gate for the canonical FitRehber food
dataset. The goal of V1 is not to expand the database yet; it is to understand
and control the quality of the records we already own.

## How to Run

```bash
python manage.py audit_besinler --source json --limit 10
python manage.py audit_besinler --source db --limit 10
python manage.py audit_besinler --source json --format json
```

Use `--fail-level warning` for the V1 gate. Use `--fail-level error` only when
you want to allow known/manual-review warnings but block broken records.

## Weekly Data Operation

The weekly production workflow is quality-first and uses the existing
canonical DB, staging, alias, portion and search-need tables. It does not
change the API/mobile contract.

Recommended cPanel command after taking a backup:

```bash
python manage.py weekly_besin_data_batch --restart-passenger
```

The command runs this fixed sequence:

1. `check`
2. DB audit with `--fail-level error`
3. persist quality score, quality flags and aliases
4. aggregate weak or empty food searches with `--min-count 3`
5. OpenFoodFacts ingest dry-run only
6. promote dry-run with `--min-score 90 --limit 100`
7. promote safe staged foods with the same threshold and limit
8. sync portions
9. final `check`
10. optional Passenger restart touch

Useful variants:

```bash
python manage.py weekly_besin_data_batch --skip-promote
python manage.py weekly_besin_data_batch --min-score 95 --promote-limit 25
python manage.py weekly_besin_data_batch --audit-limit 50 --min-count 5
```

Policy:

- Automatic promote is allowed only for staged records with score `>= 90`.
- The weekly OFF ingest step stays dry-run. Real staging is a deliberate
  separate admin action, not an accidental batch side effect.
- Records with error/critical audit issues block the batch.
- Search needs should be handled by linking existing foods as aliases first;
  create or promote a new food only when no safe existing match exists.

## Current Snapshot

Snapshot source: `posts/data/foods_cleaned.json` + `posts/data/foods_brands_tr.json`

- Raw records: 3905
- Importable records: 3905
- Critical issues: 0
- Error issues: 0
- Warning issues: 0
- Info issues: 406

Top issue codes:

- `brand_missing`: 398
- `manual_review_required_macro_energy`: 3
- `possible_polyol_energy`: 3
- `possible_unlisted_fiber_energy`: 1
- `sodium_high_concentrated_product`: 1

## V1 Corrections Applied

These records had error-level calorie/macro conflicts and were corrected or
reclassified during V1:

| Barcode / Source ID | Name | V1 Action |
| --- | --- | --- |
| `5411658030090` | Surimi sticks king | Corrected `kalori100g` from `2.0` to `190.0`, matching the stored macro values. |
| `8695077157010` | Teatone Ice Tea Seftali Aromali Icecek | Corrected decimal-shifted `karbonhidrat100g` and `seker100g` from `49.0` to `4.9`. |
| `8690524174237` | First Sakiz | Reclassified from error to `possible_polyol_energy`; gum/sugar-alcohol products can have lower calories than carbohydrate x4. |
| `8693593400009` | Akmina maden suyu | Corrected label-confirmed decimal-shifted `karbonhidrat100g` and `seker100g` from `27.0` to `2.7`, and salt-derived sodium from `1200.0` to `12.0` mg. |
| `8690804367472` | Suntat Tomaten ketchup | Corrected label-confirmed values to `36.0` kcal, `12.0` g carbohydrate, `4.0` g sugar, `0.6` g protein, `0.0` g fiber and `756.0` mg sodium. |
| `-MbOiz3r7UJNY8ITif-8` | uzum sirkesi | Corrected the mixed wine/vinegar record to red wine vinegar values: `19.0` kcal, `0.27` g carbohydrate, `0.04` g protein, `8.0` mg sodium and `38.7` mg potassium. |
| `8681259500491` | Ceremony Gida STICK | Reclassified from warning to `possible_polyol_energy`; the label lists `60.5` g polyols per 100 g. |
| `8690504657576` | Anadolu Mutfagi Tarcin | Reclassified from warning to `possible_unlisted_fiber_energy`; the label omits fiber although cinnamon is naturally high-fiber. |
| `8682287361122` | Bizim Mutfak Tavuk Suyu Bulyon | Reclassified from warning to `sodium_high_concentrated_product`; high sodium is expected for bouillon/stock products. |
| `8690526092232` | ETI Cay Keyfi | Corrected missing `yag100g` from `0.0` to `23.0`, matching the product-level nutrition profile. |
| `8690559009658` | Sardines Dardanelles | Corrected missing/serving-shifted `yag100g` from `3.9` to `14.3`, matching the Dardanel Sardalya profile with the stored calories/protein. |
| `8712888976941` | Pois casses vert | Corrected OCR/source-shifted `kalori100g` from `631.0` to `352.0`, matching raw split peas nutrition and stored macro values. |

## Remaining Review Queue

No warning/error/critical issues remain. These records are intentionally kept in
an explicit manual review queue because the source data conflicts and there was
not enough product-level evidence for a safe automatic correction:

- `manual_review_required_macro_energy`: 3 records:
  - `8691520103122` / `2024/8/16 Aytac`
  - `8692806085569` / `Banana swis roll`
  - `8696646205651` / `Golda Bittix`

## Policy Notes

- `brand_missing` is informational for now. A missing brand reduces search and
  trust quality, but the food can still be usable.
- Fiber is not treated as an automatic error when it is higher than
  carbohydrate, because some sources list carbohydrates excluding fiber while
  other sources include fiber in total carbohydrates.
- Calorie/macro consistency is checked using both total-carb and net-carb
  estimates, and the closer estimate is used to reduce false positives.
- Gum, Mentos/Vivident-style, and likely sugar-alcohol products are reported as
  `possible_polyol_energy` instead of error-level calorie/macro mismatches.
- High-fiber spice/coffee/cocoa-style products can be reported as
  `possible_unlisted_fiber_energy` when the visible label omits fiber but the
  energy gap matches likely fiber contribution.
- Bouillon, stock cube and salt-like products can report high sodium as
  `sodium_high_concentrated_product` instead of a warning.
- Source records with unreadable/missing product evidence and conflicting
  calorie/macro values are reported as `manual_review_required_macro_energy`.
  They are known V1 review items, not hidden clean records.
- V1 should avoid deleting records blindly. Prefer source verification,
  correction, or keeping the record unverified until reviewed.
