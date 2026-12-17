from django.apps import AppConfig
from django.db.models.signals import post_migrate, pre_migrate

PLUGIN_NAME = "care_icd10"


class CareIcd10Config(AppConfig):
    name = PLUGIN_NAME
    verbose_name = "Care ICD-10"

    def ready(self):
        from care_icd10.views import create_views, drop_views

        # Both signals fire once per app around the whole migrate run; listen for ours only.
        pre_migrate.connect(
            drop_views, sender=self, dispatch_uid="care_icd10_drop_views"
        )
        post_migrate.connect(
            create_views, sender=self, dispatch_uid="care_icd10_create_views"
        )
