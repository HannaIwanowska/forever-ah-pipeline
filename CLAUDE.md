# CLAUDE.md

## Project overview

`forever-ah-pipeline` is an end-to-end data and ML pipeline built on auction house data from WoW: Forever (EU region, ruleset 2 / Normal). It tracks the Alliance (111) and Horde (114) auction houses. The initial focus is herbalism and alchemy items; other professions will follow.

Planned features, in order:
1. Detection of market trends and imbalances (e.g. shortage or surplus of an item), with alerts sent to Discord. Snapshots update about once per hour, so the app detects trends and unusual price or supply levels, not short-lived bargains.
2. Price forecasting with uncertainty intervals (when to buy).
3. Crafting profitability advisor (whether a craft is worth it after auction house fees).

Current status: scheduled collection of raw snapshots and scheduled aggregation into BigQuery both run in production as Cloud Run jobs; the GitHub Actions workflow remains for manual collection only. Trend detection and the other planned features are not started. Check the repository before assuming a module or config is present.

## Architecture and stack

- Python, managed with uv; package code in `src/forever_ah_pipeline/`.
- Scheduled collection: Cloud Run job `collect-snapshots` in `us-central1`, started by the Cloud Scheduler job `collect-snapshots-schedule` at minutes 15 and 45 of every hour (UTC). `infra/deploy_cloud_run_job.sh` creates the scheduler job paused only if it is missing; the existing one is enabled. One retry, 10-minute timeout per attempt (a failed execution ends before the next run), 1 vCPU, 1 GiB. Setup: `infra/setup_cloud_run.sh` once, then `infra/deploy_cloud_run_job.sh` for every new image.
- Scheduled aggregation: Cloud Run job `aggregate-snapshots` in `us-central1`, started by `aggregate-snapshots-schedule` at minutes 25 and 55 of every hour (UTC), 1 vCPU, 1 GiB. The 25-minute timeout is shorter than the gap between runs, so scheduled runs never overlap. No retries on purpose: a retry would skip a snapshot rejected a moment earlier, succeed and hide exit code 1; the next scheduled run loads whatever is still missing. Setup: `infra/setup_bigquery.sh` once, then `infra/deploy_aggregation_job.sh` for every new image; it creates the scheduler job paused only if it is missing; the existing one is enabled.
- Aggregation rules (`run_aggregation`): by default it processes snapshots from yesterday and today (UTC) that are neither in the table nor in `state/omitted.json`. Snapshots are processed in batches of one house, endpoint and day: delete the rows of these snapshots, then append all new rows in one load job. These two steps are not one transaction; after a failed load, the next run repeats the batch. One failed snapshot or batch does not stop the others. Exit code 1 means a newly rejected snapshot or a processing failure.
- Recalculation: `--start-date` and `--end-date` (inclusive, UTC, at most 27 days back, because partitions expire after 28) process every snapshot from these days again, including loaded and omitted ones. Pause `aggregate-snapshots-schedule` first: two runs at once can duplicate rows. Needed after a change in the aggregation logic, and after an outage longer than the two-day default window.
- Omitted snapshots: `state/omitted.json` in the bucket, mapping the snapshot path to `reason` and `omitted_at`. It holds snapshots whose content cannot be used: more than 5% invalid entries, missing or empty `auctions`, an unreadable file or no offers left. Network and BigQuery failures never go there. A recalculation that accepts a snapshot removes its entry; entries older than 30 days are dropped.
- Container image: one image for both jobs, built locally from `Dockerfile` (base images pinned by digest), pushed to the Artifact Registry repository `forever-ah-pipeline` (`us-central1`, image `pipeline`, tagged with the git short SHA) and deployed by digest. The default command is collection; the aggregation job sets its own. A cleanup policy (`infra/artifact_cleanup_policy.json`) keeps the 2 most recent versions, so push only images that get deployed, and always deploy them with both deploy scripts; otherwise a job can lose its image. Vulnerability scanning stays off (billed per image).
- Manual collection: GitHub Actions workflow, on demand only (`workflow_dispatch`); its schedule is commented out. Actions are pinned to full commit SHAs.
- Service accounts for collection: `snapshot-collector-job` runs the job (`roles/storage.objectUser` on the raw bucket, `roles/secretmanager.secretAccessor` on the two secrets only); `snapshot-scheduler` starts it (`roles/run.invoker` on the job only). Neither has project-level roles.
- Google Cloud access from GitHub Actions: Workload Identity Federation, limited to this repository and the `main` branch; no service account keys. The service account `snapshot-collector` has access to the raw snapshot bucket only.
- Raw snapshots: gzip-compressed JSON in the Google Cloud Storage bucket `forever-ah-pipeline-raw-hi` (`us-central1`, soft delete disabled, lifecycle rule deletes objects after 29 days). Bucket config lives in `infra/`. Object path: `raw/endpoint={endpoint}/house={house_id}/date={YYYY-MM-DD}/{YYYYMMDDTHHMMSSZ}.json.gz`, with date and time taken from `Last-Modified` in UTC.
- Collection state: `state/last_modified.json` in the bucket, mapping `{house_id}/{endpoint}` to the last `Last-Modified` header.
- Aggregates: BigQuery table `forever_ah.item_prices` in `us-central1`, one row per snapshot, house, endpoint, item and variant. Daily partitions on `snapshot_ts` expire after 28 days, so with the 48-hour time travel window (the minimum) data stays readable for at most 30 days; clustered by `house_id`, `item_id`; no required partition filter. The schema (`infra/item_prices_schema.json`) must match the columns and types returned by `aggregate_offers` (checked in `tests/test_aggregate.py`). Prices are INT64, in copper; for `auctions` the unit price is `buyout // quantity`, rounded down. Setup: `infra/setup_bigquery.sh` once; it skips an existing dataset and table, so later changes need a separate `bq update` or `ALTER TABLE`. The dataset will also hold other tables, e.g. item reference data; expiration is set per table, so each new table with API data needs its own.
- Service accounts for aggregation: `snapshot-aggregator-job` runs the job (`roles/storage.objectViewer` on the raw bucket only, `roles/storage.objectUser` limited by an IAM condition to `state/omitted.json`, `roles/bigquery.dataEditor` on the `forever_ah` dataset only, and `roles/bigquery.jobUser` on the project, a deliberate exception: this role cannot be granted more narrowly). It is separate from `snapshot-collector-job`, because it needs no API secrets and collection needs no BigQuery. `aggregator-scheduler` starts the job (`roles/run.invoker` on this job only).
- The bucket policy has a conditional binding, so every `gcloud storage buckets add-iam-policy-binding` in a script needs an explicit `--condition` (`--condition=None` for an unconditional role); without it, gcloud fails when prompts are disabled.
- Later stages: MLflow, FastAPI, Docker, Google Cloud Run, CI/CD in GitHub Actions, data drift monitoring with explicit retraining criteria.
- All Google Cloud resources stay in `us-central1`, except the workload identity pool, which exists only in `global`, and the Secret Manager secrets, which are global resources (Cloud Run does not support regional secrets) with user-managed replication in `us-central1` only.

