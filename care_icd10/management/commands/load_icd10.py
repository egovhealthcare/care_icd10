"""Load (or reload) the ICD-10 hierarchy and the SNOMED CT → ICD-10 map.

    python manage.py load_icd10 --map snomed_to_icd10_map.csv --claml icd102016en.xml.zip
    python manage.py load_icd10 --rf2 SnomedCT_InternationalRF2_<date>.zip --claml icd102016en.xml.zip

Replaces both tables in one transaction, so it is safe to re-run for a new map release.
"""

import csv
import io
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
# Official SNOMED CT RF2 extended map (Snapshot) and the ICD-10 map's refset.
RF2_MAP = "der2_iisssccRefset_ExtendedMapSnapshot"
RF2_COLUMNS = {
    "active",
    "refsetId",
    "referencedComponentId",
    "mapGroup",
    "mapPriority",
    "mapRule",
    "mapAdvice",
    "mapTarget",
}
ICD10_REFSET = "447562003"
# Codes added to ICD-10 after the 2016 ClaML that the map targets. RF2 carries codes only.
POST_2016 = {
    "U08.9": "Personal history of COVID-19, unspecified",
    "U09.9": "Post COVID-19 condition, unspecified",
    "U10.9": "Multisystem inflammatory syndrome associated with COVID-19, unspecified",
    "U12.9": "COVID-19 vaccines causing adverse effects in therapeutic use, unspecified",
}
ROMAN = {
    r: i
    for i, r in enumerate(
        "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX XXI XXII".split(),
        1,
    )
}


def preferred(el):
    return next(
        (
            "".join(r.find("Label").itertext()).strip()
            for r in el.findall("Rubric")
            if r.get("kind") == "preferred"
        ),
        "",
    )


def modifier_titles(root, classes):
    """Titles of codes that ClaML defines only through modifiers: E10 + ".0" ("With coma") is
    E10.0 "Type 1 diabetes mellitus: With coma"; M53.3 + "9" (5th-character site) is M53.39.
    Used only to name map codes that WHO 2016 does not list as classes."""
    suffixes = {}
    for mc in root.iter("ModifierClass"):
        suffixes.setdefault(mc.get("modifier"), []).append(
            (mc.get("code"), preferred(mc))
        )
    children = {}
    for code, (_, _, parent) in classes.items():
        children.setdefault(parent, []).append(code)
    excluded = {
        (c.get("code"), e.get("code"))
        for c in root.iter("Class")
        for e in c.iter("ExcludeModifier")
    }
    names = {}
    for c in root.iter("Class"):
        for mb in c.findall("ModifiedBy"):
            mod, stack = mb.get("code"), [c.get("code")]
            while (
                stack
            ):  # the class and its subtree, unless a subtree excludes the modifier
                code = stack.pop()
                if (code, mod) in excluded:
                    continue
                stack += children.get(code, [])
                if classes[code][0] != "category":
                    continue
                for suffix, title in suffixes.get(mod, []):
                    # ".0" extends a 3-character category, "0" a 4-character one.
                    if (len(code) == 3) == suffix.startswith("."):
                        names.setdefault(code + suffix, f"{classes[code][1]}: {title}")
    return names


def read_claml(path):
    """Return ({code: Icd10Code} for every WHO category, [blocks], {modifier code: title})."""
    p = Path(path)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            name = next(n for n in z.namelist() if n.endswith(".xml"))
            root = ET.fromstring(z.read(name))
    else:
        root = ET.parse(p).getroot()

    classes = {}
    for c in root.iter("Class"):
        title = preferred(c)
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
            blocks.append((code, title, chapter, classes[chapter][1]))
    return codes, blocks, modifier_titles(root, classes)


