import numpy as np
from flask_login import login_user

from app import app
from database import get_taste_match
from services.taste_similarity import compute_taste_match


class MockUser:
    is_authenticated = True
    id = 1
    username = "gio"

    def is_active(self):
        return True

    def is_anonymous(self):
        return False

    def get_id(self):
        return "1"


def _make_unit(dim, hot_indices, values=None):
    v = np.zeros(dim, dtype=np.float32)
    vals = values or [1.0] * len(hot_indices)
    for idx, val in zip(hot_indices, vals):
        v[idx] = val
    n = np.linalg.norm(v)
    return (v / n).tolist() if n > 0 else v.tolist()


def test_get_taste_match_structure():
    match = get_taste_match(1, 16)
    assert isinstance(match, dict)
    for key in (
        "match_percent",
        "shared_count",
        "shared_movies",
        "mutual_favorites",
        "biggest_debates",
        "recommendations_for_you",
        "recommendations_for_friend",
        "genre_comparison",
        "shared_directors",
        "era_comparison",
        "library_overlap",
        "rating_similarity",
        "agreement_rate",
        "harsher_critic",
        "signals",
        "confidence_tier",
        "confidence_note",
    ):
        assert key in match


def test_get_taste_match_shared_pair(monkeypatch):
    movie = {
        "movie": "Arrival",
        "director": "Denis Villeneuve",
        "p_year": 2016,
        "genre": "Sci-Fi, Drama",
    }
    libraries = {1: [dict(movie, rating=5)], 2: [dict(movie, rating=4)]}
    monkeypatch.setattr("database.get_movies", libraries.__getitem__)

    match = get_taste_match(1, 2)
    assert match["shared_count"] == 1
    assert len(match["shared_movies"]) == 1
    assert 0 <= match["match_percent"] <= 100
    assert 0 <= match["agreement_rate"] <= 100
    assert match["library_overlap"] == 100


def test_harsh_vs_generous_critic_scores_high():
    """Two critics with identical relative taste but shifted rating baselines should align strongly."""
    titles = [
        ("Arrival", "Denis Villeneuve", 2016, "Sci-Fi, Drama", 5, 5),
        ("Blade Runner 2049", "Denis Villeneuve", 2017, "Sci-Fi, Drama", 4, 5),
        ("Ex Machina", "Alex Garland", 2014, "Sci-Fi, Thriller", 4, 5),
        ("Annihilation", "Alex Garland", 2018, "Sci-Fi, Horror", 3, 4),
        ("Tenet", "Christopher Nolan", 2020, "Sci-Fi, Action", 3, 4),
        ("Ad Astra", "James Gray", 2019, "Sci-Fi, Drama", 2, 3),
        ("Passengers", "Morten Tyldum", 2016, "Sci-Fi, Romance", 2, 3),
        ("Moonfall", "Roland Emmerich", 2022, "Sci-Fi, Action", 1, 2),
    ]
    user_lib = [
        {"movie": t, "director": d, "p_year": y, "genre": g, "rating": ur, "tv_show": 0}
        for t, d, y, g, ur, _ in titles
    ]
    friend_lib = [
        {"movie": t, "director": d, "p_year": y, "genre": g, "rating": fr, "tv_show": 0}
        for t, d, y, g, _, fr in titles
    ]

    match = compute_taste_match(user_lib, friend_lib, snapshot=None)
    assert match["shared_count"] == 8
    assert match["match_percent"] >= 80
    assert match["rating_similarity"] >= 82
    assert match["harsher_critic"] == "You"
    assert match["critic_delta"] > 0.7


