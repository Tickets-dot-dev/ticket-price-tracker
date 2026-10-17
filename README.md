# Ticket price tracker

Track the cheapest **all-in** ticket price for one event across Ticketmaster, StubHub, SeatGeek, Vivid Seats, TickPick, Gametime, Viagogo and the other marketplaces the [Tickets.dev API](https://tickets.dev/docs) finds, and chart it over time.

Give it any marketplace event URL. It finds the same event on every other marketplace, captures them all on a schedule that speeds up as the show gets closer, stores every capture, and writes a chart: one line per marketplace, with the data as a table underneath.

```text
$ export TICKETS_DEV_KEY=tk_test_sandbox
$ python tracker.py "https://www.stubhub.com/the-eagles-las-vegas-tickets-12-11-2026/event/161551904" --estimate
Tracking The Eagles at Sphere at The Venetian Resort, 2026-12-11T20:30:00-08:00, on 7 marketplaces
326 runs x 7 marketplaces = up to 2282 credits until 2026-12-12 04:30 UTC

$ python tracker.py --once
2026-10-16 16:24 UTC: capturing 7 marketplaces
  ticketmaster: 4 listings, get-in 303.08, median 494.64
  vividseats: 4 listings, get-in 406.22, median 523.87
  stubhub: 4 listings, get-in 434.76, median 441.19
  seatgeek: 4 listings, get-in 402, median 418
  tickpick: 4 listings, get-in 414, median 415.5
  gametime: 4 listings, get-in 410, median 495.5
  viagogo: 4 listings, get-in 409.97, median 416.04
  7 succeeded, 0 failed. Chart: site/index.html
```

That's real output on 2026-10-16. The event lookup is live. The sandbox key returns fixed sample listings for every marketplace and is never billed. "Get-in" is the lowest all-in price per ticket on that marketplace at that moment.

## Run it

Python 3 with `requests`. Tested on Python 3.14.

```bash
pip install -r requirements.txt
export TICKETS_DEV_KEY=tk_test_sandbox      # free sample data; use your tk_live_ key for real prices

python tracker.py "<any marketplace event URL>" --estimate   # what the full schedule will cost
python tracker.py --once                    # one run now
python tracker.py                           # keep running until the event starts
python tracker.py --serve 8080              # the same, and serve the chart on http://localhost:8080
```

The event can be a marketplace URL or a search such as `"eagles sphere"`. It's looked up once (never billed) and remembered in `event.json`, so later runs can leave it out. Pass a different one to switch events. Each event's history is kept separately.

## Schedule

| Time until the show | Runs every |
|---|---|
| more than 7 days | 12 hours |
| 1 to 7 days | 1 hour |
| last day | 15 minutes |

Captures stop when the event starts. `--once` refuses to capture an event that has already started.

## What it costs

Each run is one capture per marketplace. Tracking the Eagles show above from 2026-10-16 until it starts is up to 2,282 captures: US$114.10 on Starter (US$0.050 each), or US$11.41 at High Volume (US$0.005 each). Prices as listed on [tickets.dev/pricing](https://tickets.dev/pricing) on 2026-10-16. Run `--estimate` for your event before you start: it counts what the rest of the schedule will use. To spend less, track fewer marketplaces or start closer to the show.

## Reliability

- **Up to 4 captures run at once,** because plans cap concurrent captures.
- **Retries are deliberate.** It retries only errors the API marks `retryable` (such as 429), waiting as long as `Retry-After` asks, up to 3 attempts. Anything else, such as an invalid key or an unsupported URL, fails at once.
- **One marketplace failing doesn't stop the others.** It's reported in the run's output.
- **No listings means no price.** A capture with no listings is stored, but it isn't plotted as a $0 price.

## Storage and deploying

- **Locally:** captures go to `prices.db` (SQLite).
- **Postgres:** set `DATABASE_URL` and `pip install "psycopg[binary]"`. Every capture keeps the full API response, so you can work out more than the get-in price later.
- **Fly.io:** `fly.toml` and `Dockerfile` run it as one always-on machine (`tracker.py --serve 8080`).
  1. Change `app` in `fly.toml` to your own name.
  2. Set `TRACK_EVENT` to your event.
  3. Then:

```bash
fly secrets set TICKETS_DEV_KEY=tk_live_... DATABASE_URL=postgres://...
fly deploy
```

## Deploy on Railway

`railway.json` runs it as one always-on service (`tracker.py --serve` on Railway's `$PORT`), using the Dockerfile. Add a Postgres database to the project, then set these variables:

| Variable | Value |
|---|---|
| `TICKETS_DEV_KEY` | `tk_test_sandbox` to try it, then your `tk_live_` key |
| `TRACK_EVENT` | Any marketplace event URL, or a search such as `eagles sphere` |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}`, so captures survive redeploys |

Generate a domain for the service to see the chart.

## Tests

```bash
python test_tracker.py
```

These run offline, with no key: retries on 429 with `Retry-After`, giving up after 3 retryable failures, failing fast on other errors, and keeping two events apart in one database.

## More

- [API docs](https://tickets.dev/docs): every field in a capture, including the full listing data saved with each run
- [How to track ticket prices](https://tickets.dev/guides/track-ticket-prices): the guide this example goes with
- Marketplace APIs: [Ticketmaster](https://tickets.dev/ticketmaster-api) · [StubHub](https://tickets.dev/stubhub-api) · [SeatGeek](https://tickets.dev/seatgeek-api) · [Vivid Seats](https://tickets.dev/vivid-seats-api) · [TickPick](https://tickets.dev/tickpick-api) · [Gametime](https://tickets.dev/gametime-api) · [Viagogo](https://tickets.dev/viagogo-api)
- Companion examples: [ticket price alerts](https://github.com/Tickets-dot-dev/ticket-price-alerts) and [ticket price comparison](https://github.com/Tickets-dot-dev/ticket-price-comparison-app)
