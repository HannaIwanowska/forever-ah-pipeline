# CLAUDE.md

## Project overview

`forever-ah-pipeline` is an end-to-end data and ML pipeline built on auction house data from WoW: Forever (EU region, ruleset 2 / Normal, Alliance; Horde may be added later). The initial focus is herbalism and alchemy items; other professions will follow.

Planned features, in order:
1. Detection of price anomalies and buying opportunities, with alerts sent to Discord.
2. Price forecasting with uncertainty intervals (when to buy).
3. Crafting profitability advisor (whether a craft is worth it after auction house fees).

Planned stack: Python, Postgres, MLflow, FastAPI, Docker, GitHub Actions (scheduled ingestion and CI/CD), Google Cloud Run. Data drift monitoring with explicit retraining criteria is part of the scope.

Current status: API access and auction house discovery. Not all planned components exist yet; check the repository before assuming a module or config is present.

## Data source

- Blizzard Battle.net Game Data API, OAuth 2.0 client credentials flow (`https://oauth.battle.net/token`).
- Base URL `https://eu.api.blizzard.com`, namespace `dynamic-forever-eu` (static data: `static-forever-eu`).
- WoW: Forever uses rulesets instead of realms: `/data/wow/ruleset/{id}/auctions/` (trailing slash required for the index), `/data/wow/ruleset/{id}/auctions/{house_id}` and `.../commodities`.
- The Forever endpoints are undocumented and may change without notice. Validate response structure instead of assuming it; index entries have been observed with missing fields.
- Snapshots update roughly once per hour. Use `If-Modified-Since` where possible and stay well below the rate limit.

## Constraints (Blizzard API Terms of Use)

- Data obtained from the API must not be stored for longer than 30 days. Any storage layer needs automatic expiry or deletion.
- Do not commit API data to the repository.
- Do not use Blizzard trademarks (e.g. "WoW", "Warcraft", "Blizzard") in project, package or app names.
- Credit Blizzard as the data source and do not imply any affiliation.

## Dependencies
- Prefer stable, well-established and widely used libraries over custom implementations, especially for security-sensitive parts: authentication and OAuth, cryptography, secrets handling.
- Ask before adding a new dependency, and explain why it is needed and why that library was chosen.

## Secrets

- Credentials live in `.env` (`CLIENT_ID`, `CLIENT_SECRET`), which is gitignored. `.env.example` lists the required variables without values.
- Never read, print, log or echo secrets or access tokens, and never include them in code, tests, commit messages or output.
- Access to `.env` is blocked in `.claude/settings.json`. Do not try to work around it; if a task seems to require the values, stop and ask.

## Commands

- Install or sync dependencies: `uv sync`
- Add a dependency: `uv add <package>`
- Run the main script: `uv run main.py`
- Environment: Windows, PowerShell. Use PowerShell syntax in suggested commands.

## Code conventions

- Python with type hints on function signatures; Pyright type checking in `basic` mode (configured in `pyproject.toml`).
- Use timeouts on all HTTP requests and fail loudly on HTTP errors (`raise_for_status()`).
- Prefer clear, descriptive names and small functions over clever one-liners.
- Code, comments, commit messages and docs are written in English.

## Workflow

- Work is tracked in GitHub Issues, grouped into milestones by project stage.
- One branch and one pull request per issue; small, focused commits with descriptive messages.

## Working with Claude

- Before implementing anything non-trivial, discuss the approach first and outline options with their trade-offs.
- Core pipeline, data and modeling logic is implemented by the maintainer. For these parts, review code, point out bugs and risks, suggest structure or provide skeletons, and write full implementations only when explicitly asked.
- Configuration and boilerplate (CI workflows, Dockerfiles, infrastructure config) can be drafted in full, with a short note on any non-obvious parts.
- Keep changes small and reviewable. Do not refactor or reformat unrelated code unprompted.
- When suggesting a change, explain the reasoning behind it, not only the change itself.
- Ask clarifying questions instead of making assumptions about requirements or data.