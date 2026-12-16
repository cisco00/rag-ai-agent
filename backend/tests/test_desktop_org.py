import asyncio
import importlib


def test_desktop_get_current_org_creates_and_reuses(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "desktop")
    monkeypatch.setenv("ADMIN_DB_URL", f"sqlite:///{tmp_path/'a.db'}")
    import models
    importlib.reload(models)
    models.init_admin_db()
    import dependencies
    importlib.reload(dependencies)
    org1 = asyncio.run(dependencies.get_current_org(None))
    org2 = asyncio.run(dependencies.get_current_org(None))
    assert org1.api_key == org2.api_key and org1.api_key.startswith("desktop-")
    # an explicit valid key resolves to that org
    assert asyncio.run(dependencies.get_current_org(org1.api_key)).id == org1.id