## Repository structure

- `src/forever_ah_pipeline/api_client.py`: OAuth token, required environment variables, HTTP session with retries (`create_session`), generic GET helper.
- `src/forever_ah_pipeline/collect.py`: conditional fetching of auction snapshots (`fetch_snapshot`, `fetch_all_snapshots`).
- `src/forever_ah_pipeline/config.py`: `CollectionConfig` and `load_config`; API base URL and namespace are derived from the region.
- `src/forever_ah_pipeline/storage.py`: everything stored in the bucket: raw snapshots (`save_snapshot`, `list_snapshots`, `load_snapshot`), collection state (`load_state`, `save_state`) and omitted snapshots (`load_omitted`, `save_omitted`).
- `src/forever_ah_pipeline/aggregate.py`: validation of auction entries (`offers_to_frame`) and price aggregates per item and variant (`aggregate_offers`).
- `src/forever_ah_pipeline/bigquery.py`: SQL queries and load jobs for the aggregates table (`loaded_snapshots`, `delete_snapshots`, `load_aggregates`).
- `src/forever_ah_pipeline/pipeline.py`: the two main loops, `run_collection` and `run_aggregation`, with error handling and the limits for invalid entries.
- `config/collection.yaml`: region, ruleset, auction houses, endpoints to collect, bucket name, BigQuery table and location.
- `scripts/`: one script per task (job entry points `run_collection.py` and `run_aggregation.py`, exploration, checks, reference tables).
- `tests/`: pytest tests; `tests/fakes.py` has an in-memory bucket and a BigQuery client that runs the real query texts on SQLite.
- `.github/workflows/collect.yml`: manual collection on demand (`scripts/run_collection.py`); scheduled collection runs in Cloud Run.
- `Dockerfile`: image shared by both Cloud Run jobs (two-stage build with uv, non-root user, no secrets).
- `.dockerignore`: allowlist; the build context holds only the files the `Dockerfile` copies.
- `infra/`: Google Cloud infrastructure as code (`create_bucket.sh`, `lifecycle.json`, `create_github_wif.sh`, `setup_cloud_run.sh`, `deploy_cloud_run_job.sh`, `deploy_aggregation_job.sh`, `artifact_cleanup_policy.json`, `setup_bigquery.sh`, `item_prices_schema.json`).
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
- In Cloud Run, the collection job gets them from the Secret Manager secrets `forever-ah-client-id` and `forever-ah-client-secret`, which the maintainer adds in the Google Cloud console. The job configuration holds only references to them. The aggregation job needs no secrets.
- Secrets never go into a container image: `.dockerignore` is an allowlist, the `Dockerfile` copies files by name, and the local container test mounts `.env` read-only at run time.
- Never read, print, log or echo secrets or access tokens, and never include them in code, tests, commit messages or output.
- Access to `.env` is blocked in `.claude/settings.json`. Do not try to work around it; if a task seems to require the values, stop and ask.