def test_opposite_critics_score_low():
    """Users with inverted ratings on the same films should score low, not ~43%."""
    titles = [
        ("Film A", "Dir 1", 2018, "Drama", 5, 1),
        ("Film B", "Dir 2", 2019, "Drama", 5, 1),
        ("Film C", "Dir 3", 2020, "Sci-Fi", 4, 2),
        ("Film D", "Dir 4", 2021, "Sci-Fi", 4, 2),
        ("Film E", "Dir 5", 2022, "Thriller", 2, 4),
        ("Film F", "Dir 6", 2023, "Thriller", 2, 4),
        ("Film G", "Dir 7", 2017, "Comedy", 1, 5),
        ("Film H", "Dir 8", 2016, "Comedy", 1, 5),
    ]
    user_lib = [
        {"movie": t, "director": d, "p_year": y, "genre": g, "rating": ur}
        for t, d, y, g, ur, _ in titles
    ]
    friend_lib = [
        {"movie": t, "director": d, "p_year": y, "genre": g, "rating": fr}
        for t, d, y, g, _, fr in titles
    ]

    match = compute_taste_match(user_lib, friend_lib, snapshot=None)
    assert match["rating_similarity"] <= 15
    assert match["match_percent"] <= 28
    assert match["debate_count"] == 8


