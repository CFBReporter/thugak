"""The pick scorecard: how often the model's recommended pick wins.

A "pick" is only a game's main pick -- the one bet `the_call` names -- from
the last stored read before kickoff. Games the model said not to bet are not
picks, so they never count for or against it. One pick per game, which is
also what the game list highlights.

Grading reuses the rule that settles every bet (`lookback._resolved_yes`), so
the scorecard, the game view and the record can never disagree about whether
a bet won.
"""

from __future__ import annotations

import json
from datetime import date as _date, timedelta
from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from ..analysis.lookback import Actual, _resolved_yes
from ..analysis.verdict import BET, SMALL

# The owner's scale, on win percentage (0-100): (floor, letter), best first.
GRADES = ((85.0, "A"), (70.0, "B"), (55.0, "C"), (40.0, "D"))


def letter(win_pct: float) -> str:
    for floor, grade in GRADES:
        if win_pct >= floor:
            return grade
    return "F"


def main_pick(the_call: str | None, bets_json: str | list | None) -> dict[str, Any] | None:
    """The stored bet `the_call` names, if it is a bet the model recommends."""
    if not the_call or not the_call.startswith("Bet "):
        return None
    try:
        bets = json.loads(bets_json) if isinstance(bets_json, str) else bets_json
    except ValueError:
        return None
    if not isinstance(bets, list):
        return None
    for b in bets:
        if (
            isinstance(b, dict)
            and b.get("bet")
            and b.get("recommendation") in (BET, SMALL)
            and the_call.startswith(f"Bet {b['bet']} at ")
        ):
            return b
    return None


def grade_pick(
    pick: Mapping[str, Any], home_team: str, away_team: str,
    home_score: int, away_score: int,
) -> str | None:
    """"WON", "LOST", or None when the pick's terms were not recorded."""
    bet = SimpleNamespace(
        kind=pick.get("kind"), side=pick.get("side") or "yes",
        threshold=pick.get("threshold"), subject_team=pick.get("subject_team"),
    )
    actual = Actual(
        home_team=home_team, away_team=away_team, home_label="", away_label="",
        home_score=int(home_score), away_score=int(away_score),
    )
    won = _resolved_yes(bet, actual)
    if won is None:
        return None
    return "WON" if won else "LOST"


def latest_per_game(rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Each game's last stored read that has a call, in first-seen order."""
    best: dict[str, Mapping[str, Any]] = {}
    for r in rows:
        if r["the_call"] is None:
            continue
        cur = best.get(r["game_id"])
        if cur is None or (r["as_of"] or "") > (cur["as_of"] or ""):
            best[r["game_id"]] = r
    return list(best.values())