## Commands

- Install or sync dependencies: `uv sync`
- Add a dependency: `uv add <package>`
- Run a script: `uv run scripts/<name>.py`
- Check conditional fetching end to end: `uv run scripts/check_conditional_fetch.py`
- Run tests: `uv run pytest`
- Load missing aggregates from yesterday and today (writes to the real table; needs `$env:GOOGLE_CLOUD_PROJECT`): `uv run scripts/run_aggregation.py`
- Recalculate days (pause the schedule first): `uv run scripts/run_aggregation.py --start-date YYYY-MM-DD --end-date YYYY-MM-DD`
- Build the image: `docker build --platform linux/amd64 --provenance=false -t forever-ah-pipeline:local .`
- Run collection from the image locally against the real bucket, with `.env` and gcloud credentials mounted read-only at run time:
  `docker run --rm --mount "type=bind,src=$PWD\.env,dst=/app/.env,readonly" --mount "type=bind,src=$env:APPDATA\gcloud\application_default_credentials.json,dst=/tmp/adc.json,readonly" -e GOOGLE_APPLICATION_CREDENTIALS=/tmp/adc.json -e GOOGLE_CLOUD_PROJECT=<PROJECT_ID> forever-ah-pipeline:local`
- Push the image (after committing, so the tag matches the code): `$tag = git rev-parse --short HEAD`, then `docker tag forever-ah-pipeline:local us-central1-docker.pkg.dev/<PROJECT_ID>/forever-ah-pipeline/pipeline:$tag` and `docker push` of the same name.
- Deploy the pushed image to both jobs (Git Bash): `bash infra/deploy_cloud_run_job.sh <PROJECT_ID> <TAG>`, then `bash infra/deploy_aggregation_job.sh <PROJECT_ID> <TAG>`
- Create the BigQuery dataset, table and aggregator service account (Git Bash, once): `bash infra/setup_bigquery.sh <PROJECT_ID>`
- Run a Cloud Run job once: `gcloud run jobs execute collect-snapshots --region us-central1 --wait` (or `aggregate-snapshots`)
- Recalculate days in Cloud Run: `gcloud scheduler jobs pause aggregate-snapshots-schedule --location us-central1`, then `gcloud run jobs execute aggregate-snapshots --region us-central1 --wait "--args=--start-date=YYYY-MM-DD,--end-date=YYYY-MM-DD"` (add `--task-timeout=2h` for many days), then `gcloud scheduler jobs resume aggregate-snapshots-schedule --location us-central1`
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
- Tests never connect to the network or the cloud. Use the fakes in `tests/fakes.py`, with explicit UTC times. They check the logic of the SQL queries, not BigQuery syntax or permissions, so also run a changed query in BigQuery.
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
 