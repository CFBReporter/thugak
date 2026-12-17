"""The pick scorecard: which bet is the game's pick, did it win, what grade."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from thugsak.model.scorecard import grade_pick, latest_per_game, letter, recommended_picks  # noqa: E402

BETS = [
    {"slot": "moneyline_home", "recommendation": "BET", "bet": "Memphis wins",
     "all_in_cost": 0.42, "kind": "game", "side": "yes", "threshold": None,
     "subject_team": "nba:MEM"},
    {"slot": "total", "recommendation": "NO", "bet": "Over 227.5",
     "all_in_cost": 0.51, "kind": "total", "side": "yes", "threshold": 227.5,
     "subject_team": None},
]


def names(picks):
    return [p["bet"] for p in picks]


def test_the_main_pick_is_the_bet_the_call_names():
    call = "Bet Memphis wins at 0.41 (0.420 all-in) -- full stake."
    assert names(recommended_picks(call, json.dumps(BETS))) == ["Memphis wins"]
    assert names(recommended_picks(call, BETS)) == ["Memphis wins"]


def test_also_playable_bets_are_picks_too_main_first():
    bets = BETS + [{"slot": "spread_home", "recommendation": "SMALL", "bet": "Memphis by over 3.5",
                    "all_in_cost": 0.38, "kind": "spread", "side": "yes", "threshold": 3.5,
                    "subject_team": "nba:MEM"}]
    call = ("Bet Memphis wins at 0.41 (0.420 all-in) -- full stake. Edge +6.0% after fees "
            "against a bar of 3%. Also playable: Memphis by over 3.5 at 0.37 (small stake).")
    assert names(recommended_picks(call, bets)) == ["Memphis wins", "Memphis by over 3.5"]


def test_no_bet_call_has_no_pick():
    assert recommended_picks("Do not bet this game. None of the five clears its bar.", json.dumps(BETS)) == []
    assert recommended_picks(None, json.dumps(BETS)) == []


def test_call_naming_a_missing_bet_has_no_pick():
    assert recommended_picks("Bet Denver wins at 0.55 (...)", json.dumps(BETS)) == []
    assert recommended_picks("Bet Memphis wins at 0.41", "not json") == []
    assert recommended_picks("Bet Memphis wins at 0.41", None) == []


def test_a_pass_named_by_the_call_is_not_a_pick():
    assert recommended_picks("Bet Over 227.5 at 0.50", json.dumps(BETS)) == []


def test_grade_pick_moneyline():
    p = BETS[0]
    assert grade_pick(p, "nba:MEM", "nba:DEN", 110, 100) == "WON"
    assert grade_pick(p, "nba:MEM", "nba:DEN", 100, 110) == "LOST"


def test_grade_pick_without_terms_is_none():
    assert grade_pick({"kind": "game", "side": "yes"}, "nba:MEM", "nba:DEN", 110, 100) is None


@pytest.mark.parametrize("pct,grade", [
    (100, "A"), (85.0, "A"), (84.99, "B"), (70.0, "B"), (69.99, "C"),
    (55.0, "C"), (54.99, "D"), (40.0, "D"), (39.99, "F"), (0, "F"),
])
def test_letter_scale(pct, grade):
    assert letter(pct) == grade


def test_latest_row_per_game_wins():
    rows = [
        {"game_id": "g", "as_of": "2026-11-11T20:00", "the_call": "Bet A at 1"},
        {"game_id": "g", "as_of": "2026-11-11T22:00", "the_call": "Bet B at 1"},
        {"game_id": "g", "as_of": "2026-11-11T23:00", "the_call": None},
    ]
    assert [r["the_call"] for r in latest_per_game(rows)] == ["Bet B at 1"]


# --------------------------------------------------------------------------
# the scorecard over stored predictions
# --------------------------------------------------------------------------

from thugsak import store  # noqa: E402
from thugsak.model.scorecard import scorecard_conn  # noqa: E402

L = "nba"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "t.db"
    store.init_db(path)
    return path


def _bet(home, cost, name="Home wins"):
    return {"slot": "moneyline_home", "recommendation": "BET", "bet": name,
            "all_in_cost": cost, "kind": "game", "side": "yes",
            "threshold": None, "subject_team": home}


def _picked_game(conn, gid, day, *, home_won, calls):
    """A finished game with one stored prediction per (as_of, bet) in `calls`."""
    home, away = f"nba:{gid}H", f"nba:{gid}A"
    store.upsert_game(conn, {
        "game_id": gid, "league": L, "season": 2027, "season_type": "regular",
        "start_time": f"{day}T23:00:00+00:00", "home_team": home, "away_team": away,
        "home_score": 110 if home_won else 100, "away_score": 100 if home_won else 110,
        "completed": 1, "neutral_site": 0, "source": "test", "slate_date": day,
    })
    for as_of, bet in calls:
        store.save_prediction(conn, {
            "game_id": gid, "league": L, "as_of": as_of, "model_version": "v1",
            "pred_home_points": 105, "pred_away_points": 100, "pred_spread": 5,
            "pred_total": 205, "matchup": f"{gid}A @ {gid}H", "slate_date": day,
            "home_team": home, "away_team": away,
        })
        bets = [bet(home)] if bet else []
        call = f"Bet {bets[0]['bet']} at 0.40" if bets else "Do not bet this game."
        store.record_bets(conn, gid, as_of, bets=bets, the_call=call)


def test_scorecard_counts_one_pick_per_game_and_money(db):
    with store.connect(db) as conn:
        # g1: an early read picked the away side (would lose); the last read
        # before kickoff picked the home side at 0.42, which won.
        _picked_game(conn, "g1", "2026-11-11", home_won=True, calls=[
            ("2026-11-11T20:00:00+00:00", lambda h: {**_bet(h, 0.50, "Away wins"), "subject_team": "x"}),
            ("2026-11-11T22:00:00+00:00", lambda h: _bet(h, 0.42)),
        ])
        _picked_game(conn, "g2", "2026-11-11", home_won=False, calls=[
            ("2026-11-11T22:00:00+00:00", lambda h: _bet(h, 0.60)),
        ])
        _picked_game(conn, "g3", "2026-11-11", home_won=True, calls=[
            ("2026-11-11T22:00:00+00:00", None),   # "do not bet": not a pick
        ])
        # g4: picked early, then the last read said do not bet -> not a pick.
        _picked_game(conn, "g4", "2026-11-11", home_won=False, calls=[
            ("2026-11-11T20:00:00+00:00", lambda h: _bet(h, 0.30)),
            ("2026-11-11T22:00:00+00:00", None),
        ])
        store.settle_predictions(conn, L)
        conn.commit()
        sc = scorecard_conn(conn, L, today="2026-11-11")
    assert (sc["graded"], sc["won"], sc["lost"]) == (2, 1, 1)
    assert sc["win_pct"] == 50.0 and sc["grade"] == "D"
    assert sc["staked"] == pytest.approx(1.02)
    assert sc["profit"] == pytest.approx(0.58 - 0.60)
    assert sc["per_100"] == round(-0.02 / 1.02 * 100, 2)


def _two_pick_game(conn, gid, day, *, home_won):
    """Two recommended bets: home wins (0.40) and away wins (0.30) -- they
    can never both hit, so a final always splits them 1-1."""
    home, away = f"nba:{gid}H", f"nba:{gid}A"
    _picked_game(conn, gid, day, home_won=home_won, calls=[])
    as_of = f"{day}T22:00:00+00:00"
    store.save_prediction(conn, {
        "game_id": gid, "league": L, "as_of": as_of, "model_version": "v1",
        "pred_home_points": 105, "pred_away_points": 100, "pred_spread": 5,
        "pred_total": 205, "matchup": f"{gid}A @ {gid}H", "slate_date": day,
        "home_team": home, "away_team": away,
    })
    bets = [_bet(home, 0.40, "Home wins"),
            {**_bet(home, 0.30, "Away wins"), "slot": "moneyline_away", "subject_team": away}]
    store.record_bets(conn, gid, as_of, bets=bets,
                      the_call="Bet Home wins at 0.39 (0.400 all-in) -- full stake. "
                               "Also playable: Away wins at 0.29 (small stake).")


def test_every_recommended_bet_counts_not_one_per_game(db):
    with store.connect(db) as conn:
        _two_pick_game(conn, "m", "2026-11-11", home_won=True)     # 1 won, 1 lost
        _picked_game(conn, "s", "2026-11-11", home_won=True,         # 1 won
                     calls=[("2026-11-11T22:00:00+00:00", lambda h: _bet(h, 0.50))])
        store.settle_predictions(conn, L)
        conn.commit()
        sc = scorecard_conn(conn, L, today="2026-11-11")
    assert (sc["graded"], sc["won"], sc["lost"]) == (3, 2, 1)
    assert sc["win_pct"] == 66.6 and sc["grade"] == "C"
    assert sc["staked"] == pytest.approx(1.20)
    assert sc["profit"] == pytest.approx(0.60 - 0.30 + 0.50)


def test_scorecard_empty_league(db):
    with store.connect(db) as conn:
        sc = scorecard_conn(conn, L, today="2026-11-11")
    assert sc["graded"] == 0 and sc["pending"] == 0
    assert sc["grade"] is None and sc["win_pct"] is None and sc["per_100"] is None


def test_only_todays_picks_count_and_unfinished_ones_are_pending(db):
    """The card is a daily report: other days are left out, and today's
    unfinished picks are counted as still to play until a run grades them."""
    with store.connect(db) as conn:
        _picked_game(conn, "a", "2026-11-11", home_won=True,
                     calls=[("2026-11-11T22:00:00+00:00", lambda h: _bet(h, 0.40))])
        _picked_game(conn, "b", "2026-11-10", home_won=False,
                     calls=[("2026-11-10T22:00:00+00:00", lambda h: _bet(h, 0.40))])
        _picked_game(conn, "c", "2026-11-11", home_won=True,
                     calls=[("2026-11-11T23:00:00+00:00", lambda h: _bet(h, 0.40))])
        conn.execute("UPDATE games SET completed=0, home_score=NULL, away_score=NULL WHERE game_id='c'")
        store.settle_predictions(conn, L)
        conn.commit()
        sc = scorecard_conn(conn, L, today="2026-11-11")
        assert sc["date"] == "2026-11-11"
        assert (sc["graded"], sc["won"], sc["lost"], sc["pending"]) == (1, 1, 0, 1)
        assert sc["grade"] == "A" and sc["win_pct"] == 100.0

        # Next hourly run: c has finished and is settled -> added to today.
        conn.execute("UPDATE games SET completed=1, home_score=100, away_score=110 WHERE game_id='c'")
        store.settle_predictions(conn, L)
        conn.commit()
        sc = scorecard_conn(conn, L, today="2026-11-11")
    assert (sc["graded"], sc["won"], sc["lost"], sc["pending"]) == (2, 1, 1, 0)
    assert sc["win_pct"] == 50.0 and sc["grade"] == "D"
    assert "yesterday" not in sc


# --------------------------------------------------------------------------
# the game list marks the pick
# --------------------------------------------------------------------------

import asyncio  # noqa: E402

from thugsak.mcp import tools  # noqa: E402


def test_list_games_marks_the_pick(db):
    day = "2026-11-11"
    with store.connect(db) as conn:
        _picked_game(conn, "p", day, home_won=True,
                     calls=[(f"{day}T22:00:00+00:00", lambda h: _bet(h, 0.40, "Pwins"))])
        _picked_game(conn, "n", day, home_won=True,
                     calls=[(f"{day}T22:00:00+00:00", None)])
        # Not settled yet: the pick shows, with no outcome.
        conn.execute("UPDATE games SET completed=0, home_score=NULL, away_score=NULL WHERE game_id='p'")
        conn.commit()
    rows = {g["game_id"]: g for g in asyncio.run(tools.list_games(L, day, prices="none", db=str(db)))["games"]}
    assert rows["p"]["pick"] == {"bets": ["Pwins"], "won": 0, "lost": 0, "outcome": None}
    assert rows["n"]["pick"] is None

    with store.connect(db) as conn:
        conn.execute("UPDATE games SET completed=1, home_score=110, away_score=100 WHERE game_id='p'")
        conn.commit()
    rows = {g["game_id"]: g for g in asyncio.run(tools.list_games(L, day, prices="none", db=str(db)))["games"]}
    assert rows["p"]["pick"] == {"bets": ["Pwins"], "won": 1, "lost": 0, "outcome": "WON"}


def test_list_games_tags_a_split_as_partial(db):
    with store.connect(db) as conn:
        _two_pick_game(conn, "m", "2026-11-11", home_won=False)
        conn.commit()
    rows = {g["game_id"]: g for g in asyncio.run(tools.list_games(L, "2026-11-11", prices="none", db=str(db)))["games"]}
    assert rows["m"]["pick"] == {"bets": ["Home wins", "Away wins"], "won": 1, "lost": 1, "outcome": "PARTIAL"}


# --------------------------------------------------------------------------
# final-review fixes
# --------------------------------------------------------------------------

def test_two_versions_at_the_same_cutoff_count_the_newer_row(db):
    """as_of is fixed per game (kickoff - 1h); a model promotion writes a
    second row with the same as_of. The newer row is the last read."""
    with store.connect(db) as conn:
        _picked_game(conn, "v", "2026-11-11", home_won=True, calls=[])
        home = "nba:vH"
        for version, bet in (("v3", {**_bet(home, 0.50, "Away wins"), "subject_team": "nba:vA"}),
                             ("v4", _bet(home, 0.40))):
            store.save_prediction(conn, {
                "game_id": "v", "league": L, "as_of": "2026-11-11T22:00:00+00:00",
                "model_version": version, "pred_home_points": 105, "pred_away_points": 100,
                "pred_spread": 5, "pred_total": 205, "matchup": "vA @ vH",
                "slate_date": "2026-11-11", "home_team": home, "away_team": "nba:vA",
            })
            store.record_bets(conn, "v", "2026-11-11T22:00:00+00:00", bets=[bet],
                              the_call=f"Bet {bet['bet']} at 0.40", model_version=version)
        store.settle_predictions(conn, L)
        conn.commit()
        sc = scorecard_conn(conn, L, today="2026-11-11")
    assert (sc["graded"], sc["won"]) == (1, 1)


def test_grade_matches_the_percentage_shown(db):
    with store.connect(db) as conn:
        for i in range(113):
            _picked_game(conn, f"r{i}", "2026-11-11", home_won=i < 96,
                         calls=[("2026-11-11T22:00:00+00:00", lambda h: _bet(h, 0.40))])
        store.settle_predictions(conn, L)
        conn.commit()
        sc = scorecard_conn(conn, L, today="2026-11-11")
    # 96/113 = 84.96%: shown as 84.9, graded B -- never "85.0%" beside a B.
    assert sc["win_pct"] == 84.9 and sc["grade"] == "B"


def test_record_bets_stores_only_the_pick_for_the_scorecard(db):
    with store.connect(db) as conn:
        _picked_game(conn, "s", "2026-11-11", home_won=True,
                     calls=[("2026-11-11T22:00:00+00:00", lambda h: _bet(h, 0.40))])
        row = conn.execute("SELECT pick FROM predictions WHERE game_id='s'").fetchone()
        assert [p["bet"] for p in json.loads(row["pick"])] == ["Home wins"]
        store.settle_predictions(conn, L)
        # The scorecard read carries the small pick, never the bets JSON.
        assert "bets" not in store.pick_rows(conn, L, "2026-11-11")[0].keys()
        # A later "do not bet" read clears the pick.
        store.record_bets(conn, "s", "2026-11-11T22:00:00+00:00", bets=[],
                          the_call="Do not bet this game.")
        assert conn.execute("SELECT pick FROM predictions WHERE game_id='s'").fetchone()["pick"] is None


def test_init_backfills_the_pick_on_old_rows(db):
    with store.connect(db) as conn:
        _picked_game(conn, "o", "2026-11-11", home_won=True,
                     calls=[("2026-11-11T22:00:00+00:00", lambda h: _bet(h, 0.40))])
        conn.execute("UPDATE predictions SET pick=NULL")
        conn.execute("DELETE FROM meta WHERE key='pick_backfill'")
        conn.commit()
    store.init_db(db)
    with store.connect(db) as conn:
        assert json.loads(conn.execute("SELECT pick FROM predictions").fetchone()["pick"])[0]["bet"] == "Home wins"


def test_no_recording_once_a_game_has_started():
    from datetime import datetime, timezone
    now = datetime(2026, 11, 12, 1, 30, tzinfo=timezone.utc)
    upcoming = {"start_time": "2026-11-12T02:00:00+00:00", "completed": 0, "home_score": None}
    started = {"start_time": "2026-11-12T01:00:00+00:00", "completed": 0, "home_score": None}
    final = {"start_time": "2026-11-11T20:00:00+00:00", "completed": 1, "home_score": 99}
    assert tools.recording_allowed(upcoming, now=now) is True
    assert tools.recording_allowed(started, now=now) is False
    assert tools.recording_allowed(final, now=now) is False
