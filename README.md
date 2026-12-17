# Forever Auction House: price analysis and forecasting

An end-to-end data and machine learning pipeline for auction house prices in WoW: Forever (EU). It collects hourly snapshots of the auction house from the Battle.net Game Data API and stores them in Google Cloud. The next stages turn them into price aggregates, anomaly detection and price forecasts for crafting materials.

**Status:** in development. Automated collection runs in production; aggregation and modelling are next (see [Roadmap](#roadmap)).

## Architecture

```mermaid
flowchart LR
    sched["GitHub Actions<br/>scheduled run"] --> collector["Collector<br/>scripts/run_collection.py"]
    api["Battle.net<br/>Game Data API"] --> collector
    collector --> raw[("Cloud Storage<br/>raw snapshots")]
    raw -.-> bq[("BigQuery<br/>price aggregates")]
    bq -.-> model["Models<br/>anomalies, forecasts"]
    model -.-> serving["Serving"]
```

Solid lines are implemented; dashed lines are planned.

The pipeline follows an ELT approach: raw API responses are stored unchanged, and all transformations run separately on top of them. A bug in the transformation logic can be fixed and re-run without losing data.

## Data source

- **API:** Battle.net Game Data API, auction house endpoints for the Forever ruleset (namespace `dynamic-forever-eu`).
- **Scope:** one Alliance and one Horde auction house, each with two endpoints: `auctions` (item auctions) and `commodities` (stackable goods such as herbs). Prices are in copper.
- **Refresh rate:** the API publishes a new snapshot roughly once an hour, at irregular times. Collection runs twice an hour so that no snapshot is missed.

## How collection works

1. Requests an OAuth2 access token (client credentials flow).
2. For each auction house and endpoint, sends a conditional request (`If-Modified-Since`). An unchanged snapshot returns `304 Not Modified` and is skipped.
3. Saves each new snapshot as gzip-compressed JSON to Cloud Storage:
   `raw/endpoint={endpoint}/house={house_id}/date={YYYY-MM-DD}/{YYYYMMDDTHHMMSSZ}.json.gz`
4. Updates the stored `Last-Modified` state only for combinations that succeeded.

Design choices:

- **Retries:** transient errors (429 and 5xx) are retried with exponential backoff, respecting `Retry-After`. Authentication and not-found errors fail immediately.
- **Partial failures:** a failed auction house or endpoint does not block the others. The run saves what it can, keeps the old state for the failed combinations and exits with code 1, so the next run retries them.
- **Idempotent storage:** a snapshot always maps to the same path, so a repeated run overwrites instead of duplicating.
- **Retention:** a bucket lifecycle rule deletes raw snapshots after 29 days, within the API terms (see [Data and terms of use](#data-and-terms-of-use)).

## Infrastructure and security

- **Scheduling:** a GitHub Actions workflow (`.github/workflows/collect.yml`) runs at minutes 15 and 45 of every hour (UTC) and on demand. Runs never overlap, and each run is limited to 15 minutes.
- **No service account keys:** the workflow authenticates to Google Cloud with Workload Identity Federation. GitHub issues a short-lived OIDC token, and Google Cloud exchanges it for temporary credentials only for this repository's `main` branch.
- **Least privilege:** the service account has access to the raw snapshot bucket only, with no project-level roles.
- **Pinned actions:** third-party actions are pinned to full commit SHAs.
- **Secrets:** API credentials live in a local `.env` file (never committed) and in GitHub Actions secrets.

Setup scripts for the bucket and Workload Identity Federation are in `infra/`.

## Repository structure

```
src/forever_ah_pipeline/   package code: API client, collection, storage, configuration
scripts/                   entry points and exploration scripts
config/                    collection settings (region, ruleset, auction houses, bucket)
infra/                     Google Cloud setup scripts
tests/                     pytest tests
.github/workflows/         scheduled collection workflow
```

## Running locally

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), the [gcloud CLI](https://cloud.google.com/sdk/docs/install) and a Battle.net API client ([Blizzard Developer Portal](https://develop.battle.net/)).

```bash
uv sync
cp .env.example .env                        # fill in CLIENT_ID and CLIENT_SECRET
gcloud auth application-default login       # credentials for Cloud Storage

uv run pytest -v                            # tests (no network or cloud access needed)
uv run scripts/check_conditional_fetch.py   # checks API access and conditional requests
uv run scripts/run_collection.py            # collects new snapshots into the bucket
```

## Roadmap

- [x] Automated collection of raw snapshots
- [ ] Price aggregates per item and snapshot in BigQuery
- [ ] Exploratory data analysis
- [ ] Price anomaly detection and forecasting models
- [ ] Serving predictions
- [ ] Containerised collection on Cloud Run
- [ ] CI/CD
- [ ] Data and model drift monitoring

## Data and terms of use

No API data is stored in this repository. Under the Blizzard Developer API Terms of Use, data obtained from the API is kept for no longer than 30 days.

Data is provided by the Battle.net API. World of Warcraft and Blizzard Entertainment are trademarks or registered trademarks of Blizzard Entertainment, Inc. This project is not affiliated with or endorsed by Blizzard Entertainment.

## AI-assisted development

This project was built in collaboration with Claude (Anthropic). I designed the architecture and data flow, made the design decisions and wrote the core data logic. Claude reviewed designs and code, and Claude Code wrote supporting code (error handling, infrastructure, CI, tests) to my specifications. I reviewed all code before committing it.

## License

[MIT](LICENSE)