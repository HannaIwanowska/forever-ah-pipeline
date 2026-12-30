# Forever Auction House: price analysis and forecasting

An end-to-end data and machine learning pipeline for auction house prices in WoW: Forever (EU). It collects hourly snapshots of the auction house from the Battle.net Game Data API and stores them in Google Cloud. The next stages turn them into price aggregates, anomaly detection and price forecasts for crafting materials.

**Status:** in development. Automated collection runs in production and price aggregation runs locally; loading the aggregates into BigQuery and modelling are next (see [Roadmap](#roadmap)).

## Architecture

```mermaid
flowchart LR
    sched["Cloud Scheduler<br/>:15 and :45 UTC"] --> collector["Cloud Run job<br/>scripts/run_collection.py"]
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
- **Partial failures:** a failed auction house or endpoint does not block the others. The run saves what it can, keeps the old state for the failed combinations and exits with code 1. Cloud Run then retries the execution once; unchanged combinations return `304`, so the retry fetches only the failed ones.
- **Idempotent storage:** a snapshot always maps to the same path, so a repeated run overwrites instead of duplicating.
- **Retention:** a bucket lifecycle rule deletes raw snapshots after 29 days, and partitions of the BigQuery price table expire after 28 days, within the API terms (see [Data and terms of use](#data-and-terms-of-use)).

## Infrastructure and security

- **Scheduling:** Cloud Scheduler starts a Cloud Run job at minutes 15 and 45 of every hour (UTC). A failed execution is retried once, and each attempt is limited to 10 minutes, so even a failed execution ends before the next run.
- **Manual runs:** a GitHub Actions workflow (`.github/workflows/collect.yml`) runs the same collection on demand.
- **Container image:** built from the `Dockerfile` (two-stage build with uv, base images pinned by digest, non-root user), stored in Artifact Registry and deployed by digest. A cleanup policy keeps only the two most recent images.
- **Least privilege:** each service account has only the access it needs, with no project-level roles, except `bigquery.jobUser` for the aggregation account, which cannot be granted more narrowly. The Cloud Run job's account can use the raw snapshot bucket and read the two API secrets; the scheduler's account can only start this job.
- **No service account keys:** the GitHub Actions workflow authenticates to Google Cloud with Workload Identity Federation. GitHub issues a short-lived OIDC token, and Google Cloud exchanges it for temporary credentials only for this repository's `main` branch.
- **Pinned actions:** third-party actions are pinned to full commit SHAs.
- **Secrets:** API credentials live in Secret Manager for the Cloud Run job (its configuration holds only references to them), in GitHub Actions secrets for manual runs and in a local `.env` file (never committed). A `.dockerignore` allowlist keeps them out of the container image.

Setup scripts for the bucket, Workload Identity Federation, Cloud Run and BigQuery are in `infra/`.

## Repository structure

```
src/forever_ah_pipeline/   package code: API client, collection, storage, configuration
scripts/                   entry points and exploration scripts
config/                    collection settings (region, ruleset, auction houses, bucket)
infra/                     Google Cloud setup scripts
tests/                     pytest tests
.github/workflows/         manual collection workflow
Dockerfile                 container image for the Cloud Run job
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
- [x] Containerised collection on Cloud Run
- [ ] Price aggregates per item and snapshot in BigQuery
- [ ] Exploratory data analysis
- [ ] Price anomaly detection and forecasting models
- [ ] Serving predictions
- [ ] CI/CD
- [ ] Data and model drift monitoring

## Data and terms of use

No API data is stored in this repository. Under the Blizzard Developer API Terms of Use, data obtained from the API is kept for no longer than 30 days.

Data is provided by the Battle.net API. World of Warcraft and Blizzard Entertainment are trademarks or registered trademarks of Blizzard Entertainment, Inc. This project is not affiliated with or endorsed by Blizzard Entertainment.

## AI-assisted development

This project was built in collaboration with Claude (Anthropic). I designed the architecture and data flow, made the design decisions and wrote the core data logic. Claude reviewed designs and code, and Claude Code wrote supporting code (error handling, infrastructure, CI, tests) to my specifications. I reviewed all code before committing it.

## License

[MIT](LICENSE)