"""Load (or reload) the ICD-10 hierarchy and the SNOMED CT → ICD-10 map.

    python manage.py load_icd10 --map snomed_to_icd10_map.csv --claml icd102016en.xml.zip

Replaces both tables in one transaction, so it is safe to re-run for a new map release.
"""

import csv
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from care_icd10.models import Icd10Code, SnomedIcd10Map

MAP_COLUMNS = {
    "snomed_concept_id",
    "icd10_code",
    "icd10_name",
    "icd10_chapter_number",
    "icd10_chapter_label",
    "mapGroup",
    "mapPriority",
    "mapRule",
    "mapAdvice",
}
ROMAN = {
    r: i
    for i, r in enumerate(
        "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX XXI XXII".split(),
        1,
    )
}


def read_claml(path):
    """Return ({code: Icd10Code} for every WHO category, [blocks]) with hierarchy resolved."""
    p = Path(path)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            name = next(n for n in z.namelist() if n.endswith(".xml"))
            root = ET.fromstring(z.read(name))
    else:
        root = ET.parse(p).getroot()

    classes = {}
    for c in root.iter("Class"):
        title = next(
            (
                "".join(r.find("Label").itertext()).strip()
                for r in c.findall("Rubric")
                if r.get("kind") == "preferred"
            ),
            "",
        )
        sup = c.find("SuperClass")
        classes[c.get("code")] = (
            c.get("kind"),
            title,
            sup.get("code") if sup is not None else None,
        )

    codes = {}
    for code, (kind, title, parent) in classes.items():
        if kind != "category":
            continue
        block = chapter = None
        node = parent
        while node:
            k, _, up = classes[node]
            if k == "block" and block is None:
                block = node  # innermost block (ICD-10 nests some blocks)
            elif k == "chapter":
                chapter = node
            node = up
        cat = code[:3]
        codes[code] = Icd10Code(
            code=code,
            title=title,
            category_code=cat,
            category_title=classes.get(cat, ("", "", None))[1],
            block_code=block or "",
            block_title=classes[block][1] if block else "",
            chapter_number=f"{ROMAN[chapter]:02d}",
            chapter_code=chapter,
            chapter_title=classes[chapter][1],
            source="who",
        )
    blocks = []
    for code, (kind, title, parent) in classes.items():
        if kind == "block":
            chapter = parent
            while classes[chapter][0] != "chapter":
                chapter = classes[chapter][2]
            blocks.append((code, title, chapter))
    return codes, blocks


def read_map(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = MAP_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise CommandError(f"map CSV is missing columns: {sorted(missing)}")
        return list(reader)


def code_from_map(row, codes, blocks):
    """Hierarchy for a map code WHO 2016 does not list: copy the nearest parent (M53.39, T08.X0),
    else the block whose range holds it (codes added after 2016, e.g. U09.9 post COVID-19)."""
    code = row["icd10_code"]
    parent = next(
        (codes[p] for p in (code[:5], code[:4], code[:3]) if p in codes), None
    )
    if parent:
        return Icd10Code(
            code=code,
            title=row["icd10_name"],
            category_code=parent.category_code,
            category_title=parent.category_title,
            block_code=parent.block_code,
            block_title=parent.block_title,
            chapter_number=parent.chapter_number,
            chapter_code=parent.chapter_code,
            chapter_title=parent.chapter_title,
            source="map",
        )
    cat = code[:3]
    # Innermost block whose range holds the category: latest start, then earliest end.
    held = [b for b in blocks if b[0][:3] <= cat <= b[0][4:]]
    block_code, block_title, chapter = max(
        held,
        key=lambda b: (b[0][:3], [-ord(ch) for ch in b[0][4:]]),
        default=("", "", ""),
    )
    return Icd10Code(
        code=code,
        title=row["icd10_name"],
        category_code=cat,
        category_title=row["icd10_name"] if code == cat else "",
        block_code=block_code,
        block_title=block_title,
        chapter_number=row["icd10_chapter_number"].zfill(2),
        chapter_code=chapter,
        chapter_title=row["icd10_chapter_label"],
        source="map",
    )


class Command(BaseCommand):
    help = "Load the WHO ICD-10 hierarchy and the SNOMED CT → ICD-10 map (replaces existing rows)."

    def add_arguments(self, parser):
        parser.add_argument("--map", required=True, help="SNOMED → ICD-10 map CSV")
        parser.add_argument("--claml", help="WHO ICD-10 2016 ClaML (.xml or .xml.zip)")

    def handle(self, *args, **opts):
        codes, blocks = read_claml(opts["claml"]) if opts["claml"] else ({}, [])
        if not codes:
            self.stderr.write(
                "No --claml given: block and category titles will be empty."
            )
        rows = read_map(opts["map"])
        who = len(codes)
        for row in rows:
            if row["icd10_code"] not in codes:
                codes[row["icd10_code"]] = code_from_map(row, codes, blocks)

        with transaction.atomic():
            SnomedIcd10Map.objects.all().delete()
            Icd10Code.objects.all().delete()
            Icd10Code.objects.bulk_create(codes.values(), batch_size=5000)
            SnomedIcd10Map.objects.bulk_create(
                (
                    SnomedIcd10Map(
                        snomed_code=r["snomed_concept_id"],
                        icd10_code_id=r["icd10_code"],
                        map_group=int(r["mapGroup"]),
                        map_priority=int(r["mapPriority"]),
                        map_rule=r["mapRule"],
                        map_advice=r["mapAdvice"],
                    )
                    for r in rows
                ),
                batch_size=5000,
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Loaded {len(codes)} ICD-10 codes ({who} WHO, {len(codes) - who} map-only) "
                f"and {len(rows)} map rows."
            )
        )
