# Setting up care_icd10

This guide installs the plugin on a CARE deployment and loads its two reference tables. It takes
about 10 minutes. The plugin has no API or UI; when you're done you'll have the
`icd10_condition` view ready for Metabase.

You need:
- Shell access to the CARE backend container (`docker compose exec` or `kubectl exec`).
- The SNOMED CT RF2 map file, hosted somewhere the container can download it (step 1).

## 1. Get the seed files

Two files go into the loader. Neither is in this repository, and neither may be committed to it:
both are licensed by their owners.

### ICD-10 2016 ClaML (WHO), public

| | |
|---|---|
| File | `icd102016en.xml.zip` (about 670 KB) |
| URL | <https://icdcdn.who.int/icd10/claml/icd102016en.xml.zip> |
| Listed at | <https://icdcdn.who.int/icd10/index.html> |
| Gives | The name, category, block and chapter of every ICD-10 code |

Use the **2016** edition, because the SNOMED map targets ICD-10 2016. The container downloads
it directly in step 3, so you don't need to fetch it yourself.

### SNOMED CT → ICD-10 map (SNOMED International), licensed

| | |
|---|---|
| File | `Snapshot/Refset/Map/der2_iisssccRefset_ExtendedMapSnapshot_INT_<date>.txt` inside the SNOMED CT International Edition RF2 release. It's the extended map, refset `447562003` |
| Where to download RF2 | India: [NRCeS](https://www.nrces.in/), India's SNOMED National Release Centre. Elsewhere: your National Release Centre or the [SNOMED MLDS](https://mlds.ihtsdotools.org/) |
| Licence | SNOMED CT Affiliate Licence (free in member countries, India included). The release needs a login, so it can't be fetched anonymously |

The loader reads this file **as released, unchanged** (`--rf2`). Take the one file out of the
release zip, so the download stays small. Passing the whole release `.zip` also works; the loader
then reads only its `Snapshot` map files.

**Host it privately.** Upload the file to private storage that the backend can reach, such as an
S3/GCS/MinIO bucket. Create a short-lived pre-signed URL for step 3. Don't put it on a public URL:
the licence doesn't allow redistribution.

**Already have a flattened map CSV** (`snomed_to_icd10_map.csv`)? Load it with `--map` instead of
`--rf2`; everything else is the same. Its header must be
`snomed_concept_id,icd10_code,icd10_name,icd10_chapter_number,icd10_chapter_label,mapGroup,mapPriority,mapRule,mapAdvice`.
From the same map release, both routes produce identical tables.

## 2. Install the plugin

CARE installs plugins from the `ADDITIONAL_PLUGS` JSON. Add this entry:

```json
{"name": "care_icd10", "package_name": "git+https://github.com/egovhealthcare/care_icd10.git", "version": "@main", "configs": {}}
```

`ADDITIONAL_PLUGS` must be set in **two places**:
1. **At image build.** `docker/prod.Dockerfile` reads it as a build arg and runs
   `install_plugins.py`, which pip-installs the package.
2. **At runtime** for the backend and Celery. `config/settings/base.py` reads it to add
   `care_icd10` to `INSTALLED_APPS`.

Pin `version` to a tag or commit (for example `@v0.1.0`) once one exists, rather than `@main`.

Rebuild and redeploy, then create the tables and views:

```bash
docker compose exec backend python manage.py migrate care_icd10
```

The plugin doesn't need any settings, and it adds no Celery tasks.

## 3. Load the data inside the container

Open a shell in the backend container. Download both files into a temporary directory, load them,
then delete the files. The container already has `curl`.

**Docker Compose:**

```bash
docker compose exec backend bash
```

**Kubernetes** (use your namespace and deployment name):

```bash
kubectl exec -it deploy/care-backend -- bash
```

Then, inside the container:

```bash
# The pre-signed URL from step 1. The single quotes keep the '&' in it intact.
MAP_URL='https://<bucket>/der2_iisssccRefset_ExtendedMapSnapshot_INT_<date>.txt?<signature>'

D=$(mktemp -d)
curl -fsSL -o "$D/claml.zip" https://icdcdn.who.int/icd10/claml/icd102016en.xml.zip
curl -fsSL -o "$D/map.txt" "$MAP_URL"

python manage.py load_icd10 --rf2 "$D/map.txt" --claml "$D/claml.zip"
rm -rf "$D"
```

The load takes about 10 seconds. With the map release this was tested on, it prints:

```
Loaded 13311 ICD-10 codes (11133 WHO, 2178 map-only) and 123337 map rows.
```

The counts change with the map release. The command replaces both tables in one transaction, so
it's safe to re-run. If it fails, nothing changes.

**No outbound internet in the container?** Download both files on a machine that has it, then copy
them in:
- Docker Compose: `docker compose cp map.txt backend:/tmp/map.txt`
- Kubernetes: `kubectl cp map.txt <pod>:/tmp/map.txt`

Copy `claml.zip` the same way, then run the `load_icd10` line with those paths.

## 4. Check it worked

The CARE image has no `psql`, so run the checks through Django, still inside the container:

```bash
python manage.py shell <<'PY'
from django.db import connection
with connection.cursor() as c:
    for sql in [
        "SELECT source, count(*) FROM icd10_code GROUP BY 1",       # who ≈ 11133, map ≈ 2178
        "SELECT count(*) FROM icd10_snomed_map",                     # ≈ 123337
        "SELECT count(*) FROM icd10_code WHERE chapter_number = ''",  # 0
        "SELECT chapter_title, count(*) FROM icd10_condition GROUP BY 1 ORDER BY 2 DESC",
    ]:
        c.execute(sql)
        print(c.fetchall())
PY
```

You can also paste the same SQL into Metabase's SQL editor.

If every condition shows `Not classifiable in ICD-10`, check that conditions use
`http://snomed.info/sct` codes. Also check that the map loaded (second query above).

Next, connect Metabase and use the reference queries: see the
[README](../README.md#metabase-setup).

## 5. Keep it current

- **New SNOMED map release:** upload the new Snapshot map file and re-run step 3. No migration is needed.
- **Plugin upgrade:** redeploy and run `python manage.py migrate`. The plugin drops and recreates
  its views around every `migrate`, so core migrations are never blocked by them.
- **Data drift:** README query 8 shows the share of unmapped conditions by month. If it rises,
  CARE is coding against a newer SNOMED edition than the loaded map, and the map needs reloading.

## Attribution

When ICD-10 content appears on dashboards, cite it: *International Classification of Diseases,
Tenth Revision (ICD-10), 2016 version. Geneva: World Health Organization.* SNOMED CT content is
used under the SNOMED CT Affiliate Licence.
