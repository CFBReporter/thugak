# Pick Scorecard, Pick Highlight, List Position, NFL Coverage — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Grade the model's main picks per sport on the Model page, mark picked games in the list, keep the list position on back, and stop missing NFL predictions.

**Architecture:** One new pure module, `src/thugsak/model/scorecard.py`, turns stored predictions (`the_call` + `bets` JSON + final score) into a main pick, a WON/LOST outcome, and a per-league scorecard. `report.scorecard()` serves it to `/api/model/scorecard` and `scripts/build_site.py`; `tools.list_games` attaches a `pick` to each game row. The record job gets a 24 h "first record" window. Front end: a `Scorecard` card in `ModelPage.tsx`, a pick outline/badge in `GameList.tsx`, scroll restore in `App.tsx`.

**Tech Stack:** Python 3.14, FastAPI, SQLite/Postgres via `store`, pytest; React + TypeScript + Vite.

**Spec:** `docs/superpowers/specs/2026-12-16-scorecard-picks-design.md`

## Global Constraints

- Grade scale (owner's): **A ≥ 85%, B 70–84.99%, C 55–69.99%, D 40–54.99%, F < 40%**.
- A "pick" is only the game's main pick: the stored bet named by `the_call` (`the_call` starts `"Bet {bet} at "`). "Do not bet…" / "No bet on the predicted outcome…" calls are not picks.
- One pick per game: from that game's prediction row with the latest `as_of` that has a non-null `the_call`.
- Money: profit = Σ(`1 - all_in_cost` if won else `-all_in_cost`); per $100 = profit / Σ`all_in_cost` × 100, rounded to 2 dp.
- Ungradable picks (`_resolved_yes` → None, or missing `all_in_cost` for money) are excluded from both numerator and denominator of the affected figure.
- Repo is public: never commit `.env`. Egress matters (Supabase free plan): select only the columns needed; never `SELECT *` on predictions in new code.
- Python tests: `python -m pytest -q` from repo root. Front end check: `npm run build --prefix web` (tsc + vite).

## Review Focus

1. A game with several prediction rows (hourly refreshes, two model versions) — must count once, using the latest `as_of`. Test in Task 2.
2. `the_call` naming a bet that is not in the stored `bets` list (old rows, edited text) — no pick, no crash. Test in Task 2.
3. A league with zero graded picks — scorecard returns `graded: 0`, `grade: null`, card shows "No graded picks yet". Test in Task 3.
4. Win rate exactly on a boundary (85.0, 70.0, 55.0, 40.0) and just under (84.99) — letter per the owner's scale. Test in Task 2.
5. Returning from a game after the slate refetched (date changed meanwhile is impossible from detail, but a league switch clears `picked`) — restore only when the same slate is shown; otherwise top. Covered in Task 5's manual check.

---

### Task 1: Record every game within 24 h that has no prediction (NFL fix)

**Files:**
- Modify: `src/thugsak/agents/jobs.py` (`games_to_record`, `_league` record step, add `FIRST_RECORD_HOURS = 24`)
- Modify: `src/thugsak/store.py` (add `games_with_predictions`)
- Test: `tests/test_jobs.py`

**Interfaces:**
- Produces: `store.games_with_predictions(conn, game_ids: list[str]) -> set[str]` — `SELECT DISTINCT game_id FROM predictions WHERE game_id IN (...)`; empty input → empty set.
- Produces: `jobs.games_to_record(conn, league: str, date: str, *, now: datetime | None = None) -> list[str]` — unchanged signature; now returns not-completed games with `now <= start <= now + RECORD_WINDOW_HOURS`, **plus** those with `now <= start <= now + FIRST_RECORD_HOURS` that have no stored prediction.

- [ ] **Step 1: Write the failing tests** in `tests/test_jobs.py`, reusing `_g` and the `db` fixture:

```python
def test_unrecorded_game_within_a_day_is_recorded_early(db):
    now = datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)
    with store.connect(db) as conn:
        store.upsert_game(conn, _g("sun", "2026-11-20T01:00:00+00:00", 0))   # 10 h out
        store.upsert_game(conn, _g("far", "2026-11-20T18:00:00+00:00", 0))   # 27 h out
        conn.commit()
        assert jobs.games_to_record(conn, L, "2026-11-19", now=now) == ["sun"]


def test_recorded_game_waits_for_the_refresh_window(db):
    now = datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc)
    with store.connect(db) as conn:
        store.upsert_game(conn, _g("sun", "2026-11-20T01:00:00+00:00", 0))
        store.save_prediction(conn, {"game_id": "sun", "league": L,
                                     "as_of": "2026-11-19T14:00:00+00:00",
                                     "model_version": "v1"})
        conn.commit()
        assert jobs.games_to_record(conn, L, "2026-11-19", now=now) == []
```

(If `save_prediction` requires more keys, copy the minimal dict from `tests/test_record.py::_pred`.)

- [ ] **Step 2: Run** `python -m pytest -q tests/test_jobs.py` — expect the two new tests to FAIL (`sun` missing from the first; second may pass already, that is fine).

- [ ] **Step 3: Implement** `store.games_with_predictions` and the widened `games_to_record`. In `_league`'s record step, build `todo` from `games_to_record` for both `date` and tomorrow (`nxt`, already computed in the scores step — compute it once before), de-duplicated, order preserved. Update the module docstring line 5 to say "games starting within RECORD_WINDOW_HOURS, and any unrecorded game within FIRST_RECORD_HOURS".

- [ ] **Step 4: Run** `python -m pytest -q tests/test_jobs.py` — all PASS, including the existing `test_record_window_picks_only_games_starting_soon` (its `later` game is 5.5 h out with no prediction, so **update that test's expectation to `["soon", "later"]`** and rename it `test_record_window_picks_games_starting_soon_or_unrecorded`).

- [ ] **Step 5: Commit** — `git commit -m "Record every game within a day that has no prediction yet"`

---

### Task 2: Main pick, pick grading, letter grade

**Files:**
- Create: `src/thugsak/model/scorecard.py`
- Test: `tests/test_scorecard.py`

**Interfaces:**
- Produces:
  - `main_pick(the_call: str | None, bets_json: str | list | None) -> dict | None` — the stored bet dict whose `bet` text satisfies `the_call.startswith(f"Bet {b['bet']} at ")`, only if that bet's `recommendation` is actionable (`BET`/`SMALL` constants from `analysis.verdict`); else None. Malformed JSON → None.
  - `grade_pick(pick: dict, home_team: str, away_team: str, home_score: int, away_score: int) -> str | None` — `"WON"`, `"LOST"`, or None; uses `lookback.Actual` + `lookback._resolved_yes` with `types.SimpleNamespace(kind=, side=, threshold=, subject_team=)` from the pick.
  - `letter(win_pct: float) -> str` — `win_pct` is 0–100; thresholds from Global Constraints.
  - `latest_per_game(rows: Iterable[Mapping]) -> list[Mapping]` — keeps the row with max `as_of` per `game_id`, among rows with non-null `the_call`.

- [ ] **Step 1: Write the failing tests** in `tests/test_scorecard.py`:

```python
BETS = [
    {"slot": "moneyline_home", "recommendation": "BET", "bet": "Memphis wins",
     "all_in_cost": 0.42, "kind": "game", "side": "yes", "threshold": None,
     "subject_team": "nba:MEM"},
    {"slot": "total", "recommendation": "NO", "bet": "Over 227.5",
     "all_in_cost": 0.51, "kind": "total", "side": "yes", "threshold": 227.5,
     "subject_team": None},
]

def test_main_pick_is_the_bet_the_call_names():
    assert main_pick("Bet Memphis wins at 0.41 (0.420 all-in) -- full stake.", json.dumps(BETS))["slot"] == "moneyline_home"

def test_no_bet_call_has_no_pick():
    assert main_pick("Do not bet this game. None of the five clears its bar.", json.dumps(BETS)) is None
    assert main_pick(None, json.dumps(BETS)) is None

def test_call_naming_a_missing_bet_has_no_pick():
    assert main_pick("Bet Denver wins at 0.55 (...)", json.dumps(BETS)) is None
    assert main_pick("Bet Memphis wins at 0.41", "not json") is None

def test_grade_pick_moneyline():
    p = BETS[0]
    assert grade_pick(p, "nba:MEM", "nba:DEN", 110, 100) == "WON"
    assert grade_pick(p, "nba:MEM", "nba:DEN", 100, 110) == "LOST"

@pytest.mark.parametrize("pct,grade", [(100, "A"), (85.0, "A"), (84.99, "B"), (70.0, "B"),
    (69.99, "C"), (55.0, "C"), (54.99, "D"), (40.0, "D"), (39.99, "F"), (0, "F")])
def test_letter_scale(pct, grade):
    assert letter(pct) == grade

def test_latest_row_per_game_wins():
    rows = [{"game_id": "g", "as_of": "2026-11-11T20:00", "the_call": "Bet A at 1"},
            {"game_id": "g", "as_of": "2026-11-11T22:00", "the_call": "Bet B at 1"},
            {"game_id": "g", "as_of": "2026-11-11T23:00", "the_call": None}]
    assert [r["the_call"] for r in latest_per_game(rows)] == ["Bet B at 1"]
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_scorecard.py` — FAIL (module missing).
- [ ] **Step 3: Implement** the four functions in `src/thugsak/model/scorecard.py`.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_scorecard.py` — PASS.
- [ ] **Step 5: Commit** — `git commit -m "Scorecard core: main pick, grading, letter grade"`

---

### Task 3: Scorecard endpoint and static file

**Files:**
- Modify: `src/thugsak/store.py` (add `pick_rows`)
- Modify: `src/thugsak/model/scorecard.py` (add `scorecard_conn`)
- Modify: `src/thugsak/model/report.py` (add `async scorecard`)
- Modify: `api/main.py` (route), `scripts/build_site.py` (write file)
- Test: `tests/test_scorecard.py`, `tests/test_build_site.py` (path check only if that file asserts the route list)

**Interfaces:**
- Consumes: Task 2's four functions.
- Produces:
  - `store.pick_rows(conn, league: str) -> list[Row]` — settled rows with `the_call LIKE 'Bet %'`, columns `game_id, as_of, slate_date, the_call, bets, home_team, away_team, actual_home, actual_away` only.
  - `scorecard_conn(conn, league: str, *, today: str) -> dict` returning
    `{"league", "graded", "won", "lost", "win_pct" (0–100, 1 dp, None if graded==0), "grade" (None if graded==0), "staked", "profit", "per_100" (None if nothing staked), "yesterday": {"date", "won", "lost"}}`. `yesterday.date` = `today` − 1 day; a pick's date is `slate_date or as_of[:10]`.
  - `report.scorecard(league: str, *, db=str(DB_PATH)) -> dict` — `today = localtime.today_local().isoformat()`.
  - `GET /api/model/scorecard?league=` → `report.scorecard`; static path `data/model-scorecard/<league>.json` (written per league in `build_site.build`, next to `model/accuracy`).

- [ ] **Step 1: Write the failing tests** (in `tests/test_scorecard.py`, using a temp SQLite DB like `tests/test_record.py`: `_game`, `save_prediction`, `record_bets`, `settle_predictions`):
  - `test_scorecard_counts_one_pick_per_game_and_money`: two games; game 1 has two prediction rows (older call names a losing bet, newer names the winning BET at `all_in_cost` 0.42); game 2 a losing pick at 0.60. Expect `graded == 2, won == 1, win_pct == 50.0, grade == "D", staked == 1.02, profit == round(0.58 - 0.60, 4), per_100 == round(-0.02 / 1.02 * 100, 2)`.
  - `test_scorecard_empty_league`: no predictions → `graded == 0, grade is None, win_pct is None, per_100 is None`.
  - `test_yesterday_counts_only_yesterdays_picks`: pass `today="2026-11-12"`, picks on 11-11 (won) and 11-10 (lost) → `yesterday == {"date": "2026-11-11", "won": 1, "lost": 0}`.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_scorecard.py` — new tests FAIL.
- [ ] **Step 3: Implement** `pick_rows`, `scorecard_conn`, `report.scorecard`, the API route (mirror `model_accuracy` at `api/main.py:210`), and the `build_site` write.
- [ ] **Step 4: Run** `python -m pytest -q` — whole suite PASS.
- [ ] **Step 5: Commit** — `git commit -m "Pick scorecard per league: API and static site"`

---

### Task 4: Scorecard card and pick highlight in the UI

**Files:**
- Modify: `src/thugsak/mcp/tools.py` (`list_games` row: add `pick`)
- Modify: `src/thugsak/store.py` (add `latest_calls`)
- Modify: `web/src/types.ts`, `web/src/api.ts`, `web/src/components/ModelPage.tsx`, `web/src/components/GameList.tsx`, `web/src/styles.css`
- Test: `tests/test_scorecard.py`

**Interfaces:**
- Consumes: `main_pick`, `grade_pick`, `latest_per_game` (Task 2); `/api/model/scorecard` (Task 3).
- Produces:
  - `store.latest_calls(conn, game_ids: list[str]) -> list[Row]` — columns `game_id, as_of, the_call, bets` for those ids with non-null `the_call`.
  - Each `list_games` row gains `"pick": {"bet": str, "outcome": "WON" | "LOST" | None} | None` (outcome only when the game is completed and has a score).
  - TS: `GameRow.pick?: { bet: string; outcome: 'WON' | 'LOST' | null } | null`; `interface Scorecard` matching Task 3's dict; `api.modelScorecard(league, signal)` → `get<Scorecard>('model/scorecard', { league }, signal)`.

- [ ] **Step 1: Write the failing test** `test_list_games_marks_the_pick` — store a game with a recorded BET call, call `tools.list_games(L, date, prices="none", db=db)` (use whichever `prices` value skips Kalshi; check `list_games`), assert the row's `pick == {"bet": "Memphis wins", "outcome": None}`; settle the game with Memphis winning and assert `outcome == "WON"`; a game with a "Do not bet" call has `pick is None`.
- [ ] **Step 2: Run** it — FAIL.
- [ ] **Step 3: Implement** `latest_calls` and the `pick` field (one query per slate, not per game).
- [ ] **Step 4: Run** `python -m pytest -q` — PASS.
- [ ] **Step 5: Front end.**
  - `ModelPage.tsx`: new `Scorecard` card placed **first**, above `HowItWorks`. Title `"{LEAGUE} pick scorecard"`. Body: large grade letter; "Picks won {won} of {graded} ({win_pct}%)"; "Money {+$X.XX / −$X.XX} per $100 staked"; "Yesterday {won}-{lost}" (or "No picks yesterday"). When `graded == 0`: "No graded picks yet." Grade letter colour: A/B `--yes-hot`, C `--warn`, D/F `--no-hot`.
  - `GameList.tsx` `Row`: when `game.pick`, add class `picked` to the `.game` button and a badge — `PICK` (`badge bet`), `PICK ✓` (`badge hit`), `PICK ✗` (`badge miss`) — with `title={`Model pick: ${game.pick.bet}`}`.
  - `styles.css`: `.game.picked { border-color: var(--yes-line); box-shadow: inset 0 0 0 1px var(--yes-line); background: var(--yes-tint); }` and the hover keeps the green border.
- [ ] **Step 6: Run** `npm run build --prefix web` — exit 0, no TS errors.
- [ ] **Step 7: Commit** — `git commit -m "Show the pick scorecard and mark picked games in the list"`

---

### Task 5: Back arrow returns to the same place in the list

**Files:**
- Modify: `web/src/App.tsx`

**Interfaces:**
- Consumes: nothing new.
- Produces: `App` keeps `listScroll = useRef<{ key: string; y: number } | null>(null)`, where `key = `${league}|${activeDate}``.

- [ ] **Step 1: Implement.** Wrap `onPick` so it stores `{ key, y: window.scrollY }` then `setPicked(g)` and `window.scrollTo(0, 0)`. A `useLayoutEffect` on `[picked, slate]`: when `picked` is null, `slate` is loaded and `listScroll.current?.key` equals the current key, `window.scrollTo(0, y)` and clear the ref. League/date changes leave the key mismatched, so those open at the top.
- [ ] **Step 2: Run** `npm run build --prefix web` — exit 0.
- [ ] **Step 3: Manual check** (use the `run` skill or `npm run dev --prefix web` with the API up): scroll a long NCAAMB slate, open a game near the bottom, press the in-app back arrow — the same game is on screen. Switch league from a game view — new slate opens at the top.
- [ ] **Step 4: Commit** — `git commit -m "Back arrow returns to the game's place in the list"`

---

### Finish

- [ ] `python -m pytest -q` and `npm run build --prefix web` both pass.
- [ ] Push `feat/scorecard-picks`, open a PR to `main` describing the NFL cause (dropped cron runs × 3 h window) and the four changes. Do not merge without the owner's go-ahead.
