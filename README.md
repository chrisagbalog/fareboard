# fareboard

Tracks the cheapest door-to-door way to get to a trip, with daily prices and a
buy-or-wait call.

Getting a group to a cruise port, a wedding or a reunion usually has several
realistic options: fly, drive your own car, rent a van, take a train. Each one
has a different mix of fares, fees and hidden costs, and each is priced on its
own schedule. fareboard adds every option up as one full total, tracks how that
total moves over time, and says when to book.

> **Status: early build.** Flight and hotel prices are read and saved to the
> price history on a daily schedule. Train and rental prices are read by a
> person and saved by hand. The cost model and the page are not built yet.
> See the build plan below.

## How it works

1. **Collectors** fetch today's prices, one small script per source.
2. **Storage** saves each price with its date and source link.
3. **Cost model** turns prices and assumptions into one total per option.
4. **Analyst** reads the history and writes a Buy now, Buy soon or Wait call.
5. **Publisher** writes one data file that a web page reads.
6. **Scheduler** runs all of this daily on GitHub Actions.

Most of this is ordinary code. A language model is used only for the written
call, and it may only cite numbers that are already in the data.

## Rules the project follows

- **Real data only.** Every price is a live quote from a named vendor or a
  figure from a published source, shown with its link and the time it was
  collected. If a source cannot be read, the page says so and shows the last
  real value with its date. Nothing is estimated or filled in.
- **Name the vendor.** Every recommendation lists where the price was found.
- **Best deal within each option first,** then compare options.

## Why some prices are read by a person

Flight and hotel prices come through a licensed price feed and update every
day. Train and rental prices do not. The companies that sell them say in
their website terms that programs may not read their sites: Amtrak bars any
robot or other device from retrieving its site, and the large rental
companies bar scraping. fareboard respects that. It has no scraper for those
sites and will not get one.

For those prices, a person looks them up about once a week and saves them
with one command. The price still has to be real, from a named vendor, with a
link, and it is stored with the day it was read:

```bash
PYTHONPATH=src python -m fareboard.add_price --config config/trip.yaml \
    --option rental_van_round_trip --item rental_total --vendor "Example Rentals" \
    --price 812.40 --source-url https://rentals.example/quote --vehicle-size 12_passenger
```

Use `--file prices.json` to save several at once, and `--check-only` to test
them without saving. The page will show these prices with the date they were
last read, and say plainly that they are checked by hand.

If you run fareboard for your own trip, check the terms of any site before
you read prices from it, by hand or otherwise.

## Run it for your own trip

You bring your own trip, your own keys and your own running costs.

```bash
git clone https://github.com/chrisagbalog/fareboard.git
cd fareboard
pip install -r requirements-dev.txt
cp config/trip.example.yaml config/trip.yaml   # then edit it
python -m pytest -q
```

You will also need a free [SerpApi](https://serpapi.com) key for flight and
hotel prices and a [Supabase](https://supabase.com) project for the price
history. Create the table by running [`db/schema.sql`](db/schema.sql) in the
Supabase SQL editor, then save `SERPAPI_API_KEY`, `SUPABASE_URL` and
`SUPABASE_SECRET_KEY` as GitHub Actions secrets. Never put a key in a file.

To collect prices every day, paste the full text of your `config/trip.yaml`
into one more GitHub Actions secret named `TRIP_SETTINGS`. The
[daily run](.github/workflows/daily.yml) reads your trip from that secret, so
your route and dates stay out of the repository and out of the public run
log. The log says the same line every day; what each source did is saved in
the `run_notes` table in your database. Until the secret exists the daily run
does nothing and spends nothing.

To try a run on your own machine:

```bash
PYTHONPATH=src python -m fareboard.collect --config config/trip.yaml
```

`config/trip.yaml` is ignored by git, so your real dates and home city are
never uploaded. The example file describes a made-up trip.

## Build plan

| Phase | What | Status |
| --- | --- | --- |
| 0 | Prove each data source works | In progress |
| 1 | Collect and store prices daily | In progress |
| 2 | Cost model | Not started |
| 3 | The page | Not started |
| 4 | Analyst and alerts | Not started |
| 5 | Thirty days unattended | Not started |

Every phase ends with a security gate: a secret scan of the full history, a
sweep for personal information, and an attack by a separate reviewer that did
not write the code.

## Security

See [SECURITY.md](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE).
