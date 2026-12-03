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
                  'rental_van_one_way', 'own_vehicle', 'shared')),
  cost_item     text not null,
  vendor        text not null,
  -- Three decimals because gas is published to a tenth of a cent a gallon.
  price         numeric(10,3) not null check (price > 0 and price < 100000),
  currency      char(3) not null default 'USD',
  travelers     integer not null check (travelers >= 1),
  source        text not null,
  source_url    text not null check (source_url like 'https://%'),
  details       jsonb not null default '{}'::jsonb
);

create index price_observations_option_time
  on public.price_observations (trip_option, collected_at desc);

-- Private notes about each run: what each source did, and why. These are
-- kept here and not in the run's log, because the log of a public repository
-- is public and even "prices appeared today" says something about the trip.
create table public.run_notes (
  id           bigint generated always as identity primary key,
  noted_at     timestamptz not null default now(),
  run_id       text not null,
  source       text not null,
  status       text not null check (status in ('ok', 'no data', 'fault')),
  prices_read  integer not null check (prices_read >= 0),
  reason       text not null default ''
);

-- Locked by default: nobody can read or write without the secret key.
alter table public.price_observations enable row level security;
alter table public.run_notes enable row level security;

-- The daily job may add rows and read them, and nothing else. Supabase gives
-- its built-in roles wide rights on new tables, so those are taken away first.
revoke all on public.price_observations, public.run_notes from anon, authenticated, service_role;
grant usage on schema public to service_role;
grant select, insert on public.price_observations, public.run_notes to service_role;

-- Append-only, enforced by the database itself. Even the database owner gets
-- an error on a change or a delete, so a mistake cannot rewrite the history.
create function public.refuse_changes() returns trigger
language plpgsql
set search_path = ''
as $$
begin
  raise exception 'The % table is append-only: rows cannot be changed or removed.', tg_table_name;
end;
$$;
revoke all on function public.refuse_changes() from public, anon, authenticated, service_role;

create trigger price_observations_no_change
  before update or delete on public.price_observations
  for each row execute function public.refuse_changes();
create trigger price_observations_no_truncate
  before truncate on public.price_observations
  for each statement execute function public.refuse_changes();
create trigger run_notes_no_change
  before update or delete on public.run_notes
  for each row execute function public.refuse_changes();
create trigger run_notes_no_truncate
  before truncate on public.run_notes
  for each statement execute function public.refuse_changes();
