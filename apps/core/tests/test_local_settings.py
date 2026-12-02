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


@pytest.mark.parametrize("module", [LOCAL, "config.settings.test"])
def test_local_and_test_settings_never_ship_to_axiom(
    monkeypatch: pytest.MonkeyPatch, module: str
) -> None:
    """A token in a developer's .env must not send local or test lines to production."""
    monkeypatch.setenv("DJANGO_SECRET_KEY", "placeholder-for-tests")
    monkeypatch.setenv("AXIOM_TOKEN", "placeholder-token")
    monkeypatch.setenv(
        "AXIOM_URL", "https://eu-central-1.aws.edge.axiom.co/v1/ingest/SiteProd"
    )
    # Load base again too: its LOGGING is built when the module is imported.
    monkeypatch.delitem(sys.modules, "config.settings.base", raising=False)
    monkeypatch.delitem(sys.modules, module, raising=False)
    loaded = importlib.import_module(module)

    assert loaded.LOGGING["root"]["handlers"] == ["stdout"]
    assert "axiom" not in loaded.LOGGING["handlers"]
