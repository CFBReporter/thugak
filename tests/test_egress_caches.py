"""The Postgres read caches that keep Supabase egress inside the free plan.

In Nov 2026 the hourly site build used 12.5 GB of egress in 16 days against a
5 GB monthly quota: every game view re-downloaded the season's games (one
query per cutoff) and every settled prediction with its JSON (for the model
badge). These tests pin the fixes. The caches are Postgres-only, so the tests
route a SQLite connection through the Postgres code path.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from thugsak import store  # noqa: E402
from thugsak.model import report  # noqa: E402

L = "nba"


@pytest.fixture()
def db(tmp_path):
    p = tmp_path / "t.db"
    store.init_db(p)
    store.invalidate_read_caches()
    yield p
    store.invalidate_read_caches()


@pytest.fixture()
def as_postgres(monkeypatch):
    """Take the Postgres branch (caches on) with a SQLite connection."""
    monkeypatch.setattr(store, "is_postgres", lambda conn: True)
    monkeypatch.setattr(store, "db_ident", lambda conn: "test-db")


def _game(conn, gid, day, *, hs=110, aws=100, season=2027, completed=1):
    store.upsert_game(conn, {
        "game_id": gid, "league": L, "season": season, "season_type": "regular",
        "start_time": f"2026-11-{day:02d}T01:00:00+00:00",
        "home_team": "nba:A", "away_team": "nba:B",
        "home_score": hs, "away_score": aws, "completed": completed,
        "neutral_site": 0, "source": "test", "slate_date": f"2026-11-{day:02d}",
    })


def _pred(conn, gid, day, *, home=112.0, away=101.0):
    store.save_prediction(conn, {
        "game_id": gid, "league": L, "as_of": f"2026-11-{day:02d}T00:00:00+00:00",
        "pred_home_points": home, "pred_away_points": away,
        "pred_spread": home - away, "pred_total": home + away,
        "model_version": "v1", "matchup": "B @ A",
        "slate_date": f"2026-11-{day:02d}",
        "home_team": "nba:A", "away_team": "nba:B",
        "payload": {"anchors": [{"name": "market", "spread": 9.5, "total": 214.5}]},
    })


def _ids(rows):
    return [r["game_id"] for r in rows]


@pytest.mark.parametrize("cutoff,season,limit", [
    ("2026-11-04T00:00:00+00:00", None, None),
    ("2026-11-09T00:00:00+00:00", None, None),
    ("2026-11-09T00:00:00+00:00", 2027, None),
    ("2026-11-09T00:00:00+00:00", None, 2),
    ("2026-11-30T00:00:00+00:00", 2026, None),
])
def test_cached_games_before_matches_the_direct_query(db, monkeypatch, cutoff, season, limit):
    with store.connect(db) as conn:
        for i, day in enumerate((2, 3, 5, 8, 10)):
            _game(conn, f"g{day}", day, season=2026 if i == 0 else 2027)
        _game(conn, "open", 6, completed=0, hs=None, aws=None)
        conn.commit()
        direct = _ids(store.games_before(conn, L, cutoff, season=season, limit=limit))
        monkeypatch.setattr(store, "is_postgres", lambda c: True)
        monkeypatch.setattr(store, "db_ident", lambda c: "test-db")
        cached = _ids(store.games_before(conn, L, cutoff, season=season, limit=limit))
    assert cached == direct


def test_one_season_load_serves_every_cutoff(db, as_postgres):
    with store.connect(db) as conn:
        for day in (2, 4, 6):
            _game(conn, f"g{day}", day)
        conn.commit()
        assert _ids(store.games_before(conn, L, "2026-11-05T00:00:00+00:00")) == ["g4", "g2"]
        conn.execute("DELETE FROM games")  # not seen: served from the cache
        assert _ids(store.games_before(conn, L, "2026-11-07T00:00:00+00:00")) == ["g6", "g4", "g2"]


def test_games_write_drops_the_season_cache_but_player_games_does_not(db, as_postgres):
    with store.connect(db) as conn:
        _game(conn, "g2", 2)
        conn.commit()
        cutoff = "2026-11-30T00:00:00+00:00"
        assert _ids(store.games_before(conn, L, cutoff)) == ["g2"]
        _game(conn, "g4", 4)
        conn.commit()
        store._on_db_write("INSERT INTO player_games (athlete_id) VALUES (1)")
        assert _ids(store.games_before(conn, L, cutoff)) == ["g2"]
        store._on_db_write("INSERT INTO games (game_id) VALUES ('g4')")
        assert _ids(store.games_before(conn, L, cutoff)) == ["g4", "g2"]


def test_settled_predictions_cache_drops_on_predictions_write(db, as_postgres):
    with store.connect(db) as conn:
        _game(conn, "g2", 2)
        _pred(conn, "g2", 2)
        store.settle_predictions(conn, L)
        conn.commit()
        assert len(store.settled_predictions(conn, L)) == 1
        _game(conn, "g4", 4)
        _pred(conn, "g4", 4)
        store.settle_predictions(conn, L)
        conn.commit()
        assert len(store.settled_predictions(conn, L)) == 1  # cached
        store._on_db_write("UPDATE predictions SET settled_at='x'")
        assert len(store.settled_predictions(conn, L)) == 2


def test_badge_matches_the_overview_without_reading_payload(db, monkeypatch):
    monkeypatch.setattr(report, "_since", lambda days: "2026-01-01")
    with store.connect(db) as conn:
        for day in range(1, 13):
            _game(conn, f"g{day}", day, hs=100 + day, aws=100)
            _pred(conn, f"g{day}", day, home=104.0, away=99.0)
        store.settle_predictions(conn, L)
        conn.commit()

        seen_columns = []
        real = store.settled_predictions

        def spy(*a, **kw):
            seen_columns.append(kw.get("columns", "*"))
            return real(*a, **kw)

        monkeypatch.setattr(store, "settled_predictions", spy)
        badge = report.badge_conn(conn, L)
        assert all("payload" not in c and "bets" not in c and c != "*" for c in seen_columns)

        live = report.overview_conn(conn, L)["live_4_weeks"]
    assert live["n"] == 12
    assert badge["avg_miss_margin"] == live["mae_margin"]
    assert badge["avg_miss_total"] == live["mae_total"]
    assert badge["avg_miss_basis"] == "live, last 4 weeks"
    assert badge["version"] == "v1"


def test_preload_reuses_a_fresh_window_that_covers_the_request(db):
    from thugsak import matching

    store.GAME_INDEX.clear()
    with store.connect(db) as conn:
        _game(conn, "g2", 2)
        _game(conn, "g4", 4)
        conn.commit()
        assert matching.preload_games(conn, L, "2026-11-01", "2026-11-20") == 2
        conn.execute("DELETE FROM games WHERE game_id='g4'")  # not seen: reused
        assert matching.preload_games(conn, L, "2026-11-01", "2026-11-20") == 2
        assert matching.preload_games(conn, L, "2026-11-02", "2026-11-10") == 2
        # A wider window than the one loaded has to query again.
        assert matching.preload_games(conn, L, "2026-10-01", "2026-11-20") == 1
        # And a game write drops the index.
        _game(conn, "g6", 6)
        conn.commit()
        assert matching.preload_games(conn, L, "2026-10-01", "2026-11-20") == 2
    store.GAME_INDEX.clear()


def test_overview_still_compares_to_the_book(db, monkeypatch):
    monkeypatch.setattr(report, "_since", lambda days: "2026-01-01")
    with store.connect(db) as conn:
        _game(conn, "g2", 2, hs=110, aws=100)
        _pred(conn, "g2", 2)
        store.settle_predictions(conn, L)
        conn.commit()
        o = report.overview_conn(conn, L)
    assert o["live_all"]["book_n"] == 1
    assert o["live_all"]["book_mae_margin"] == 0.5
