"""Build a validated 384-D recommendation snapshot using TMDB metadata + Gemini embeddings.

Writes atomically to ``instance/recommendation_snapshot.json`` (auto-loaded on localhost
by ``services.discovery_service.load_snapshot()``), and optionally publishes a gzipped
copy to Supabase Storage (``--publish``).

Usage:
    python scripts/build_recommendation_snapshot.py
    python scripts/build_recommendation_snapshot.py --target 1200 --publish
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

from dotenv import load_dotenv
import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/w500"
TMDB_IMG_EMBED = "https://image.tmdb.org/t/p/w185"
GEMINI_EMBED_MODEL = "gemini-embedding-2"
EMBED_DIM = 384
OUT_PATH = ROOT / "instance" / "recommendation_snapshot.json"

_TLS = threading.local()


def _session():
    sess = getattr(_TLS, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=16)
        sess.mount("https://", adapter)
        _TLS.session = sess
    return sess


def _tmdb_get(path, api_key, params=None, retries=3):
    q = dict(params or {})
    q["api_key"] = api_key
    q.setdefault("language", "en-US")
    url = f"{TMDB_BASE}{path}"
    for attempt in range(retries):
        try:
            resp = _session().get(url, params=q, timeout=15)
            if resp.status_code == 429:
                wait = float(resp.headers.get("Retry-After") or (1.0 + attempt))
                time.sleep(min(wait, 5.0))
                continue
            if resp.status_code >= 500:
                time.sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code == 200:
                return resp.json()
            return None
        except requests.RequestException:
            time.sleep(0.5 * (attempt + 1))
    return None


def _clean_search_title(title):
    cleaned = re.sub(r"[,\s-]+(?:season|stagione)\s*\d+.*$", "", str(title or ""), flags=re.I)
    return cleaned.strip()


def _resolve_tmdb_id(title, year, is_tv, api_key):
    """Resolve a (title, year, is_tv) tuple to a TMDB ID."""
    clean = _clean_search_title(title)
    if not clean:
        return None
    endpoint = "/search/tv" if is_tv else "/search/movie"
    params = {"query": clean, "include_adult": "false"}
    year_int = None
    try:
        if year not in (None, ""):
            year_int = int(str(year).strip()[:4])
            params["first_air_date_year" if is_tv else "primary_release_year"] = year_int
    except ValueError:
        year_int = None

    data = _tmdb_get(endpoint, api_key, params)
    results = (data or {}).get("results") or []
    if not results and year_int is not None:
        params.pop("first_air_date_year", None)
        params.pop("primary_release_year", None)
        data = _tmdb_get(endpoint, api_key, params)
        results = (data or {}).get("results") or []
    if not results:
        return None

    # Prefer exact year match when available, otherwise highest popularity
    date_field = "first_air_date" if is_tv else "release_date"
    if year_int is not None:
        for r in results[:5]:
            ry = str(r.get(date_field) or "")[:4]
            if ry.isdigit() and abs(int(ry) - year_int) <= 1:
                return int(r["id"])
    return int(results[0]["id"])


def _fetch_detail(tmdb_id, is_tv, api_key, extra_tags=""):
    """Fetch full TMDB details + credits + keywords in a single HTTP request."""
    kind = "tv" if is_tv else "movie"
    append = "aggregate_credits,keywords" if is_tv else "credits,keywords"
    data = _tmdb_get(f"/{kind}/{tmdb_id}", api_key, {"append_to_response": append})
    if not data:
        return None

    poster_path = str(data.get("poster_path") or "").strip()
    if not poster_path.startswith("/"):
        return None  # Require real posters for Discover Observatory & Recommendations

    title = (data.get("name") if is_tv else data.get("title")) or ""
    if not title.strip():
        return None

    raw_date = (data.get("first_air_date") if is_tv else data.get("release_date")) or ""
    year = int(raw_date[:4]) if len(raw_date) >= 4 and raw_date[:4].isdigit() else None

    genres = ", ".join(g.get("name", "") for g in (data.get("genres") or []) if g.get("name"))

    # Credits extraction
    credits = data.get("aggregate_credits") if is_tv else data.get("credits")
    credits = credits or {}
    cast_raw = credits.get("cast") or []
    crew_raw = credits.get("crew") or []

    lead_actors = ", ".join(c.get("name", "") for c in cast_raw[:5] if c.get("name"))

    directors, dps, composers, writers = [], [], [], []
    if is_tv:
        for creator in data.get("created_by") or []:
            if creator.get("name"):
                directors.append(creator["name"])
    for member in crew_raw:
        name = member.get("name")
        if not name:
            continue
        if is_tv:
            jobs = [j.get("job", "") for j in (member.get("jobs") or [])]
        else:
            jobs = [member.get("job", "")]
        for job in jobs:
            if job == "Director" and name not in directors:
                directors.append(name)
            elif job in ("Director of Photography", "Cinematography") and name not in dps:
                dps.append(name)
            elif job in ("Original Music Composer", "Music", "Composer") and name not in composers:
                composers.append(name)
            elif job in ("Screenplay", "Writer", "Story") and name not in writers:
                writers.append(name)

    studios = ", ".join(
        c.get("name", "")
        for c in (data.get("networks") if is_tv else data.get("production_companies")) or []
        if c.get("name")
    )[:120]

    kw_obj = data.get("keywords") or {}
    kw_list = kw_obj.get("results") if is_tv else kw_obj.get("keywords")
    kw_names = [k.get("name", "").strip() for k in (kw_list or [])[:12] if k.get("name")]
    if extra_tags:
        for tag in str(extra_tags).split(","):
            t = tag.strip()
            if t and t not in kw_names:
                kw_names.append(t)

    overview = str(data.get("overview") or "").strip()
    tagline = str(data.get("tagline") or "").strip()
    orig_lang = str(data.get("original_language") or "").strip()

    item = {
        "tmdb_id": int(tmdb_id),
        "title": title.strip(),
        "year": year or "",
        "is_tv": bool(is_tv),
        "director": ", ".join(directors[:2]) or "Unknown",
        "genres": genres,
        "poster": f"{TMDB_IMG}{poster_path}",
        "_poster_embed_url": f"{TMDB_IMG_EMBED}{poster_path}",
        "vote_average": round(float(data.get("vote_average") or 0.0), 2),
        "vote_count": int(data.get("vote_count") or 0),
        "keywords": ", ".join(kw_names[:16]),
        "lead_actors": lead_actors,
        "cinematographer": ", ".join(dps[:2]),
        "composer": ", ".join(composers[:2]),
        "screenwriter": ", ".join(writers[:2]),
        "studios": studios,
        "_embed_text": (
            f"{title.strip()} ({year or 'N/A'}) — {'TV Series' if is_tv else 'Feature Film'}.\n"
            f"Directed/Created by: {', '.join(directors[:2]) or 'Unknown'}. "
            f"Genres: {genres or 'Unspecified'}. Language: {orig_lang or 'en'}.\n"
            f"Themes & Keywords: {', '.join(kw_names[:16]) or 'None'}.\n"
            f"Creative team: Screenplay {', '.join(writers[:2]) or 'N/A'}; "
            f"Cinematography {', '.join(dps[:2]) or 'N/A'}; "
            f"Score {', '.join(composers[:2]) or 'N/A'}; Cast: {lead_actors or 'N/A'}.\n"
            f"{(tagline + ' ') if tagline else ''}{overview[:650]}"
        ),
    }
    return item


def _collect_supabase_library_seeds():
    """Fetch distinct watched & watchlisted titles from Supabase so user libraries are covered."""
    seeds = []
    try:
        import database

        offset = 0
        while offset < 4000:
            rows = (
                database.client.table("lista")
                .select("movie,p_year,tv_show")
                .range(offset, offset + 499)
                .execute()
            ).data or []
            for r in rows:
                t = str(r.get("movie") or "").strip()
                if t:
                    seeds.append((t, r.get("p_year"), str(r.get("tv_show") or "0") in ("1", "true", "True"), ""))
            if len(rows) < 500:
                break
            offset += len(rows)

        wl_rows = (
            database.client.table("watchlist_items")
            .select("title,p_year")
            .limit(500)
            .execute()
        ).data or []
        for r in wl_rows:
            t = str(r.get("title") or "").strip()
            if t:
                seeds.append((t, r.get("p_year"), False, ""))
    except Exception as exc:
        print(f"Note: could not read Supabase library seeds ({exc}); continuing with TMDB + canon.")
    # Deduplicate by normalized (title, year, is_tv)
    dedup = {}
    for title, year, is_tv, tags in seeds:
        key = (_clean_search_title(title).casefold(), str(year or "")[:4], bool(is_tv))
        if key not in dedup:
            dedup[key] = (title, year, bool(is_tv), tags)
    return list(dedup.values())


def _discover_tmdb_ids(api_key, target_count):
    """Collect diverse, high-quality movie and TV TMDB IDs across eras and world cinema."""
    discovered = []
    seen = set()

    def add(tmdb_id, is_tv):
        key = (bool(is_tv), int(tmdb_id))
        if key not in seen:
            seen.add(key)
            discovered.append(key)

    queries = [
        # Top rated & acclaimed films
        ("/movie/top_rated", {}, False, 18),
        ("/discover/movie", {"sort_by": "popularity.desc", "vote_count.gte": 400, "vote_average.gte": 6.7}, False, 12),
        # Classic cinema (1950-1999)
        ("/discover/movie", {"sort_by": "vote_average.desc", "vote_count.gte": 350, "primary_release_date.lte": "1999-12-31"}, False, 8),
        # Contemporary festival / acclaimed (2015-2026)
        ("/discover/movie", {"sort_by": "vote_average.desc", "vote_count.gte": 250, "primary_release_date.gte": "2015-01-01"}, False, 8),
        # International cinema (KR, JP, FR, IT, ES, DE, IR, SE)
        ("/discover/movie", {"sort_by": "vote_count.desc", "with_original_language": "ko|ja|fr|it|es|de|fa|sv", "vote_average.gte": 7.0, "vote_count.gte": 200}, False, 8),
        # Acclaimed & popular TV series
        ("/tv/top_rated", {}, True, 8),
        ("/discover/tv", {"sort_by": "popularity.desc", "vote_count.gte": 300, "vote_average.gte": 7.2}, True, 6),
    ]

    for endpoint, base_params, is_tv, max_pages in queries:
        for page in range(1, max_pages + 1):
            params = dict(base_params, page=page)
            data = _tmdb_get(endpoint, api_key, params)
            results = (data or {}).get("results") or []
            if not results:
                break
            for r in results:
                if r.get("id") and r.get("poster_path"):
                    add(r["id"], is_tv)
            if len(discovered) >= target_count + 300:
                return discovered
    return discovered


def _fetch_poster_b64(url):
    """Download compact w185 poster JPEG and return (mime_type, base64_str) or None."""
    if not url:
        return None
    for attempt in range(2):
        try:
            resp = _session().get(url, timeout=10)
            if resp.status_code == 200 and resp.content and len(resp.content) < 512_000:
                ctype = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
                if ctype not in ("image/jpeg", "image/png", "image/webp"):
                    ctype = "image/jpeg"
                return ctype, base64.b64encode(resp.content).decode("ascii")
        except requests.RequestException:
            if attempt == 0:
                time.sleep(0.3)
    return None


def _compact_embed_text(item):
    """Build a concise, high-signal cinematic text (~75 tokens) to pair with the poster."""
    overview = str(item.get("_overview") or "").strip()
    tagline = str(item.get("_tagline") or "").strip()
    orig_lang = str(item.get("_orig_lang") or "en").strip()
    kind = "TV Series" if item.get("is_tv") else "Film"
    parts = [
        f"{item.get('title', '')} ({item.get('year') or 'N/A'}) — {kind}.",
        f"Director: {item.get('director') or 'Unknown'}. Genres: {item.get('genres') or 'Unspecified'}. Lang: {orig_lang}.",
    ]
    if item.get("keywords"):
        parts.append(f"Themes: {', '.join(item['keywords'].split(', ')[:10])}.")
    crew_bits = []
    if item.get("screenwriter"):
        crew_bits.append(f"Writer: {item['screenwriter']}")
    if item.get("cinematographer"):
        crew_bits.append(f"DP: {item['cinematographer']}")
    if item.get("composer"):
        crew_bits.append(f"Score: {item['composer']}")
    if item.get("lead_actors"):
        crew_bits.append(f"Cast: {', '.join(item['lead_actors'].split(', ')[:3])}")
    if crew_bits:
        parts.append("; ".join(crew_bits) + ".")
    blurb = f"{tagline} {overview}".strip()
    if blurb:
        parts.append(blurb[:280])
    return " ".join(parts)


def _embed_batch(entries, api_key, model=GEMINI_EMBED_MODEL, dim=EMBED_DIM):
    """Embed multimodal (text + optional poster) entries via Gemini batchEmbedContents."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents?key={api_key}"
    requests_list = []
    for text, img_pair in entries:
        parts = [{"text": text}]
        if img_pair is not None:
            mime_type, b64_data = img_pair
            parts.append({"inlineData": {"mimeType": mime_type, "data": b64_data}})
        requests_list.append(
            {
                "model": f"models/{model}",
                "content": {"parts": parts},
                "taskType": "SEMANTIC_SIMILARITY",
                "outputDimensionality": dim,
            }
        )
    payload = {"requests": requests_list}
    for attempt in range(8):
        try:
            resp = requests.post(url, json=payload, timeout=60)
            if resp.status_code == 200:
                embs = resp.json().get("embeddings") or []
                if len(embs) != len(entries):
                    raise RuntimeError(f"Expected {len(entries)} embeddings, got {len(embs)}")
                out = []
                for entry in embs:
                    vec = np.asarray(entry["values"], dtype=np.float32)
                    norm = float(np.linalg.norm(vec))
                    if norm > 1e-8:
                        vec = vec / norm
                    out.append([round(float(x), 5) for x in vec])
                return out
            if resp.status_code in (429, 500, 502, 503, 504):
                if resp.status_code == 429 and "per day" in resp.text.lower():
                    raise RuntimeError(f"Daily Gemini embedding quota reached: {resp.text[:260]}")
                retry_match = re.search(r"retry in (\d+(?:\.\d+)?)s", resp.text, flags=re.I)
                if retry_match:
                    wait = min(65.0, float(retry_match.group(1)) + 2.0)
                else:
                    wait = min(45.0, 5.0 * (2 ** min(attempt, 3)))
                print(f"  Gemini embed status {resp.status_code}, waiting {wait:.1f}s...", flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError(f"Gemini embed failed ({resp.status_code}): {resp.text[:300]}")
        except requests.RequestException as exc:
            wait = min(20.0, 3.0 * (attempt + 1))
            print(f"  Gemini embed network error ({exc}), retrying in {wait:.1f}s...", flush=True)
            time.sleep(wait)
    raise RuntimeError("Gemini embed exhausted retries")


def _publish_snapshot(version, raw_json):
    import database

    if not (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASEKEY")):
        raise SystemExit(
            "Missing SUPABASE_SERVICE_ROLE_KEY or SUPABASEKEY in .env."
        )
    gz_bytes = gzip.compress(raw_json.encode("utf-8"))
    remote_path = f"snapshots/{version}.json.gz"
    client = database._recommendation_client()
    client.storage.from_("recommendation-snapshots").upload(
        remote_path, gz_bytes, {"content-type": "application/gzip"}
    )
    client.table("recommendation_state").upsert(
        {"id": 1, "active_path": remote_path}
    ).execute()
    print(f"Published to Supabase Storage: {remote_path} ({len(gz_bytes) / (1024 * 1024):.2f} MB gzipped)", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Build Kineto 384-D recommendation snapshot")
    parser.add_argument("--target", type=int, default=1000, help="Target catalog size (max 2800)")
    parser.add_argument("--model", default=GEMINI_EMBED_MODEL, help="Gemini embedding model ID")
    parser.add_argument("--text-only", action="store_true", help="Skip poster images (text-only embeddings)")
    parser.add_argument("--finalize-cached", action="store_true", help="Build snapshot immediately from already-cached TMDB & embedding files without making API calls")
    parser.add_argument("--publish", action="store_true", help="Also upload gzipped snapshot to Supabase Storage")
    args = parser.parse_args()

    tmdb_key = os.environ.get("TMDB_API_KEY")
    gemini_key = os.environ.get("GEMINI_API_KEY")
    if not tmdb_key:
        raise SystemExit("Missing TMDB_API_KEY in .env")
    if not gemini_key:
        raise SystemExit("Missing GEMINI_API_KEY in .env")

    target = max(100, min(2800, int(args.target)))
    t0 = time.perf_counter()

    multimodal = not args.text_only
    mode_tag = "mm" if multimodal else "txt"
    detail_cache_path = OUT_PATH.parent / ".tmdb_details_cache.json"
    embed_cache_path = OUT_PATH.parent / f".embed_cache_{args.model}_{mode_tag}{EMBED_DIM}.json"

    if args.finalize_cached:
        if not detail_cache_path.exists() or not embed_cache_path.exists():
            raise SystemExit("Cached TMDB details and embeddings are required for --finalize-cached")
        detail_cache = json.loads(detail_cache_path.read_text(encoding="utf-8"))
        embed_cache = json.loads(embed_cache_path.read_text(encoding="utf-8"))
        items = []
        for ckey, vec in embed_cache.items():
            if ckey in detail_cache and isinstance(vec, list) and len(vec) == EMBED_DIM:
                it = dict(detail_cache[ckey])
                it.pop("_embed_text", None)
                it.pop("_poster_embed_url", None)
                it["embedding"] = vec
                items.append(it)
        items.sort(key=lambda it: (-int(it.get("vote_count") or 0), it["title"]))
        items = items[:target]
        print(f"Finalizing {len(items)} cached multimodal items ({sum(1 for i in items if not i['is_tv'])} films, {sum(1 for i in items if i['is_tv'])} series)...", flush=True)
        from services.discovery_service import _validate_snapshot
        from services.recommendation_graph import build_movie_graph

        graph = build_movie_graph(items, EMBED_DIM, neighbors=16)
        version = f"{args.model}-{mode_tag}{EMBED_DIM}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
        snapshot = {
            "version": version,
            "dimensions": EMBED_DIM,
            "embedding_model": args.model,
            "multimodal": multimodal,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "items": items,
            "graph": graph,
        }
        _validate_snapshot(snapshot)
        tmp_path = OUT_PATH.with_suffix(".json.tmp")
        raw_json = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False)
        tmp_path.write_text(raw_json, encoding="utf-8")
        tmp_path.replace(OUT_PATH)
        size_mb = OUT_PATH.stat().st_size / (1024 * 1024)
        print(f"Saved {OUT_PATH} ({size_mb:.2f} MB, {len(items)} items, {EMBED_DIM}-D) in {time.perf_counter() - t0:.1f}s", flush=True)
        if args.publish:
            _publish_snapshot(version, raw_json)
        return

    # 1. Gather priority seed titles (user libraries + curated canon)
    from services.corpus_service import CORE_CINEPHILE_MASTERWORKS

    print("[1/5] Collecting seed titles (user libraries + curated masterworks)...", flush=True)
    lib_seeds = _collect_supabase_library_seeds()
    canon_seeds = [
        (
            m.get("title"),
            m.get("year"),
            bool(m.get("is_tv") or m.get("tv_show")),
            m.get("movement_tags") or "",
        )
        for m in CORE_CINEPHILE_MASTERWORKS
        if m.get("title")
    ]
    all_named_seeds = lib_seeds + canon_seeds
    print(f"  Library seeds: {len(lib_seeds)}, Canon seeds: {len(canon_seeds)}", flush=True)

    # Resolve named seeds to TMDB IDs in parallel
    priority_ids = []  # list of (is_tv, tmdb_id, extra_tags)
    seen_pairs = set()

    def _resolve_worker(seed):
        title, year, is_tv, tags = seed
        tid = _resolve_tmdb_id(title, year, is_tv, tmdb_key)
        if tid is None and is_tv:
            tid = _resolve_tmdb_id(title, year, False, tmdb_key)
            if tid is not None:
                is_tv = False
        return (is_tv, tid, tags)

    with ThreadPoolExecutor(max_workers=12) as pool:
        for done_i, (is_tv, tid, tags) in enumerate(pool.map(_resolve_worker, all_named_seeds), 1):
            if tid is not None and (is_tv, tid) not in seen_pairs:
                seen_pairs.add((is_tv, tid))
                priority_ids.append((is_tv, tid, tags))
            if done_i % 250 == 0 or done_i == len(all_named_seeds):
                print(f"  Resolved {done_i}/{len(all_named_seeds)} seeds ({len(priority_ids)} matched)", flush=True)

    # 2. Discover broad TMDB catalog to reach target
    print(f"[2/5] Discovering TMDB catalog toward target={target}...", flush=True)
    discovered = _discover_tmdb_ids(tmdb_key, target)
    combined_targets = list(priority_ids)
    for is_tv, tid in discovered:
        if len(combined_targets) >= target + 120:
            break
        if (is_tv, tid) not in seen_pairs:
            seen_pairs.add((is_tv, tid))
            combined_targets.append((is_tv, tid, ""))

    # 3. Fetch full TMDB details + posters + credits + keywords in parallel (with local cache)
    cache_path = OUT_PATH.parent / ".tmdb_details_cache.json"
    detail_cache = {}
    if cache_path.exists():
        try:
            detail_cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            detail_cache = {}

    to_fetch = []
    items = []
    for is_tv, tid, tags in combined_targets:
        ckey = f"{'tv' if is_tv else 'movie'}:{tid}"
        if ckey in detail_cache:
            cached_item = dict(detail_cache[ckey])
            if tags and tags not in cached_item.get("keywords", ""):
                cached_item["keywords"] = (cached_item.get("keywords", "") + ", " + tags).strip(", ")
            items.append(cached_item)
        else:
            to_fetch.append((is_tv, tid, tags, ckey))

    print(f"[3/5] Fetching TMDB details ({len(items)} cached, {len(to_fetch)} to fetch)...", flush=True)
    if to_fetch:
        with ThreadPoolExecutor(max_workers=12) as pool:
            fmap = {
                pool.submit(_fetch_detail, tid, is_tv, tmdb_key, tags): ckey
                for is_tv, tid, tags, ckey in to_fetch
            }
            for done_count, fut in enumerate(as_completed(fmap), 1):
                item = fut.result()
                if item is not None:
                    items.append(item)
                    detail_cache[fmap[fut]] = item
                if done_count % 200 == 0 or done_count == len(fmap):
                    print(f"  Fetched {done_count}/{len(fmap)} (total {len(items)} with posters)", flush=True)
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(detail_cache, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")

    # Keep priority items first, then highest vote_count, capped at target
    priority_set = {(is_tv, tid) for is_tv, tid, _ in priority_ids}
    items.sort(
        key=lambda it: (
            0 if (it["is_tv"], it["tmdb_id"]) in priority_set else 1,
            -int(it.get("vote_count") or 0),
            it["title"],
        )
    )
    items = items[:target]
    print(f"  Final catalog size: {len(items)} ({sum(1 for i in items if not i['is_tv'])} films, {sum(1 for i in items if i['is_tv'])} series)", flush=True)

    # 4. Embed with Gemini multimodal (text + poster) or text-only, with disk checkpointing
    multimodal = not args.text_only
    mode_tag = "mm" if multimodal else "txt"
    embed_cache_path = OUT_PATH.parent / f".embed_cache_{args.model}_{mode_tag}{EMBED_DIM}.json"
    embed_cache = {}
    if embed_cache_path.exists():
        try:
            embed_cache = json.loads(embed_cache_path.read_text(encoding="utf-8"))
        except Exception:
            embed_cache = {}

    missing_indices = []
    for i, it in enumerate(items):
        ckey = f"{'tv' if it['is_tv'] else 'movie'}:{it['tmdb_id']}"
        cached_vec = embed_cache.get(ckey)
        if isinstance(cached_vec, list) and len(cached_vec) == EMBED_DIM:
            it["embedding"] = cached_vec
            it.pop("_embed_text", None)
            it.pop("_poster_embed_url", None)
        else:
            missing_indices.append(i)

    print(
        f"[4/5] Generating {EMBED_DIM}-D {'multimodal (text+poster)' if multimodal else 'text-only'} "
        f"embeddings via {args.model} ({len(items) - len(missing_indices)} cached, {len(missing_indices)} to embed)...",
        flush=True,
    )

    if missing_indices:
        poster_payloads = {}
        if multimodal:
            urls = [(i, items[i].pop("_poster_embed_url", "")) for i in missing_indices]
            with ThreadPoolExecutor(max_workers=16) as pool:
                fmap = {pool.submit(_fetch_poster_b64, url): idx for idx, url in urls}
                for fut in as_completed(fmap):
                    poster_payloads[fmap[fut]] = fut.result()
            ok_imgs = sum(1 for v in poster_payloads.values() if v is not None)
            print(f"  Downloaded {ok_imgs}/{len(missing_indices)} poster thumbnails for multimodal fusion", flush=True)
        else:
            for i in missing_indices:
                items[i].pop("_poster_embed_url", None)

        # Sequential token-paced batches to stay cleanly under Gemini Free Tier 30,000 TPM
        # (~340 tokens/item multimodal => 20 items ≈ 6,800 tokens => ~14.5s pace = ~82 items/min)
        batch_size = 20 if multimodal else 60
        min_batch_interval = 14.5 if multimodal else 8.0
        embedded_so_far = len(items) - len(missing_indices)
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

        for b_start in range(0, len(missing_indices), batch_size):
            batch_t0 = time.monotonic()
            idxs = missing_indices[b_start : b_start + batch_size]
            entries = []
            for idx in idxs:
                it = items[idx]
                raw_txt = it.pop("_embed_text", "")
                # Trim long overviews so each multimodal item stays concise (~340 tokens incl. image)
                text = raw_txt[:480] if raw_txt else _compact_embed_text(it)
                entries.append((text, poster_payloads.get(idx)))

            vecs = _embed_batch(entries, gemini_key, model=args.model, dim=EMBED_DIM)
            for idx, vec in zip(idxs, vecs):
                it = items[idx]
                it["embedding"] = vec
                ckey = f"{'tv' if it['is_tv'] else 'movie'}:{it['tmdb_id']}"
                embed_cache[ckey] = vec

            embed_cache_path.write_text(
                json.dumps(embed_cache, separators=(",", ":")), encoding="utf-8"
            )
            embedded_so_far += len(idxs)
            print(f"  Embedded {embedded_so_far}/{len(items)}", flush=True)

            if b_start + batch_size < len(missing_indices):
                elapsed = time.monotonic() - batch_t0
                if elapsed < min_batch_interval:
                    time.sleep(min_batch_interval - elapsed)

    # Clean up any leftover helper fields
    for it in items:
        it.pop("_embed_text", None)
        it.pop("_poster_embed_url", None)

    # 5. Precompute offline movie graph, validate, and write atomically
    print("[5/5] Building 16-neighbor movie graph and validating snapshot...", flush=True)
    from services.discovery_service import _validate_snapshot
    from services.recommendation_graph import build_movie_graph

    graph = build_movie_graph(items, EMBED_DIM, neighbors=16)
    version = f"{args.model}-{mode_tag}{EMBED_DIM}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    snapshot = {
        "version": version,
        "dimensions": EMBED_DIM,
        "embedding_model": args.model,
        "multimodal": multimodal,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "items": items,
        "graph": graph,
    }
    _validate_snapshot(snapshot)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = OUT_PATH.with_suffix(".json.tmp")
    raw_json = json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False)
    tmp_path.write_text(raw_json, encoding="utf-8")
    tmp_path.replace(OUT_PATH)

    size_mb = OUT_PATH.stat().st_size / (1024 * 1024)
    print(f"Saved {OUT_PATH} ({size_mb:.2f} MB, {len(items)} items, {EMBED_DIM}-D) in {time.perf_counter() - t0:.1f}s")

    if args.publish:
        _publish_snapshot(version, raw_json)


if __name__ == "__main__":
    main()
