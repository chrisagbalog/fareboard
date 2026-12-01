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

AI coding tools working in this repository follow the same rules, written out
in [CLAUDE.md](CLAUDE.md).

## Reporting a problem

Please open a private report through GitHub: **Security** tab, then
**Report a vulnerability**. Do not post keys or personal details in a public
issue.
