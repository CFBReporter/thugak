# Pick scorecard, pick highlight, back-arrow position, NFL coverage

Date: 2026-12-16. Status: approved by the owner in conversation.

## Intent

The owner feels the model is not improving much and wants a plain verdict on
the one thing that matters to them: when the model says "bet this", how often
is it right, and does it make money. Two smaller usability fixes ride along,
plus a data bug that was starving the NFL record.

## Goals

1. **Daily report card per sport on the Model page** (owner clarification,
   2026-12-16: today only, not season-to-date). Covers today's Central slate;
   each hourly run settles newly finished games, so the grade fills in
   through the day and resets the next day:
   - picks won / picks final today, as a percentage, with a letter grade:
     **A ≥ 85%, B 70–84.99%, C 55–69.99%, D 40–54.99%, F < 40%** (owner's scale);
   - money result for today: profit per $100 staked at the all-in prices recorded;
   - how many of today's picks are still to play.
   Owner rule (2026-12-16): **every recommended bet counts on its own** --
   grade = bets won / bets graded; a game whose two picks split adds one win
   and one loss.
2. **Pick highlight in the game list.** A game with a model pick gets a green
   outline and a `PICK` badge (`PICK ×2` for two picks); once final, `PICK ✓`
   (all hit), `PICK ✗` (all missed) or `PARTIAL 1/2` (a split).
3. **In-app back arrow keeps the list position.** Returning from a game
   restores the list's scroll so the game just viewed is where it was. (The
   browser back button is out of scope; the owner does not use it.)
4. **NFL (and every league) gets a prediction for every game.** Any game
   starting within 24 h with no saved prediction is recorded on the next run;
   the existing 3 h refresh window keeps the last pre-kickoff read current.

## Non-goals

- Backfilling picks for games already missed: the prices at the time were
  not stored, so any reconstruction would not be the pick that was shown.
- Browser history / URL routing.
- Changing how picks are chosen.

## Decisions

- **What counts as a pick:** every bet `the_call` recommends -- the main pick
  and each "Also playable" -- from the latest stored read before kickoff.
  "Do not bet" games and longshots are excluded. (Revised by the owner from
  "main pick only".)
- **Grading** uses the existing `lookback.grade_bet` against the stored final
  score; a push/unresolvable bet is excluded from both numerator and
  denominator.
- **Money:** profit per contract is `1 - all_in_cost` if won, `-all_in_cost`
  if lost; reported as total profit / total cost × 100 ("+$X per $100").
- **Sample size:** the card shows the count beside the grade; no grade is
  shown until at least one pick is graded.
- **Static site:** `scripts/build_site.py` must emit the scorecard response and
  the per-game pick flag so the public site matches localhost.

## Approaches considered

- *Compute the scorecard on request from stored predictions (chosen).* No new
  table; always consistent with the record; cheap at hundreds of rows.
- *Store a daily scorecard snapshot table.* Gives history of the grade over
  time, but adds a write path and egress for little gain now.
- *Count every playable bet, not just the main pick.* Rejected: would not
  match the single highlighted pick per game.

## Left to the builder

Exact API shape, CSS, where the scroll offset is kept (App state is fine),
and test layout, following the repo's existing patterns.