def test_zero_overlap_uses_embeddings_and_breaks_old_cap():
    """Users with 0 shared films but aligned 384-d embeddings exceed the old 50% cap."""
    dim = 16
    # Build a synthetic snapshot with 10 items so catalog centering activates (>= 8 items).
    # Two distinct aesthetic clusters: Cluster A (dims 0..3) and Cluster B (dims 4..7),
    # plus neutral background items (dims 8..15).
    snapshot_items = [
        {"tmdb_id": 101, "title": "Solaris", "year": 1972, "director": "Andrei Tarkovsky", "genres": "Sci-Fi, Drama", "embedding": _make_unit(dim, [0, 1])},
        {"tmdb_id": 102, "title": "Stalker", "year": 1979, "director": "Andrei Tarkovsky", "genres": "Sci-Fi, Drama", "embedding": _make_unit(dim, [0, 2])},
        {"tmdb_id": 103, "title": "Arrival", "year": 2016, "director": "Denis Villeneuve", "genres": "Sci-Fi, Drama", "embedding": _make_unit(dim, [0, 1, 2])},
        {"tmdb_id": 104, "title": "Ex Machina", "year": 2014, "director": "Alex Garland", "genres": "Sci-Fi, Thriller", "embedding": _make_unit(dim, [0, 1, 3])},
        {"tmdb_id": 105, "title": "Slasher One", "year": 2021, "director": "Dir X", "genres": "Horror, Slasher", "embedding": _make_unit(dim, [4, 5])},
        {"tmdb_id": 106, "title": "Slasher Two", "year": 2022, "director": "Dir Y", "genres": "Horror, Slasher", "embedding": _make_unit(dim, [4, 6])},
        {"tmdb_id": 107, "title": "Slasher Three", "year": 2023, "director": "Dir Z", "genres": "Horror, Slasher", "embedding": _make_unit(dim, [4, 5, 6])},
        {"tmdb_id": 108, "title": "Slasher Four", "year": 2024, "director": "Dir W", "genres": "Horror, Slasher", "embedding": _make_unit(dim, [4, 7])},
        {"tmdb_id": 109, "title": "RomCom A", "year": 2005, "director": "Dir R", "genres": "Romance, Comedy", "embedding": _make_unit(dim, [8, 9])},
        {"tmdb_id": 110, "title": "RomCom B", "year": 2008, "director": "Dir S", "genres": "Romance, Comedy", "embedding": _make_unit(dim, [10, 11])},
    ]
    snapshot = {"version": "test-v1", "dimensions": dim, "items": snapshot_items}

    # User A loves 101/102 (Cluster A) and dislikes 105/106 (Cluster B)
    user_a = [
        {"tmdb_id": 101, "movie": "Solaris", "p_year": 1972, "director": "Andrei Tarkovsky", "genre": "Sci-Fi, Drama", "rating": 5},
        {"tmdb_id": 102, "movie": "Stalker", "p_year": 1979, "director": "Andrei Tarkovsky", "genre": "Sci-Fi, Drama", "rating": 5},
        {"tmdb_id": 105, "movie": "Slasher One", "p_year": 2021, "director": "Dir X", "genre": "Horror", "rating": 1},
        {"tmdb_id": 106, "movie": "Slasher Two", "p_year": 2022, "director": "Dir Y", "genre": "Horror", "rating": 1},
        {"tmdb_id": 109, "movie": "RomCom A", "p_year": 2005, "director": "Dir R", "genre": "Romance", "rating": 3},
    ]
    # Friend B watched DIFFERENT films (0 shared!), loves 103/104 (Cluster A) and dislikes 107/108 (Cluster B)
    friend_aligned = [
        {"tmdb_id": 103, "movie": "Arrival", "p_year": 2016, "director": "Denis Villeneuve", "genre": "Sci-Fi, Drama", "rating": 5},
        {"tmdb_id": 104, "movie": "Ex Machina", "p_year": 2014, "director": "Alex Garland", "genre": "Sci-Fi, Thriller", "rating": 5},
        {"tmdb_id": 107, "movie": "Slasher Three", "p_year": 2023, "director": "Dir Z", "genre": "Horror", "rating": 1},
        {"tmdb_id": 108, "movie": "Slasher Four", "p_year": 2024, "director": "Dir W", "genre": "Horror", "rating": 1},
        {"tmdb_id": 110, "movie": "RomCom B", "p_year": 2008, "director": "Dir S", "genre": "Romance", "rating": 3},
    ]
    # Friend C watched the same non-overlapping films as Friend B, but LOVES Cluster B and DISLIKES Cluster A
    friend_opposite = [
        {"tmdb_id": 103, "movie": "Arrival", "p_year": 2016, "director": "Denis Villeneuve", "genre": "Sci-Fi, Drama", "rating": 1},
        {"tmdb_id": 104, "movie": "Ex Machina", "p_year": 2014, "director": "Alex Garland", "genre": "Sci-Fi, Thriller", "rating": 1},
        {"tmdb_id": 107, "movie": "Slasher Three", "p_year": 2023, "director": "Dir Z", "genre": "Horror", "rating": 5},
        {"tmdb_id": 108, "movie": "Slasher Four", "p_year": 2024, "director": "Dir W", "genre": "Horror", "rating": 5},
        {"tmdb_id": 110, "movie": "RomCom B", "p_year": 2008, "director": "Dir S", "genre": "Romance", "rating": 3},
    ]

    aligned = compute_taste_match(user_a, friend_aligned, snapshot=snapshot)
    opposite = compute_taste_match(user_a, friend_opposite, snapshot=snapshot)

    assert aligned["shared_count"] == 0
    assert aligned["latent_affinity"] is not None
    assert aligned["latent_affinity"] >= 75
    assert aligned["match_percent"] >= 68
    assert opposite["latent_affinity"] <= 25
    assert aligned["match_percent"] - opposite["match_percent"] >= 35

    # Blindspots for User A should recommend Friend B's Cluster A favorites with strong affinity
    rec_titles = [r["movie"] for r in aligned["recommendations_for_you"]]
    assert "Arrival" in rec_titles
    assert "Ex Machina" in rec_titles
    assert aligned["recommendations_for_you"][0]["affinity_score"] >= 70
    assert aligned["recommendations_for_you"][0]["match_reason"]


def test_unequal_library_overlap_is_fair():
    """Szymkiewicz-Simpson overlap does not punish large vs small library comparisons."""
    shared = [
        {"movie": f"Shared {i}", "director": f"Dir {i}", "p_year": 2010 + i, "genre": "Drama", "rating": 4}
        for i in range(8)
    ]
    big_user = shared + [
        {"movie": f"Extra {i}", "director": f"Other {i}", "p_year": 1990 + (i % 30), "genre": "Drama", "rating": 4}
        for i in range(52)
    ]
    small_friend = shared + [
        {"movie": "Friend Only 1", "director": "Dir F1", "p_year": 2022, "genre": "Drama", "rating": 5},
        {"movie": "Friend Only 2", "director": "Dir F2", "p_year": 2023, "genre": "Drama", "rating": 4},
    ]

    match = compute_taste_match(big_user, small_friend, snapshot=None)
    assert match["shared_count"] == 8
    assert match["overlap_min_total"] == 10
    assert match["library_overlap"] == 80
    assert match["jaccard_overlap"] < 20


