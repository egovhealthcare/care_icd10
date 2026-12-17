# care_icd10

Reports on CARE conditions (coded in SNOMED CT) by **WHO ICD-10**: chapter, block, category and
code, in Metabase or any SQL tool. The plugin adds no API and no UI, only database objects:

| Object | Kind | Rows | What it is |
|---|---|---|---|
| `icd10_code` | table | ~13k | ICD-10 code → category, block, chapter (titles included) |
| `icd10_snomed_map` | table | ~123k | SNOMED CT → ICD-10 extended map, all groups and rules |
| `icd10_primary` | view | ~106k | One primary ICD-10 code per SNOMED concept, with hierarchy |
| `icd10_condition` | view | = SNOMED conditions | **Use this one.** Each non-deleted condition with facility and full ICD-10 hierarchy |

## Install

**Step-by-step deployment guide:** [docs/setup.md](docs/setup.md). It covers getting the seed
files, registering the plugin, and loading the data inside the container.

Register it like any CARE plugin (external `ADDITIONAL_PLUGS`), then run:

```bash
python manage.py migrate care_icd10
python manage.py load_icd10 --rf2 der2_iisssccRefset_ExtendedMapSnapshot_INT_<date>.txt --claml icd102016en.xml.zip
```

The load takes about 10 s. It replaces both tables in one transaction, so re-run it for each new map release.

Give the map one of two ways:
- **`--rf2`** (recommended): the official SNOMED CT RF2 file, unchanged. Pass the extended map
  Snapshot `.txt` or the whole release `.zip`. Needs `--claml`, because RF2 holds codes only.
- **`--map`**: a flattened CSV of the same map (see below), if you already have one.

**`--claml`**: WHO ICD-10 2016 in ClaML. It supplies every code's name, category, block and
chapter. It's required with `--rf2`. With `--map` you can leave it out, but then only chapters are
filled.

## Data sources

Neither file is in this repository, and neither should be committed: both are licensed by their
owners. Download them at deploy time.

