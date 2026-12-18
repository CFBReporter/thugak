"""The pick report card: how the model's recommended bets did today.

A game's picks are the bets `the_call` recommends -- the main pick and any
"Also playable" -- from the last stored read before kickoff. Games the model
said not to bet have none, and longshots against the prediction are never
in the call. Every pick counts on its own (owner's rule): a game with two
picks that split adds one win and one loss.

Grading reuses the rule that settles every bet (`lookback._resolved_yes`), so
the report card, the game view and the record can never disagree about
whether a bet won.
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


def recommended_picks(the_call: str | None, bets_json: str | list | None) -> list[dict[str, Any]]:
    """The stored bets `the_call` recommends, main pick first.

    `verdict.the_call` writes "Bet {main} at ..." and, when more clear their
    bar, "Also playable: {bet} at ..., {bet} at ...". Each name is matched
    with its trailing " at " so one bet's name cannot match inside another's.
    Only actionable bets count, so a call naming a pass yields nothing."""
    if not the_call or not the_call.startswith("Bet "):
        return []
    try:
        bets = json.loads(bets_json) if isinstance(bets_json, str) else bets_json
    except ValueError:
        return []
    if not isinstance(bets, list):
        return []
    usable = [
        b for b in bets
        if isinstance(b, dict) and b.get("bet") and b.get("recommendation") in (BET, SMALL)
    ]
    main = next((b for b in usable if the_call.startswith(f"Bet {b['bet']} at ")), None)
    if main is None:
        return []
    out = [main]
    _, sep, rest = the_call.partition("Also playable: ")
    if sep:
        found = []
        for b in usable:
            if b is main:
                continue
            for lead in ("", ", "):
                i = rest.find(f"{lead}{b['bet']} at ")
                if i == 0 or (lead and i > 0):
                    found.append((i, b))
                    break
        out += [b for _, b in sorted(found, key=lambda t: t[0])]
    return out


# What the report card needs from a pick; everything else stays in `bets`.
PICK_FIELDS = ("bet", "kind", "side", "threshold", "subject_team", "all_in_cost")


def picks_json(the_call: str | None, bets_json: str | list | None) -> str | None:
    """The recommended picks, trimmed to PICK_FIELDS, as compact JSON (or
    None when there are none)."""
    picks = recommended_picks(the_call, bets_json)
    if not picks:
        return None
    return json.dumps([{k: p.get(k) for k in PICK_FIELDS} for p in picks], separators=(",", ":"))


def stored_picks(pick_col: str | None) -> list[dict[str, Any]]:
    """Parse the `pick` column; [] when empty or unreadable."""
    if not pick_col:
        return []
    try:
        picks = json.loads(pick_col)
    except ValueError:
        return []
    if not isinstance(picks, list):
        return []
    return [p for p in picks if isinstance(p, dict) and p.get("bet")]


def game_outcome(won: int, lost: int, pending: int) -> str | None:
    """WON (all hit), LOST (all missed), PARTIAL (a split), or None while
    any pick is still to play or none could be graded."""
    if pending or not (won or lost):
        return None
    if won and lost:
        return "PARTIAL"
    return "WON" if won else "LOST"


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


def _profit_per_100(cost: Any, outcome: str | None) -> float | None:
    if cost is None or outcome not in ("WON", "LOST"):
        return None
    c = float(cost)
    return round(100 * ((1.0 - c) if outcome == "WON" else -c), 2)


def saved_view(
    the_call: str | None, bets_json: str | list | None,
    home_team: str, away_team: str, home_score: int, away_score: int,
) -> dict[str, Any] | None:
    """A finished game as the model actually called it before tip-off.

    The game page, the slate badge and the report card all read the same
    saved call, so they cannot disagree. Returns None when nothing was saved
    (the page then falls back to rebuilding the call from price history).
    `slots` maps each saved bet's slot to it plus its outcome, for the table.
    """
    if the_call is None or bets_json is None:
        return None
    try:
        bets = json.loads(bets_json) if isinstance(bets_json, str) else bets_json
    except ValueError:
        return None
    if not isinstance(bets, list):
        return None

    def grade(b: Mapping[str, Any]) -> str:
        if b.get("recommendation") not in (BET, SMALL):
            return "not recommended"
        return grade_pick(b, home_team, away_team, home_score, away_score) or "could not grade"

    picks = []
    for b in recommended_picks(the_call, bets):
        outcome = grade(b)
        picks.append({
            "bet": b["bet"], "outcome": outcome, "all_in_cost": b.get("all_in_cost"),
            "profit_per_100_contracts_usd": _profit_per_100(b.get("all_in_cost"), outcome),
        })
    graded = [p for p in picks if p["outcome"] in ("WON", "LOST")]
    if not graded:
        summary = "No bet was recommended on this game, so there is nothing to grade."
    else:
        won = sum(p["outcome"] == "WON" for p in graded)
        profit = sum(p["profit_per_100_contracts_usd"] or 0.0 for p in graded)
        summary = (f"{won} of {len(graded)} recommended bet(s) won, "
                   f"${profit:+,.2f} per 100 contracts each.")
    slots = {}
    for b in bets:
        if isinstance(b, dict) and b.get("slot"):
            outcome = grade(b)
            slots[b["slot"]] = {
                **b, "outcome": outcome,
                "profit_per_100_contracts_usd": _profit_per_100(b.get("all_in_cost"), outcome),
            }
    return {"the_call": the_call, "picks": picks, "bets_graded": summary, "slots": slots}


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
    """Today's report card for a league's recommended bets: won / graded.

    Daily, not season-to-date: only picks on today's (Central) slate count.
    Each hourly run settles the games that have finished, so the grade fills
    in through the day; picks whose games are not final yet are `pending`.
    """
    won = lost = pending = 0
    staked = profit = 0.0
    picked_games = 0
    for r in latest_per_game(store.pick_rows(conn, league, today)):
        picks = stored_picks(r["pick"])
        picked_games += bool(picks)
        if r["actual_home"] is None or not r["home_team"]:
            pending += len(picks)
            continue
        for pick in picks:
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
        "picked_games": picked_games,
        "slate_games": store.slate_game_count(conn, league, today),
    }
