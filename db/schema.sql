-- fareboard price history.
-- Run this once in the Supabase SQL editor when setting up your own copy.
--
-- One row per price the tracker reads. Rows are only ever added,
-- never changed or removed, so the history can be trusted.
create table public.price_observations (
  id            bigint generated always as identity primary key,
  collected_at  timestamptz not null default now(),
  run_id        text not null,
  trip_option   text not null check (trip_option in (
                  'fly', 'auto_train', 'rental_van_round_trip',
                  'rental_van_one_way', 'own_vehicle')),
  cost_item     text not null,
  vendor        text not null,
  price         numeric(10,2) not null check (price > 0 and price < 100000),
  currency      char(3) not null default 'USD',
  travelers     integer not null check (travelers >= 1),
  source        text not null,
  source_url    text not null check (source_url like 'https://%'),
  details       jsonb not null default '{}'::jsonb
);

create index price_observations_option_time
  on public.price_observations (trip_option, collected_at desc);

-- Locked by default: nobody can read or write without the secret key.
alter table public.price_observations enable row level security;

-- The daily job may add rows and read them. It cannot edit or delete.
grant usage on schema public to service_role;
grant select, insert on public.price_observations to service_role;
