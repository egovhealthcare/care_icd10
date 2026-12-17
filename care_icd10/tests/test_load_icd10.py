import tempfile
from pathlib import Path

from django.core.management import call_command
from django.db import connection
from model_bakery import baker

from care.emr.models import Condition
from care.utils.tests.base import CareAPITestBase
from care_icd10.models import Icd10Code

CLAML = """<?xml version="1.0" encoding="UTF-8"?>
<ClaML version="2.0.0">
 <Class code="XIII" kind="chapter"><Rubric kind="preferred"><Label>Musculoskeletal</Label></Rubric></Class>
 <Class code="M40-M54" kind="block"><SuperClass code="XIII"/><Rubric kind="preferred"><Label>Dorsopathies</Label></Rubric></Class>
 <Class code="M50-M54" kind="block"><SuperClass code="M40-M54"/><Rubric kind="preferred"><Label>Other dorsopathies</Label></Rubric></Class>
 <Class code="M53" kind="category"><SuperClass code="M50-M54"/><Rubric kind="preferred"><Label>Other dorsopathies NEC</Label></Rubric></Class>
 <Class code="M53.3" kind="category"><SuperClass code="M53"/><Rubric kind="preferred"><Label>Sacrococcygeal disorders</Label></Rubric></Class>
 <Class code="XXII" kind="chapter"><Rubric kind="preferred"><Label>Special purposes</Label></Rubric></Class>
 <Class code="U00-U49" kind="block"><SuperClass code="XXII"/><Rubric kind="preferred"><Label>Provisional</Label></Rubric></Class>
</ClaML>"""

HEADER = "snomed_concept_id,icd10_code,icd10_name,icd10_chapter_number,icd10_chapter_label,mapGroup,mapPriority,mapRule,mapAdvice\n"
MAP = HEADER + "\n".join(
    [
        # unconditional
        "100,M53.3,Sacrococcygeal disorders,13,Musculoskeletal,1,1,TRUE,ALWAYS M53.3",
        # 5th character not listed by WHO -> hierarchy from parent M53.3
        "200,M53.39,Sacrococcygeal: site unspecified,13,Musculoskeletal,1,1,TRUE,ALWAYS M53.39",
        # conditional-only concept: priority 1 wins; plus a second group that must be ignored
        "300,M53.3,Sacrococcygeal disorders,13,Musculoskeletal,1,2,IFA 248152002 | Female |,IF FEMALE CHOOSE M53.3",
        "300,M53.39,Sacrococcygeal: site unspecified,13,Musculoskeletal,1,1,IFA 248153007 | Male |,IF MALE CHOOSE M53.39",
        "300,U09.9,Post COVID-19 condition,22,Special purposes,2,1,TRUE,ALWAYS U09.9",
        # code added after 2016 -> block found by range, chapter "9"-style number normalised
        "400,U09.9,Post COVID-19 condition,22,Special purposes,1,1,TRUE,ALWAYS U09.9",
    ]
)


class LoadIcd10Test(CareAPITestBase):
    def test_load_and_condition_view(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "c.xml").write_text(CLAML)
            (Path(d) / "m.csv").write_text(MAP)
            call_command("load_icd10", map=f"{d}/m.csv", claml=f"{d}/c.xml")
            call_command(
                "load_icd10", map=f"{d}/m.csv", claml=f"{d}/c.xml"
            )  # re-runnable

        m5339 = Icd10Code.objects.get(code="M53.39")
        self.assertEqual(
            (m5339.source, m5339.category_code, m5339.block_code, m5339.chapter_number),
            ("map", "M53", "M50-M54", "13"),
        )  # innermost block
        u099 = Icd10Code.objects.get(code="U09.9")
        self.assertEqual((u099.block_code, u099.chapter_code), ("U00-U49", "XXII"))

        patient = self.create_patient()
        encounter = baker.make(
            "emr.Encounter",
            patient=patient,
            facility=self.create_facility(self.create_user()),
        )
        for code, system in [
            ("300", "http://snomed.info/sct"),
            ("999", "http://snomed.info/sct"),
            ("100", "http://loinc.org"),
        ]:
            baker.make(
                Condition,
                patient=patient,
                encounter=encounter,
                code={"system": system, "code": code, "display": code},
            )

        with connection.cursor() as cur:
            cur.execute(
                "SELECT snomed_code, icd10_code, chapter_title, facility_id "
                "FROM care_icd10_condition ORDER BY snomed_code"
            )
            rows = cur.fetchall()
        self.assertEqual(
            rows,
            [
                (
                    "300",
                    "M53.39",
                    "Musculoskeletal",
                    encounter.facility_id,
                ),  # group 2 ignored
                (
                    "999",
                    None,
                    "Not classifiable in ICD-10",
                    encounter.facility_id,
                ),  # unmapped kept
            ],
        )  # non-SNOMED condition excluded