def test_rewatch_uses_latest_date_and_tv_seasons_collapse():
    user_lib = [
        # Rewatched movie: older 5*, newer 3* -> should use 3*
        {"movie": "Inception", "director": "Christopher Nolan", "p_year": 2010, "genre": "Sci-Fi", "rating": 5, "v_date": "2020-01-01", "rewatch": 0, "tv_show": 0},
        {"movie": "Inception", "director": "Christopher Nolan", "p_year": 2010, "genre": "Sci-Fi", "rating": 3, "v_date": "2025-06-01", "rewatch": 1, "tv_show": 0},
        # Multi-season TV show: should collapse to 1 series entry
        {"movie": "Succession, Season 1", "director": "Jesse Armstrong", "p_year": 2018, "genre": "Drama", "rating": 5, "v_date": "2023-01-01", "tv_show": 1, "tmdb_id": 76331},
        {"movie": "Succession, Season 2", "director": "Jesse Armstrong", "p_year": 2019, "genre": "Drama", "rating": 5, "v_date": "2023-02-01", "tv_show": 1, "tmdb_id": 76331},
    ]
    friend_lib = [
        {"movie": "Inception", "director": "Christopher Nolan", "p_year": 2010, "genre": "Sci-Fi", "rating": 3, "v_date": "2024-03-01", "tv_show": 0},
        {"movie": "Succession, Season 1", "director": "Jesse Armstrong", "p_year": 2018, "genre": "Drama", "rating": 5, "v_date": "2024-04-01", "tv_show": 1, "tmdb_id": 76331},
    ]

    match = compute_taste_match(user_lib, friend_lib, snapshot=None)
    assert match["user_total"] == 2
    assert match["friend_total"] == 2
    assert match["shared_count"] == 2
    by_title = {m["movie"]: m for m in match["shared_movies"]}
    assert by_title["Inception"]["u_rating"] == 3
    assert by_title["Inception"]["diff"] == 0
    assert match["agreement_rate"] == 100


def test_compare_route_renders_editorial_three_tabs(monkeypatch):
    monkeypatch.setattr(
        "routes.social.get_user_name",
        lambda username: [{"id": 2, "username": username}],
    )
    user_movies = [
        {"movie": "Arrival", "director": "Denis Villeneuve", "p_year": 2016, "genre": "Sci-Fi, Drama", "rating": 5, "poster": "/static/icona1.png", "tv_show": 0},
        {"movie": "Dune", "director": "Denis Villeneuve", "p_year": 2021, "genre": "Sci-Fi", "rating": 5, "poster": "/static/icona1.png", "tv_show": 0},
    ]
    friend_movies = [
        {"movie": "Arrival", "director": "Denis Villeneuve", "p_year": 2016, "genre": "Sci-Fi, Drama", "rating": 4, "poster": "/static/icona1.png", "tv_show": 0},
        {"movie": "Past Lives", "director": "Celine Song", "p_year": 2023, "genre": "Drama, Romance", "rating": 5, "poster": "/static/icona1.png", "tv_show": 0},
    ]
    monkeypatch.setattr("database.get_movies", lambda uid: user_movies if uid == 1 else friend_movies)

    with app.test_request_context("/compare/film-fan"):
        login_user(MockUser())
        from routes.social import compare_taste

        html = compare_taste("film-fan")
        # Modern editorial styling & 3-tab structure
        assert "_compare.css" in html
        assert "compare.js" in html
        assert "Taste sync" in html
        assert "Shared titles" in html
        assert "Taste profile" in html
        assert "Blindspots" in html
        assert "Shared directors" in html
        assert "Release eras" in html
        assert "Shared watchlist" in html
        assert 'data-movie-drawer="true"' in html
        assert 'data-title="Arrival"' in html
        assert "Past Lives" in html
        # Legacy cyber-terminal chrome and removed spotlight are gone
        assert "TASTE_SYNC_PROTOCOL.db" not in html
        assert "CINEMATIC SOULMATES" not in html
        assert "Top mutual favorite" not in html


