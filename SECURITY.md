# Security

fareboard is built to be copied and run by other people, so these rules apply
to every change.

## Rules

- **No secrets in code.** API keys, passwords and phone numbers live only in a
  secret store (for example GitHub Actions secrets). A secret scan runs on
  every change.
- **No personal information.** No names, reservation or loyalty numbers, home
  addresses or phone numbers in the code, the data or the published page.
- **Real trip settings stay private.** `config/trip.yaml` is ignored by git.
  The repository only ever contains the made-up `config/trip.example.yaml`.
- **Web content is data, not instructions.** Text read from vendor sites or
  news cannot direct the program. Every price passes a format and range check
  before it is stored.
- **Least access.** Each key can do one job. Checks run with read-only access.
- **Outside contributions cannot reach secrets.** Pull requests from forks run
  without any key.
- **Dependencies are pinned** to exact versions.

- **Public logs say nothing.** Run logs on a public repository are public,
  so the daily run prints the same fixed line every day. What happened is
  saved privately in the database.
- **Nothing that holds a key runs on a pull request.** Only the tests and the
  secret scan do, and they have no keys.
- **The price history is append-only, enforced by the database.** Rows can be
  added and read. A change, a delete or a truncate is refused for everyone.
- **No scraping.** Prices come from a licensed feed, or are read by a person
  where a site's terms bar automated reading.

AI coding tools working in this repository follow the same rules, written out
in [CLAUDE.md](CLAUDE.md).

## Security gates

Every build phase ends with a gate before the next begins: a secret scan of
the full history, a sweep for personal information, and an attack by a
reviewer that did not write the code.

### Phase 1 gate

The independent reviewer wrote 21 working proofs of weaknesses. All 21 were
fixed, and each fix has a test that fails if the weakness returns. The main
ones:

| Weakness found | Fix |
| --- | --- |
| The public run log changed wording on the travel day and when prices first appeared, which dated the trip | The log prints one fixed line; details go to a private table |
| A live check ran on pull requests with the keys, so unreviewed code could read them | The live check is started by hand and only runs merged code |
| "Append-only" was a convention in the code | The database refuses changes, deletes and truncates |
| A hotel tracked by name could be swapped for a cheaper neighbour | Strict name matching; two matches means no price |
| Several faults escaped as crashes, and a crash discarded prices already read | Every fault ends in a fixed line; each source is saved as it is read |
| Side figures from the feed were stored with no range check | Out-of-range and non-finite numbers are dropped |
| Markup and odd links from the feed could be stored | Refused when stored; the page must still escape everything |
| Text from a feed or a file could start a new log command | Cleaned before printing |
| The database key followed redirects to another host | Redirects are refused |

Left for the owner, because they are account settings or one-way decisions:
protecting the main branch, putting the keys behind a GitHub Environment,
hiding the commit email, and hash-locking dependencies.

## Reporting a problem

Please open a private report through GitHub: **Security** tab, then
**Report a vulnerability**. Do not post keys or personal details in a public
issue.
