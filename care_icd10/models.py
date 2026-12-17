from django.db import models


class Icd10Code(models.Model):
    """WHO ICD-10 (2016) code with its full hierarchy, denormalised for BI tools."""

    code = models.CharField(max_length=10, primary_key=True)
    title = models.TextField()
    category_code = models.CharField(max_length=3, db_index=True)
    category_title = models.TextField(blank=True)
    block_code = models.CharField(max_length=7, blank=True, db_index=True)
    block_title = models.TextField(blank=True)
    chapter_number = models.CharField(max_length=2, db_index=True)  # "01".."22"
    chapter_code = models.CharField(max_length=5, blank=True)  # "I".."XXII"
    chapter_title = models.TextField(blank=True)
    # "who" = listed in the WHO ClaML; "map" = only used by the SNOMED map
    # (5th-character subclassifications, .X placeholders), hierarchy taken from its parent.
    source = models.CharField(max_length=3)

    class Meta:
        db_table = "icd10_code"


class SnomedIcd10Map(models.Model):
    """One row of the SNOMED CT → ICD-10 extended map (refset 447562003)."""

    snomed_code = models.CharField(max_length=20, db_index=True)
    icd10_code = models.ForeignKey(
        Icd10Code, on_delete=models.CASCADE, db_column="icd10_code"
    )
    map_group = models.PositiveSmallIntegerField()
    map_priority = models.PositiveSmallIntegerField()
    map_rule = models.TextField()
    map_advice = models.TextField()

    class Meta:
        db_table = "icd10_snomed_map"