def read_map(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = MAP_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise CommandError(f"map CSV is missing columns: {sorted(missing)}")
        return list(reader)


def read_rf2(path):
    """Rows of the official RF2 extended map (a release .zip or the Snapshot .txt), in the map
    CSV's shape. RF2 has no ICD-10 names or chapters: those come from the ClaML."""
    p = Path(path)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            names = [n for n in z.namelist() if Path(n).name.startswith(RF2_MAP)]
            if not names:
                raise CommandError(f"no {RF2_MAP}*.txt in {path}")
            texts = [z.read(n).decode("utf-8-sig") for n in names]
    else:
        texts = [p.read_text(encoding="utf-8-sig")]
    rows = []
    for text in texts:
        reader = csv.DictReader(
            io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE
        )
        missing = RF2_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise CommandError(f"RF2 map file is missing columns: {sorted(missing)}")
        rows += [
            {
                "snomed_concept_id": r["referencedComponentId"],
                "icd10_code": r["mapTarget"],
                "icd10_name": "",
                "icd10_chapter_number": "",
                "icd10_chapter_label": "",
                "mapGroup": r["mapGroup"],
                "mapPriority": r["mapPriority"],
                "mapRule": r["mapRule"],
                "mapAdvice": r["mapAdvice"],
            }
            for r in reader
            if r["active"] == "1" and r["refsetId"] == ICD10_REFSET and r["mapTarget"]
        ]
    return rows


def code_from_map(row, codes, blocks, names):
    """Hierarchy for a map code WHO 2016 does not list: copy the nearest parent (M53.39, T08.X0),
    else the block whose range holds it (codes added after 2016, e.g. U09.9 post COVID-19)."""
    code = row["icd10_code"]
    parent = next(
        (codes[p] for p in (code[:5], code[:4], code[:3]) if p in codes), None
    )
    if parent:
        return Icd10Code(
            code=code,
            # RF2 has no names: build them from ClaML modifiers, else borrow the parent's.
            title=row["icd10_name"] or names.get(code) or parent.title,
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
    block_code, block_title, chapter, chapter_title = max(
        held,
        key=lambda b: (b[0][:3], [-ord(ch) for ch in b[0][4:]]),
        default=("", "", "", ""),
    )
    title = row["icd10_name"] or POST_2016.get(code, "")
    return Icd10Code(
        code=code,
        title=title,
        category_code=cat,
        category_title=title if code == cat else "",
        block_code=block_code,
        block_title=block_title,
        # Chapter from the ClaML block's parent; the CSV's columns only without --claml.
        chapter_number=f"{ROMAN[chapter]:02d}"
        if chapter
        else row["icd10_chapter_number"].zfill(2),
        chapter_code=chapter,
        chapter_title=chapter_title or row["icd10_chapter_label"],
        source="map",
    )


class Command(BaseCommand):
    help = "Load the WHO ICD-10 hierarchy and the SNOMED CT → ICD-10 map (replaces existing rows)."

    def add_arguments(self, parser):
        source = parser.add_mutually_exclusive_group(required=True)
        source.add_argument("--map", help="SNOMED → ICD-10 map CSV")
        source.add_argument(
            "--rf2",
            help="Official SNOMED CT RF2 release .zip, or its ExtendedMapSnapshot .txt "
            "(needs --claml for ICD-10 names and chapters)",
        )
        parser.add_argument("--claml", help="WHO ICD-10 2016 ClaML (.xml or .xml.zip)")

    def handle(self, *args, **opts):
        if opts["rf2"] and not opts["claml"]:
            raise CommandError(
                "--rf2 needs --claml: RF2 has no ICD-10 names or chapters."
            )
        codes, blocks, names = (
            read_claml(opts["claml"]) if opts["claml"] else ({}, [], {})
        )
        if not codes:
            self.stderr.write(
                "No --claml given: block and category titles will be empty."
            )
        rows = read_rf2(opts["rf2"]) if opts["rf2"] else read_map(opts["map"])
        who = len(codes)
        for row in rows:
            if row["icd10_code"] not in codes:
                codes[row["icd10_code"]] = code_from_map(row, codes, blocks, names)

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