def test_watchlist_add_ajax_supports_shared_watchlist(monkeypatch):
    added = []
    monkeypatch.setattr("database.get_user_by_id", lambda uid: [{"id": uid, "username": "film-fan"}])
    monkeypatch.setattr("database.get_or_create_shared_watchlist", lambda u1, u2: {"id": 99})
    monkeypatch.setattr(
        "database.add_to_watchlist",
        lambda wl_id, added_by, title, director, year, poster: added.append((wl_id, added_by, title, director, year, poster)),
    )

    with app.test_request_context(
        "/api/watchlist/add_ajax",
        method="POST",
        json={
            "title": "Past Lives",
            "director": "Celine Song",
            "year": 2023,
            "media_type": "movie",
            "poster": "/static/icona1.png",
            "friend_id": 2,
        },
    ):
        login_user(MockUser())
        from routes.social import watchlist_add_ajax

        resp = watchlist_add_ajax()
        data = resp.get_json()
        assert data["success"] is True
        assert data["shared"] is True
        assert added == [(99, 1, "Past Lives", "Celine Song", 2023, "/static/icona1.png")]


def test_self_match_reaches_100_and_correlation_distinguishes_high_raters():
    """Identical libraries score 100%, and correlated high-raters outscore uncorrelated ones."""
    base_films = [
        ("Film 1", "Dir A", 2015, "Sci-Fi, Drama"),
        ("Film 2", "Dir B", 2016, "Sci-Fi, Drama"),
        ("Film 3", "Dir C", 2017, "Thriller, Crime"),
        ("Film 4", "Dir D", 2018, "Thriller, Crime"),
        ("Film 5", "Dir E", 2019, "Comedy, Romance"),
        ("Film 6", "Dir F", 2020, "Comedy, Romance"),
        ("Film 7", "Dir G", 2021, "Drama"),
        ("Film 8", "Dir H", 2022, "Action"),
    ]
    user_ratings = [5, 5, 5, 4, 4, 4, 3, 3]
    corr_ratings = [5, 5, 4, 4, 4, 4, 3, 3]
    uncorr_ratings = [3, 4, 4, 5, 5, 4, 5, 4]

    def _build(ratings):
        return [
            {"movie": t, "director": d, "p_year": y, "genre": g, "rating": r}
            for (t, d, y, g), r in zip(base_films, ratings)
        ]

    u_lib = _build(user_ratings)
    self_match = compute_taste_match(u_lib, u_lib, snapshot=None)
    assert self_match["match_percent"] == 100

    corr = compute_taste_match(u_lib, _build(corr_ratings), snapshot=None)
    uncorr = compute_taste_match(u_lib, _build(uncorr_ratings), snapshot=None)
    assert corr["rating_similarity"] - uncorr["rating_similarity"] >= 20
    assert corr["match_percent"] > uncorr["match_percent"]


def test_format_display_title():
    from utils import clean_and_format, format_display_title

    assert format_display_title("superstore, Season 4") == "Superstore, Season 4"
    assert format_display_title("superstore, Season 2") == "Superstore, Season 2"
    assert format_display_title("superstore") == "Superstore"
    assert format_display_title("marty supreme") == "Marty Supreme"
    assert format_display_title("Superstore, Season 4") == "Superstore, Season 4"
    assert clean_and_format("superstore") == "Superstore"
    assert clean_and_format("marty supreme") == "Marty Supreme"