| File | Owner | Where to get it | Licence |
|---|---|---|---|
| SNOMED CT → ICD-10 extended map (refset `447562003`) | SNOMED International | SNOMED CT International Edition RF2 release, file `Snapshot/Refset/Map/der2_iisssccRefset_ExtendedMapSnapshot_INT_<date>.txt`. In India, from [NRCeS](https://www.nrces.in/) (India's SNOMED National Release Centre). Elsewhere, from your National Release Centre or the [SNOMED MLDS](https://mlds.ihtsdotools.org/). Overview: <https://www.snomed.org/maps> | SNOMED CT Affiliate Licence (free in member countries, India included) |
| ICD-10 2016, ClaML | World Health Organization | <https://icdcdn.who.int/icd10/claml/icd102016en.xml.zip> (listed at <https://icdcdn.who.int/icd10/index.html>) | WHO copyright. Current WHO terms are CC BY-ND 3.0 IGO, but the 2016 file carries no licence notice. Mappings to ICD-10 need a separate WHO agreement. Ask <licensing@who.int> before redistributing. |

**What `--rf2` does.** It keeps rows where `active = 1`, `refsetId = 447562003` and
`mapTarget` is not empty. Rows with no target are concepts that can't be classified; they show up
as unmapped in the views. In a release zip, only `Snapshot` map files are read, never `Full` or
`Delta`. Names and chapters come from the ClaML, as described under *How codes get their
hierarchy*. Loaded from the same map, `--rf2` and a flattened CSV produce identical tables: this
was checked on all 123,337 rows and 13,311 codes.

**The map CSV** (for `--map`) has the columns `snomed_concept_id, icd10_code, icd10_name,
icd10_chapter_number, icd10_chapter_label, mapGroup, mapPriority, mapRule, mapAdvice`. Its name
and chapter columns are used only for codes that ClaML doesn't name, and for everything when
`--claml` is omitted.

**Versions.** The map targets ICD-10 2016, so use the 2016 ClaML. Use a map release no older than
the SNOMED edition CARE codes against; query 8 below shows when they drift apart.

**Citation** (required by WHO when ICD-10 content is shown): *International Classification of
Diseases, Tenth Revision (ICD-10), 2016 version. Geneva: World Health Organization.*

### How codes get their hierarchy
- `source = 'who'`: the code is listed in the WHO 2016 ClaML.
- `source = 'map'`: the map uses the code, but WHO doesn't list it as a class of its own. Each
  one copies the hierarchy of its nearest parent and is named as follows:
  - Codes ClaML builds from **modifiers** get a name made the same way: `E10.0` is E10 + 4th
    character `.0`, "Type 1 diabetes mellitus: With coma", and `M53.39` is M53.3 + the 5th
    character "Site unspecified".
  - **Placeholders** such as `T08.X0` take their parent's name.
  - The **codes added after 2016** (the post-COVID `U08`–`U12` codes) use their WHO update titles.
    Their block is found by code range, and their `category_title` is empty.

### Which ICD-10 code a condition gets
`icd10_primary` takes map group 1 only. It prefers the unconditional rule (`TRUE` /
`OTHERWISE TRUE`), then the lowest priority number. Some cases are deliberately simplified:
- The 50 concepts mapped only by sex or age rule take their priority-1 code.
- Secondary groups are ignored. These are external cause, dagger/asterisk and morphology codes. Query
  `icd10_snomed_map` directly if you need them.

About 1% of the conditions CARE can record have **no ICD-10 target in the official map**. These are
grouping concepts like "Disorder of hip". They appear with `icd10_code IS NULL` and
`chapter_title = 'Not classifiable in ICD-10'`. Keep them visible: they measure coverage.

### Views and core migrations
The views read core tables (`emr_condition`, `emr_encounter`). Postgres won't let a core
migration alter or drop a column that a view uses. So the plugin drops its views before every
`migrate` and recreates them afterwards (`pre_migrate` / `post_migrate`). If you ever run raw
DDL on those tables outside `migrate`, run `python manage.py migrate care_icd10` afterwards to
recreate the views.

## Metabase setup
1. Sync the database schema. In the Data Model, set `icd10_condition.facility_id` → `facility_facility.id`,
   `patient_id` → `emr_patient.id` and `encounter_id` → `emr_encounter.id`.
2. Turn `icd10_condition` into a **Model** and add filters on `verification_status`, dates and facility.
3. Grant Metabase's DB user `SELECT` on the four objects above, plus the core tables you join.
4. **Turn on result caching** (Admin → Performance). Every query here scans all conditions:
   expect about 0.7 s per million conditions. Caching for a few hours makes dashboards cheap. At tens of millions of
   rows, pre-aggregate (see the cost notes at the end).

## Reference SQL

The conventions below apply to every query:
- **Counting:** count encounters with `count(DISTINCT encounter_id)` and patients with `count(DISTINCT patient_id)`.
  One encounter often has several conditions.
- **Status filter:** exclude `refuted` and `entered_in_error`, as every query below does. Tighten it to
  `verification_status = 'confirmed'` for strict reporting.
- **Dates:** `encounter_date` is when the encounter started, and `created_date` is when the condition was recorded.
  Metabase variables are shown as `[[AND … {{var}}]]` optional clauses. Delete them for plain SQL.

### 1. Encounters by ICD-10 chapter
```sql
SELECT chapter_number, chapter_code, chapter_title,
       count(DISTINCT encounter_id) AS encounters,
       count(DISTINCT patient_id)   AS patients,
       count(*)                     AS conditions
FROM icd10_condition
WHERE verification_status NOT IN ('refuted', 'entered_in_error')
  AND encounter_id IS NOT NULL
  [[AND encounter_date >= {{from_date}}]]
  [[AND encounter_date <  {{to_date}}]]
  [[AND facility_id = {{facility_id}}]]
GROUP BY 1, 2, 3
ORDER BY encounters DESC;
```

### 2. Drill-down: blocks within a chapter
```sql
SELECT block_code, block_title, count(DISTINCT encounter_id) AS encounters
FROM icd10_condition
WHERE verification_status NOT IN ('refuted', 'entered_in_error')
  AND chapter_number = '10'            -- Diseases of the respiratory system
GROUP BY 1, 2
ORDER BY encounters DESC;
```

### 3. Top 20 categories (3-character codes)
```sql
SELECT category_code, category_title,
       count(DISTINCT encounter_id) AS encounters,
       count(DISTINCT patient_id)   AS patients
FROM icd10_condition
WHERE verification_status NOT IN ('refuted', 'entered_in_error')
  AND category_code IS NOT NULL
GROUP BY 1, 2
ORDER BY encounters DESC
LIMIT 20;
```

### 4. Monthly trend by chapter
```sql
SELECT date_trunc('month', encounter_date)::date AS month,
       chapter_title,
       count(DISTINCT encounter_id) AS encounters
FROM icd10_condition
WHERE verification_status NOT IN ('refuted', 'entered_in_error')
  AND encounter_date >= now() - interval '12 months'
GROUP BY 1, 2
ORDER BY 1, 3 DESC;
```

### 5. Chapter × facility (encounters and share of the facility's encounters)
```sql
SELECT f.name AS facility, c.chapter_title,
       count(DISTINCT c.encounter_id) AS encounters,
       round(100.0 * count(DISTINCT c.encounter_id)
             / sum(count(DISTINCT c.encounter_id)) OVER (PARTITION BY f.name), 1) AS pct_of_facility
FROM icd10_condition c
JOIN facility_facility f ON f.id = c.facility_id
WHERE c.verification_status NOT IN ('refuted', 'entered_in_error')
GROUP BY 1, 2
ORDER BY 1, 3 DESC;
```
`pct_of_facility` is out of the facility's chapter-encounter counts. An encounter with conditions in
two chapters is counted in both, so the shares can add up to more than 100.

### 6. Patients by chapter, sex and age band
```sql
SELECT c.chapter_title, p.gender,
       CASE WHEN age < 5 THEN '0-4' WHEN age < 15 THEN '5-14' WHEN age < 30 THEN '15-29'
            WHEN age < 45 THEN '30-44' WHEN age < 60 THEN '45-59' ELSE '60+' END AS age_band,
       count(DISTINCT c.patient_id) AS patients
FROM icd10_condition c
JOIN emr_patient p ON p.id = c.patient_id
CROSS JOIN LATERAL (
  SELECT extract(year FROM c.created_date)
         - coalesce(extract(year FROM p.date_of_birth), p.year_of_birth) AS age
) a
WHERE c.verification_status NOT IN ('refuted', 'entered_in_error')
  AND a.age IS NOT NULL
GROUP BY 1, 2, 3
ORDER BY 1, 2, 3;
```

### 7. Condition groups by code range (e.g. NCDs)
ICD-10 codes sort as text, so ranges work with `BETWEEN` on `category_code`:
```sql
SELECT ncd_group,
       count(DISTINCT patient_id)   AS patients,
       count(DISTINCT encounter_id) AS encounters
FROM (
  SELECT patient_id, encounter_id,
         CASE
           WHEN category_code BETWEEN 'E10' AND 'E14' THEN 'Diabetes mellitus'
           WHEN category_code BETWEEN 'I10' AND 'I15' THEN 'Hypertensive diseases'
           WHEN category_code BETWEEN 'I20' AND 'I25' THEN 'Ischaemic heart diseases'
           WHEN category_code BETWEEN 'J40' AND 'J47' THEN 'Chronic lower respiratory diseases'
           WHEN category_code BETWEEN 'C00' AND 'D48' THEN 'Neoplasms'
         END AS ncd_group
  FROM icd10_condition
  WHERE verification_status NOT IN ('refuted', 'entered_in_error')
    AND clinical_status IN ('active', 'recurrence', 'relapse')
) x
WHERE ncd_group IS NOT NULL
GROUP BY 1
ORDER BY patients DESC;
```

### 8. Mapping coverage over time (data-quality card)
```sql
SELECT date_trunc('month', created_date)::date AS month,
       count(*) AS conditions,
       round(100.0 * count(*) FILTER (WHERE icd10_code IS NULL) / count(*), 2) AS pct_unmapped
FROM icd10_condition
GROUP BY 1
ORDER BY 1;
```
A rising `pct_unmapped` usually means CARE's SNOMED edition is newer than the loaded map. Reload it.

### 9. Most frequent unmapped SNOMED concepts
```sql
SELECT snomed_code, snomed_display, count(*) AS conditions
FROM icd10_condition
WHERE icd10_code IS NULL
GROUP BY 1, 2
ORDER BY conditions DESC
LIMIT 50;
```

### 10. Secondary codes (external causes of injury)
These come from map groups 2 and up, which the primary view leaves out:
```sql
SELECT ic.block_code, ic.block_title, count(DISTINCT c.encounter_id) AS encounters
FROM icd10_condition c
JOIN icd10_snomed_map m ON m.snomed_code = c.snomed_code AND m.map_group > 1
JOIN icd10_code ic ON ic.code = m.icd10_code
WHERE ic.chapter_number = '20'          -- External causes of morbidity and mortality
  AND c.verification_status NOT IN ('refuted', 'entered_in_error')
GROUP BY 1, 2
ORDER BY encounters DESC;
```

## Cost notes
Measured on 3M synthetic conditions (Postgres 17, laptop Docker). The cost of query 1 is a full
scan of `emr_condition` plus the `count(DISTINCT)` sort. The ICD join itself is negligible.

| Conditions | Query 1, all time, uncached |
|---|---|
| 3M | ~2 s |
| 10M (extrapolated) | ~7 s |
| 30M (extrapolated) | ~20 s |

Date and facility filters help only somewhat (1.2–1.5 s at 3M). A materialized view doesn't help
`count(DISTINCT)`. A daily rollup keyed by **encounter date**, facility and chapter answered the same question in
40 ms. Add one (a table plus a nightly Celery task) if caching isn't enough at your size.

## Development
```bash
python manage.py test care_icd10.tests --settings=config.settings.test --keepdb
```
