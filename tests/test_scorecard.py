"""The pick scorecard: which bet is the game's pick, did it win, what grade."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from thugsak.model.scorecard import grade_pick, latest_per_game, letter, main_pick  # noqa: E402

BETS = [
    {"slot": "moneyline_home", "recommendation": "BET", "bet": "Memphis wins",
     "all_in_cost": 0.42, "kind": "game", "side": "yes", "threshold": None,
     "subject_team": "nba:MEM"},
    {"slot": "total", "recommendation": "NO", "bet": "Over 227.5",
     "all_in_cost": 0.51, "kind": "total", "side": "yes", "threshold": 227.5,
     "subject_team": None},
]


def test_main_pick_is_the_bet_the_call_names():
    call = "Bet Memphis wins at 0.41 (0.420 all-in) -- full stake."
    assert main_pick(call, json.dumps(BETS))["slot"] == "moneyline_home"
    assert main_pick(call, BETS)["slot"] == "moneyline_home"


def test_no_bet_call_has_no_pick():
    assert main_pick("Do not bet this game. None of the five clears its bar.", json.dumps(BETS)) is None
    assert main_pick(None, json.dumps(BETS)) is None


def test_call_naming_a_missing_bet_has_no_pick():
    assert main_pick("Bet Denver wins at 0.55 (...)", json.dumps(BETS)) is None
    assert main_pick("Bet Memphis wins at 0.41", "not json") is None
    assert main_pick("Bet Memphis wins at 0.41", None) is None


def test_a_pass_named_by_the_call_is_not_a_pick():
    assert main_pick("Bet Over 227.5 at 0.50", json.dumps(BETS)) is None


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
