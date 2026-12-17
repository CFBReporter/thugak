-- The model's recommended picks (main + also playable), stored small, for the pick scorecard and the
-- game list's highlight. Reading the whole `bets` JSON (~1.6 KB a row) for
-- every picked game on every hourly site build would grow all season on a
-- plan whose limit is egress. Filled by record_bets; older rows are
-- backfilled once by store._backfill_picks.
ALTER TABLE predictions ADD COLUMN IF NOT EXISTS pick TEXT;
