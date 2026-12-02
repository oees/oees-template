import importlib
import sys

import pytest
from django.utils.module_loading import import_string

LOCAL = "config.settings.local"


def test_local_settings_name_only_classes_that_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """compose runs config.settings.local: a removed package must not stay named."""
    monkeypatch.setenv("DJANGO_SECRET_KEY", "placeholder-for-tests")
    monkeypatch.delitem(sys.modules, LOCAL, raising=False)
    local = importlib.import_module(LOCAL)

    for setting in ("DEFAULT_AUTHENTICATION_CLASSES", "DEFAULT_RENDERER_CLASSES"):
        for dotted_path in local.REST_FRAMEWORK.get(setting, []):
            import_string(dotted_path)
    for app in local.INSTALLED_APPS:
        importlib.import_module(app)
