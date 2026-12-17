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
import math
from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from .. import store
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


# What the scorecard needs from a pick; everything else stays in `bets`.
PICK_FIELDS = ("bet", "kind", "side", "threshold", "subject_team", "all_in_cost")


def pick_json(the_call: str | None, bets_json: str | list | None) -> str | None:
    """The main pick, trimmed to PICK_FIELDS, as compact JSON (or None)."""
    p = main_pick(the_call, bets_json)
    if p is None:
        return None
    return json.dumps({k: p.get(k) for k in PICK_FIELDS}, separators=(",", ":"))


def stored_pick(pick_col: str | None) -> dict[str, Any] | None:
    """Parse the `pick` column; None when empty or unreadable."""
    if not pick_col:
        return None
    try:
        p = json.loads(pick_col)
    except ValueError:
        return None
    return p if isinstance(p, dict) and p.get("bet") else None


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
    """Each game's last stored read that has a call, in first-seen order.

    `as_of` is the model cutoff (kickoff - 1h), not the time of the read, so
    a model promotion leaves two rows with the same as_of. The later insert
    (higher pred_id) is the later read and wins the tie."""
    def key(r: Mapping[str, Any]) -> tuple[str, int]:
        return (r["as_of"] or "", _pred_id(r))

    best: dict[str, Mapping[str, Any]] = {}
    for r in rows:
        if r["the_call"] is None:
            continue
        cur = best.get(r["game_id"])
        if cur is None or key(r) > key(cur):
            best[r["game_id"]] = r
    return list(best.values())


def _pred_id(r: Mapping[str, Any]) -> int:
    try:
        return int(r["pred_id"])
    except (KeyError, IndexError, TypeError, ValueError):
        return 0


def scorecard_conn(conn: Any, league: str, *, today: str) -> dict[str, Any]:
    """Today's report card for a league's main picks.

    Daily, not season-to-date: only picks on today's (Central) slate count.
    Each hourly run settles the games that have finished, so the grade fills
    in through the day; picks whose games are not final yet are `pending`.
    """
    won = lost = pending = 0
    staked = profit = 0.0
    for r in latest_per_game(store.pick_rows(conn, league, today)):
        pick = stored_pick(r["pick"])
        if pick is None:
            continue
        if r["actual_home"] is None or not r["home_team"]:
            pending += 1
            continue
        outcome = grade_pick(pick, r["home_team"], r["away_team"],
                             r["actual_home"], r["actual_away"])
        if outcome is None:
            continue
        hit = outcome == "WON"
        won += hit
        lost += not hit
        cost = pick.get("all_in_cost")
        if cost is not None:
            staked += float(cost)
            profit += (1.0 - float(cost)) if hit else -float(cost)
    graded = won + lost
    # Truncated, not rounded, and graded from the same number, so the card
    # can never show "85.0%" beside a B.
    win_pct = math.floor(1000 * won / graded) / 10 if graded else None
    return {
        "league": league,
        "date": today,
        "graded": graded,
        "won": won,
        "lost": lost,
        "pending": pending,
        "win_pct": win_pct,
        "grade": letter(win_pct) if win_pct is not None else None,
        "staked": round(staked, 4),
        "profit": round(profit, 4),
        "per_100": round(profit / staked * 100, 2) if staked else None,
    }
