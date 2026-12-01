-- Allow 'shared' as a trip option.
--
-- A published figure that several travel options use, such as a port's daily
-- parking rate, a weekly gas price or the federal meal allowance, is filed
-- once under 'shared' instead of under one option that happens to use it.
--
-- This only widens the list of allowed values. No row is changed, and the
-- append-only triggers are untouched. Run it once in the Supabase SQL editor
-- on a copy set up before this change; db/schema.sql already includes it.
alter table public.price_observations
  drop constraint price_observations_trip_option_check;
alter table public.price_observations
  add constraint price_observations_trip_option_check check (trip_option in (
    'fly', 'auto_train', 'rental_van_round_trip',
    'rental_van_one_way', 'own_vehicle', 'shared'));
