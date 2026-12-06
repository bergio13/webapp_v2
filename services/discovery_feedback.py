"""Local-only blinded preview and feedback storage."""

import hashlib
import json
import os
import random
import sqlite3
from pathlib import Path

from services.discovery_service import identity

ROOT = Path(__file__).resolve().parents[1]
LISTS = ROOT / "instance/recommendation_preview_lists.json"
DB = ROOT / "instance/discovery_feedback.db"


def enabled():
    return os.environ.get("DISCOVERY_LOCAL_PREVIEW", "0") == "1" and not (
        os.environ.get("RENDER") or os.environ.get("RENDER_EXTERNAL_URL")
    )


def assignments(user_id):
    if not enabled() or not LISTS.exists():
        return []
    lists = json.loads(LISTS.read_text(encoding="utf-8")).get(str(user_id), {})
    names = sorted(lists)
    random.Random(int(hashlib.sha256(str(user_id).encode()).hexdigest(), 16)).shuffle(names)
    result, seen = [], set()
    for index in range(max((len(v) for v in lists.values()), default=0)):
        for name in names:
            if index < len(lists[name]):
                key = lists[name][index]
                if key not in seen:
                    result.append((key, name))
                    seen.add(key)
    return result


def connection():
    conn = sqlite3.connect(DB)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS feedback (user_id TEXT, item_key TEXT, approach TEXT, "
        "answer TEXT, PRIMARY KEY(user_id, item_key))"
    )
    return conn


def answers(user_id):
    if not enabled():
        return {}
    with connection() as conn:
        return dict(
            conn.execute("SELECT item_key, answer FROM feedback WHERE user_id = ?", (str(user_id),))
        )


def save(user_id, key, answer):
    if not enabled():
        return False
    choices = dict(assignments(user_id))
    if key not in choices or answer not in ("interested", "not_interested"):
        return False
    with connection() as conn:
        conn.execute(
            "INSERT INTO feedback VALUES (?, ?, ?, ?) ON CONFLICT(user_id, item_key) "
            "DO UPDATE SET answer=excluded.answer",
            (str(user_id), key, choices[key], answer),
        )
    return True


def preview(user_id, items, show_disliked=False):
    by_id = {identity(item): item for item in items}
    votes = answers(user_id)
    return [
        dict(by_id[key], feedback=votes.get(key), feedback_key=key)
        for key, _ in assignments(user_id)
        if key in by_id and (show_disliked or votes.get(key) != "not_interested")
    ]


def summary():
    if not enabled():
        return []
    with connection() as conn:
        return list(
            conn.execute(
                "SELECT approach, answer, COUNT(*) FROM feedback "
                "GROUP BY approach, answer ORDER BY approach, answer"
            )
        )
