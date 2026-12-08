import gzip
import json


def test_invalid_snapshot_keeps_previous_snapshot(app_module, monkeypatch):
    from services import discovery_service

    previous = {"version": "old", "dimensions": 256, "items": []}
    monkeypatch.setattr(
        discovery_service,
        "_snapshot_cache",
        {
            "checked": 0,
            "path": "old.json",
            "snapshot": previous,
        },
    )
    monkeypatch.setattr(
        discovery_service.database,
        "get_recommendation_state",
        lambda: {
            "active_path": "new.json",
        },
    )
    monkeypatch.setattr(
        discovery_service.database,
        "download_recommendation_snapshot",
        lambda path: b'{"version":"new","dimensions":42,"items":[]}',
    )
    assert discovery_service.load_snapshot() == previous


def test_loads_compressed_snapshot(app_module, monkeypatch):
    from services import discovery_service

    snapshot = {"version": "new", "dimensions": 256, "items": []}
    monkeypatch.setattr(
        discovery_service,
        "_snapshot_cache",
        {
            "checked": 0,
            "path": None,
            "snapshot": None,
        },
    )
    monkeypatch.setattr(
        discovery_service.database,
        "get_recommendation_state",
        lambda: {
            "active_path": "new.json.gz",
        },
    )
    monkeypatch.setattr(
        discovery_service.database,
        "download_recommendation_snapshot",
        lambda path: gzip.compress(json.dumps(snapshot).encode()),
    )
    assert discovery_service.load_snapshot() == snapshot


def test_loads_local_snapshot_when_no_remote_snapshot_has_been_published(
    app_module, monkeypatch, tmp_path
):
    from services import discovery_service

    snapshot = {"version": "local", "dimensions": 256, "items": []}
    path = tmp_path / "recommendation_snapshot.json"
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setattr(discovery_service, "_local_snapshot", path)
    monkeypatch.setattr(
        discovery_service,
        "_snapshot_cache",
        {"checked": 0, "path": None, "snapshot": None},
    )
    monkeypatch.setattr(discovery_service.database, "get_recommendation_state", lambda: None)
    assert discovery_service.load_snapshot() == snapshot
