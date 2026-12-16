# CLAUDE.md

## Project overview

`forever-ah-pipeline` is an end-to-end data and ML pipeline built on auction house data from WoW: Forever (EU region, ruleset 2 / Normal). It tracks the Alliance (111) and Horde (114) auction houses. The initial focus is herbalism and alchemy items; other professions will follow.

Planned features, in order:
1. Detection of market trends and imbalances (e.g. shortage or surplus of an item), with alerts sent to Discord. Snapshots update about once per hour, so the app detects trends and unusual price or supply levels, not short-lived bargains.
2. Price forecasting with uncertainty intervals (when to buy).
3. Crafting profitability advisor (whether a craft is worth it after auction house fees).

Current status: Stage 1 (data collection). Conditional snapshot fetching, the YAML collection config and scheduled collection are in place; storage, validation and error handling are in progress. Check the repository before assuming a module or config is present.

## Architecture and stack

- Python, managed with uv; package code in `src/forever_ah_pipeline/`.
- Collection: GitHub Actions workflow at minutes 15 and 45 of every hour (UTC) and on demand. Actions are pinned to full commit SHAs.
- Google Cloud access from GitHub Actions: Workload Identity Federation, limited to this repository and the `main` branch; no service account keys. The service account `snapshot-collector` has access to the raw snapshot bucket only.
- Raw snapshots: gzip-compressed JSON in the Google Cloud Storage bucket `forever-ah-pipeline-raw-hi` (`us-central1`, soft delete disabled, lifecycle rule deletes objects after 29 days). Bucket config lives in `infra/`. Object path: `raw/endpoint={endpoint}/house={house_id}/date={YYYY-MM-DD}/{YYYYMMDDTHHMMSSZ}.json.gz`, with date and time taken from `Last-Modified` in UTC.
- Collection state: `state/last_modified.json` in the bucket, mapping `{house_id}/{endpoint}` to the last `Last-Modified` header.
- Aggregates: BigQuery in `us-central1`, one row per snapshot, house and item, in a table partitioned by snapshot date with 30-day partition expiration (planned).
- Later stages: MLflow, FastAPI, Docker, Google Cloud Run, CI/CD in GitHub Actions, data drift monitoring with explicit retraining criteria.
- All Google Cloud resources stay in `us-central1`, except the workload identity pool, which exists only in `global`.

## Repository structure

- `src/forever_ah_pipeline/api_client.py`: OAuth token, required environment variables, HTTP session with retries (`create_session`), generic GET helper.
- `src/forever_ah_pipeline/collect.py`: conditional fetching of auction snapshots (`fetch_snapshot`, `fetch_all_snapshots`).
- `src/forever_ah_pipeline/config.py`: `CollectionConfig` and `load_config`; API base URL and namespace are derived from the region.
- `src/forever_ah_pipeline/storage.py`: raw snapshot and collection state I/O in the bucket (`load_state`, `save_state`, `save_snapshot`).
- `config/collection.yaml`: region, ruleset, auction houses, endpoints to collect and bucket name.
- `scripts/`: one script per task (exploration, checks, reference tables).
- `.github/workflows/collect.yml`: scheduled and manual collection (`scripts/run_collection.py`).
- `infra/`: Google Cloud infrastructure as code (`create_bucket.sh`, `lifecycle.json`, `create_github_wif.sh`).
- `data/`: local data, gitignored. Never commit API data.

## Data source

- Blizzard Battle.net Game Data API, OAuth 2.0 client credentials flow (`https://oauth.battle.net/token`).
- Base URL `https://eu.api.blizzard.com`, namespace `dynamic-forever-eu` for auctions and `static-forever-eu` for item data.
- WoW: Forever uses rulesets instead of realms: `/data/wow/ruleset/{id}/auctions/` (trailing slash required for the index), `/data/wow/ruleset/{id}/auctions/{house_id}` (non-stackable items, `buyout` per auction) and `.../commodities` (stackable goods such as herbs, `unit_price` per unit). Prices are in copper.
- Item search: `/data/wow/search/item` with `item_class.id` and `item_subclass.id` filters (herbs: 7 and 9).
- The Forever endpoints are undocumented and may change without notice. Validate response structure instead of assuming it; index entries have been observed with missing fields.
- Snapshots update roughly once per hour, at irregular times. Use `If-Modified-Since` with the last `Last-Modified` value per house and endpoint; a 304 response means no new data.

## Constraints (Blizzard API Terms of Use)

- Data obtained from the API must not be stored for longer than 30 days. Any storage layer needs automatic expiry or deletion.
- Do not commit API data to the repository.
- Do not use Blizzard trademarks (e.g. "WoW", "Warcraft", "Blizzard") in project, package, bucket or app names.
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
- Run a script: `uv run scripts/<name>.py`
- Check conditional fetching end to end: `uv run scripts/check_conditional_fetch.py`
- Run tests: `uv run pytest`
- Environment: Windows, PowerShell. Use PowerShell syntax in suggested commands; `infra/*.sh` scripts run in Git Bash or Cloud Shell.

## Code conventions

- Python with type hints on function signatures; Pyright type checking in `basic` mode (configured in `pyproject.toml`).
- Logic lives in functions in the package; `if __name__ == "__main__":` blocks only wire functions together.
- Configuration (choices that may change) goes in `config/collection.yaml`; constants that describe external systems (e.g. the OAuth token URL) stay in code.
- Fail fast on missing configuration or environment variables, with a clear error message that never includes secret values.
- Read YAML with `yaml.safe_load` only.
- Compare with `None` using `is` / `is not`.
- Use timeouts on all HTTP requests and fail loudly on HTTP errors (`raise_for_status()`).
- Store timestamps in UTC.
- Prefer clear, descriptive names and small functions over clever one-liners.
- Code, comments, commit messages and docs are written in English.

## Workflow

- Work is tracked in GitHub Issues, grouped into milestones by project stage.
- Every change goes through its own branch and a pull request; a pull request that completes an issue references it (`Closes #N`). Nothing is committed directly to `main`.
- Commits are small, focused and describe one logical change.
- PR descriptions follow .github/pull_request_template.md; the Testing section lists only checks the maintainer actually ran.

## Working with Claude
 
- The maintainer designs every component: decisions, interfaces (function names, parameters, return types) and data flow. Before implementing anything non-trivial, discuss the approach first and outline options with their trade-offs; do not make design decisions on the maintainer's behalf.
- Core data logic (pandas transformations, aggregations, SQL) is written by the maintainer. For these parts, review code, point out bugs and risks, and provide skeletons with gaps when asked; write full implementations only when explicitly asked.
- Supporting code (error handling, logging, validation, configuration, CI workflows, Dockerfiles, infrastructure config) can be implemented in full, following the maintainer's design, with a short note on any non-obvious parts.
- Code you write is reviewed by the maintainer before it is committed. Keep it easy to review: small changes, clear names, no unrequested extras.
- Keep changes small and reviewable. Do not refactor or reformat unrelated code unprompted.
- When suggesting a change, explain the reasoning behind it, not only the change itself.
- Ask clarifying questions instead of making assumptions about requirements or data.
 