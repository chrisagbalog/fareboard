-- Keep a price to a tenth of a cent.
--
-- Gas prices are published to a tenth of a cent a gallon. The price column
-- kept two decimals, so a published figure was rounded to the cent when it
-- was saved. Three decimals keep it as published.
--
-- This only widens the column. No stored price changes value, no row is
-- removed, and the append-only triggers are untouched. Run it once in the
-- Supabase SQL editor on a copy set up before this change; db/schema.sql
-- already includes it.
alter table public.price_observations
  alter column price type numeric(10,3);
