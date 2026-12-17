"""Reporting views over core tables, for Metabase and other BI tools.

They are dropped before every `migrate` and recreated after it, so a core migration that
alters or drops a column they read never fails with "cannot alter type of a column used by
a view". That is also why they are not Django migrations.
"""

from django.db import connection

PRIMARY = """
CREATE VIEW icd10_primary AS
SELECT DISTINCT ON (m.snomed_code)
       m.snomed_code, c.code AS icd10_code, c.title AS icd10_title,
       c.category_code, c.category_title, c.block_code, c.block_title,
       c.chapter_number, c.chapter_code, c.chapter_title
FROM icd10_snomed_map m
JOIN icd10_code c ON c.code = m.icd10_code
WHERE m.map_group = 1
-- Unconditional rule first; the 50 sex/age-conditional-only concepts take priority 1.
ORDER BY m.snomed_code, (m.map_rule IN ('TRUE', 'OTHERWISE TRUE')) DESC, m.map_priority
"""

CONDITION = """
CREATE VIEW icd10_condition AS
SELECT cond.id AS condition_id, cond.external_id, cond.patient_id, cond.encounter_id,
       enc.facility_id, cond.category, cond.clinical_status, cond.verification_status,
       cond.recorded_date, cond.created_date, enc.created_date AS encounter_date,
       cond.code->>'code' AS snomed_code, cond.code->>'display' AS snomed_display,
       p.icd10_code, p.icd10_title, p.category_code, p.category_title,
       p.block_code, p.block_title, p.chapter_number, p.chapter_code,
       COALESCE(p.chapter_title, 'Not classifiable in ICD-10') AS chapter_title
FROM emr_condition cond
LEFT JOIN emr_encounter enc ON enc.id = cond.encounter_id
LEFT JOIN icd10_primary p ON p.snomed_code = cond.code->>'code'
WHERE NOT cond.deleted AND cond.code->>'system' = 'http://snomed.info/sct'
"""


def drop_views(**kwargs):
    with connection.cursor() as cur:
        cur.execute("DROP VIEW IF EXISTS icd10_condition, icd10_primary")


def create_views(**kwargs):
    drop_views()
    # After `migrate care_icd10 zero` the tables are gone; leave the views out too.
    if "icd10_snomed_map" not in connection.introspection.table_names():
        return
    with connection.cursor() as cur:
        cur.execute(PRIMARY)
        cur.execute(CONDITION)
