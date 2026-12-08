import pytest


@pytest.fixture(params=("semantic", "weight_space"))
def ranker(app_module, request):
    from functools import partial

    from services.discovery_service import rank_items

    return partial(rank_items, strategy=request.param)


def test_ranker_excludes_watched_and_preserves_fractional_ratings(ranker):
    snapshot = {
        "version": "test",
        "dimensions": 2,
        "items": [
            {"title": "Favorite", "year": 2000, "tmdb_id": 1, "embedding": [1, 0]},
            {"title": "Related", "year": 2001, "tmdb_id": 2, "embedding": [0.9, 0.1]},
            {"title": "Unrelated", "year": 2002, "tmdb_id": 3, "embedding": [0, 1]},
        ],
    }
    history = [{"movie": "Favorite", "p_year": 2000, "tmdb_id": 1, "rating": 4.5}]
    results = ranker(snapshot, history)
    assert [item["title"] for item in results] == ["Related", "Unrelated"]
    assert "Favorite" in results[0]["reason"]


def test_ranker_filters_media_and_tolerates_missing_vectors(ranker):
    snapshot = {
        "version": "test",
        "dimensions": 2,
        "items": [
            {"title": "Film", "year": 2001, "embedding": [1, 0], "genres": "Drama"},
            {"title": "Series", "year": 2002, "tv_show": 1, "genres": "Drama"},
        ],
    }
    results = ranker(snapshot, [], media_type="tv", genre="Drama")
    assert [item["title"] for item in results] == ["Series"]


def test_hybrid_uses_genre_and_director_alongside_similarity(ranker):
    snapshot = {
        "dimensions": 2,
        "items": [
            {
                "title": "Favorite",
                "tmdb_id": 1,
                "genres": "Drama",
                "director": "Lee",
                "embedding": [1, 0],
            },
            {"title": "Other", "tmdb_id": 2, "genres": "Horror", "embedding": [1, 0]},
            {
                "title": "Match",
                "tmdb_id": 3,
                "genres": "Drama",
                "director": "Lee",
                "embedding": [1, 0],
            },
        ],
    }
    history = [{"movie": "Favorite", "tmdb_id": 1, "genre": "Drama", "rating": 5}]
    results = ranker(snapshot, history, strategy="hybrid")
    assert [item["title"] for item in results] == ["Match", "Other"]
    assert results[0]["reason"] == "From a director you liked"


def test_hybrid_handles_missing_embeddings_and_history(ranker):
    snapshot = {"dimensions": 2, "items": [{"title": "A"}, {"title": "B", "embedding": [1, 0]}]}
    assert len(ranker(snapshot, [], strategy="hybrid")) == 2


def test_distinct_tmdb_ids_do_not_collapse_same_title_and_year(ranker):
    snapshot = {
        "version": "test",
        "dimensions": 2,
        "items": [
            {"title": "Shared", "year": 2000, "tmdb_id": 1, "embedding": [1, 0]},
            {"title": "Shared", "year": 2000, "tmdb_id": 2, "embedding": [0, 1]},
        ],
    }
    history = [{"movie": "Shared", "p_year": 2000, "tmdb_id": 1, "rating": 4}]
    assert [item["tmdb_id"] for item in ranker(snapshot, history)] == [2]


def test_tv_season_without_matching_year_is_not_assumed_to_be_series(ranker):
    snapshot = {
        "version": "test",
        "dimensions": 2,
        "items": [
            {"title": "Series", "year": 2020, "is_tv": 1, "tmdb_id": 3, "embedding": [1, 0]},
            {"title": "Other", "year": 2021, "is_tv": 1, "tmdb_id": 4, "embedding": [1, 0]},
        ],
    }
    history = [
        {
            "movie": "Series, Season 2",
            "series_title": "Series",
            "p_year": 2022,
            "tv_show": 1,
            "rating": 4.5,
        }
    ]
    assert {item["title"] for item in ranker(snapshot, history)} == {"Series", "Other"}


def test_missing_id_requires_unique_title_year_and_media(ranker):
    snapshot = {
        "dimensions": 2,
        "items": [
            {"title": "Shared", "year": 2000, "tmdb_id": 1},
            {"title": "Shared", "year": 2000, "tmdb_id": 2},
            {"title": "Shared", "year": 2000, "tmdb_id": 3, "is_tv": 1},
        ],
    }
    history = [{"movie": "Shared", "p_year": 2000, "rating": 5}]
    assert {item["tmdb_id"] for item in ranker(snapshot, history)} == {1, 2, 3}
    history[0]["tv_show"] = 1
    assert {item["tmdb_id"] for item in ranker(snapshot, history)} == {1, 2}


def test_watched_title_with_id_can_match_catalog_without_id(ranker):
    snapshot = {
        "dimensions": 0,
        "items": [
            {"title": "Already watched", "year": 2000, "genre": "Drama"},
            {"title": "New title", "year": 2001, "genre": "Drama"},
        ],
    }
    history = [{"movie": "Already watched", "p_year": 2000, "tmdb_id": 1, "rating": 5}]
    assert [item["title"] for item in ranker(snapshot, history)] == ["New title"]


def test_unknown_id_never_falls_back_to_title(ranker):
    snapshot = {"dimensions": 2, "items": [{"title": "Film", "year": 2000, "tmdb_id": 1}]}
    history = [{"movie": "Film", "p_year": 2000, "tmdb_id": 2, "rating": 5}]
    assert len(ranker(snapshot, history)) == 1


def test_missing_year_does_not_match_even_if_title_is_unique(ranker):
    snapshot = {"dimensions": 2, "items": [{"title": "Film", "tmdb_id": 1}]}
    assert len(ranker(snapshot, [{"movie": "Film", "rating": 5}])) == 1
