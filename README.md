# Canaria Web Scraper

This project refactors a proof-of-concept job scraper script into a more reliable data pipeline. The script reads from a mock jobs API, normalizes the responses into a consistent schema, and persists the result to disk for later analysis.

The assignment goal is:
- "Reliably fetch and store all job postings for all companies available from the API."

## Key Architectural Decisions to Meet Core Requirements

### 1. Clear Boundaries

The project is split into smaller components:

- **`src/swe/scraper.py`**
  - Data pipeline and CLI entrypoint.
  - Defines `APIClient`, which encapsulates all HTTP logic, retry/backoff(IP - somewhat faulty), pagination, and concurrency.
  - Loads configuration from `config.yaml` (base URL, timeout, retry policy, concurrency, company timeout).

- **`src/swe/models.py`**
  - Defines the `Job` dataclass and helper functions for parsing locations and dates.
  - Responsible for turning raw API payloads into validated, normalized Python objects and then into JSON-safe records.

- **`src/swe/db.py`**
  - Implements `InMemoryDB`, a simple in-memory store keyed by `jobId` with upsert semantics.
  - Handles deduplication, record counting, and JSON file I/O (`save_to_file`, `load_from_file`, `get_all_jobs`).

- **`config.yaml`**
  - Central configuration for the scraper:
    - `api.url` – base URL for the mock API.
    - `api.timeout` – request timeout in seconds.
    - `api.max_workers` – number of concurrent worker threads.
    - `api.retry.max_attempts`, `backoff_factor`, `max_backoff`, `status_codes` – retry policy.
    - `api.company_timeout_seconds` – per-company timeout safeguard.

- **`tests.py`**
  - Houses all tests: DB behavior, data normalization parsing helpers, and API client error handling/retries.

The seperation of components keeps responsibilities clear allows for independent testing in order to achieve the desired output.

### 2. Production-style API Client

The original proof of concept `requests.get` per call with a hard-coded URL and incomplete error handling. The refactored `APICLient` in `scraper.py` attempts to fix that.

- **Configuration-driven**
  - `load_config()` reads `config.yaml` and merges it with sane defaults, so the scraper works even if the file or PyYAML is missing.
  - The client is constructed with:
    - `base_url` from `api.url`
    - `timeout` from `api.timeout`
    - `retry_cfg` from `api.retry` (max attempts, backoff factor, max backoff, status codes)

- **Retry + backoff**
  - `_request_with_retries(path, params)` is the single gateway for all HTTP GETs.
  - Tracks `_request_count` and increments it on **every attempt**, including failures.
  - Retries on:
    - Configured status codes (e.g. 429, 500, 502, 503, 504).
    - `requests.RequestException` (network errors).
  - Uses exponential backoff `backoff_factor * 2^(attempt-1)` per attempt, with a hard cap at `max_backoff` seconds from config to avoid unbounded sleeps.
  - After exhausting `max_attempts`, returns `None` rather than throwing, so higher-level code can decide how to handle the failure.

- **JSON robustness**
  - `_get_json_safe(resp)` wraps `resp.json()` and returns `None` on `JSONDecodeError`. Callers can then decide to retry or bail on that page/company.

This design keeps all low-level HTTP behavior within 'APIClient' and is tunable by changing parameters in 'config.yaml' and can be tested with the use of 'tests.py'.

### 3. Job Fetching and JSON retries

To satisfy the requirement of fetching **all** job postings for **all** companies, the scraper attempts more than one call per endpoint.

- **Company list**
  - `APIClient.fetch_company_list()`:
    - Calls `/companies` through `_request_with_retries`.
    - Validates that the payload has a `companies` list.
    - Returns a list of string company IDs or `[]` on failure.

- **Jobs per company with pagination**
  - `APIClient.fetch_company_jobs(company)`:
    - Loops with `pageToken`/`nextPageToken` to exhaust all pages:
      - Starts with `params = {"company": company}`.
      - If a `nextPageToken` is present in the response, sets `params["pageToken"]` and continues.
      - Aggregates all `jobs` across pages into a single list.
    - For each page:
      - Calls `_request_with_retries("/jobs", params)` to handle network-level issues.
      - Wraps JSON parsing in an additional small retry loop (up to 3 JSON attempts) using `_get_json_safe`.
      - Bails on that page after repeated JSON failures, logging the problem rather than crashing the whole script.

- **Company-level timeout**
  - A per-company timeout (`company_timeout_seconds` in `config.yaml`) acts as a guardrail so a single very flaky company cannot stall the entire run. If a company exceeds its budget, it is logged and skipped(Still IP, faulty on companies 188 and others).

Overall, the goal is to return reasonable and reliable data from each company and attempts to safely fail if a company cannot be accessed.

### 4. Data Normalization with 'Job'

Raw job payloads from `/jobs` are not guaranteed to be clean or consistent. `src/swe/models.py` centralizes the normalization logic in a `Job` dataclass:

- **`Job.from_api(raw: dict)`**
  - Enforces a non-empty `jobId`; missing or empty IDs raise `ValueError` and the record is skipped.
  - Normalizes titles (ensures string, trims whitespace).
  - Handles both dict and string locations:
    - Dict form: `{"city": "San Diego", "state": "ca"}` → city `"San Diego"`, state `"CA"`.
    - String form: `"New York, NY"` or `"Remote"` handled by `_parse_location_string`.
  - Parses dates:
    - Strings like `"March 12, 2025"` become `date(2025, 3, 12)` via `_parse_posted_date`.
    - Invalid or missing dates are mapped to `None` rather than raising.
  - Normalizes applicants:
    - Handles ints, strings, and floats.
    - Converts to `int`, clamps negatives to `0`.
    - Defaults to `0` when missing.

- **`Job.to_record()`**
  - Emits a JSON-safe dict with a stable shape:
    - `jobId`, `jobTitle`
    - `location` as `{"city": ..., "state": ...}`
    - `postedDate` as ISO string (`YYYY-MM-DD`) or `""` if `posted_date` is `None`.
    - `applicants` as an `int`.

The data cleaning and validation is handled through means to prevent the output file from touching the raw API responses directly.

### 5. In-Memory DB and Data Persistence

`src/swe/db.py` provides `InMemoryDB`, the single source of truth for scraped jobs:

- **Core operations**
  - `_jobs: Dict[str, Dict]` keyed by `jobId`.
  - `save_jobs(jobs: List[Dict]) -> int`
    - Upserts each job by `jobId`.
    - Returns the number of newly inserted jobs (updates are not counted).
  - `get_job(job_id: str) -> Optional[Dict]`
    - Fetches a single job dict by ID.
  - `get_all_jobs() -> List[Dict]`
    - Returns a list of all stored records.
  - `count() -> int`
    - Returns the number of unique jobs stored.
  - `clear()`
    - Empties the DB.

- **File I/O**
  - `save_to_file(path: Path)`
    - Writes all jobs to a JSON file as a list of job dicts.
  - `load_from_file(path: Path)`
    - Safely handles non-existent files (no exception, DB remains empty).
    - Loads a list of jobs back into `_jobs`.

At the end of a succesful run, the cleaned data should be stored in 'data/jobs.json'.

### 6. Concurrency and Utilization in 'main()'

The `main()` function in `scraper.py` coordinates everything:

1. Load config and construct an `APIClient` and `InMemoryDB`.
2. Fetch the full company list.
3. Use a thread pool (`max_workers` from `config.yaml`) to process companies concurrently:
   - Each "worker":
     - Calls `fetch_company_jobs(company)`.
     - Converts raw jobs via `Job.from_api` / `job.to_record`.
   - The main thread:
     - Collects per-company results as futures complete.
     - Calls `db.save_jobs(company_records)` to upsert into the DB.
4. After all companies:
   - `db.save_to_file(data/jobs.json)` writes the final normalized data to disk.
   - Summary metrics are computed from `db.count()` and `db.get_all_jobs()` and printed:
     - Total companies processed.
     - Total jobs stored.
     - Total applicants counted.
     - Concurrency (number of workers).
     - Total time taken.

The concurrency and retry behavior are both tunable via `config.yaml`.

## Trade-offs

A few deliberate trade-offs in the implementation:

### 1. Reliability vs Speed

- The scraper is reliability-first:
  - Retries on flaky status codes and network errors.
  - Retries JSON parsing for each page.
  - Paginates until it exhausts all pages per company.
- This increases the number of HTTP attempts and total runtime.
- To keep this manageable:
  - `max_attempts` and `backoff_factor` are configurable.
  - `max_backoff` caps per-attempt sleep, so a bad endpoint can’t leave the process sleeping for hours. :contentReference[oaicite:9]{index=9}  
  - `company_timeout_seconds` prevents a single misbehaving company from blocking the entire run indefinitely.

The objective states to "reliably" obtain the data which can come at the cost of "speed".

### 2. Bounded Concurrency vs API Load

- The scraper uses a thread pool to process companies concurrently.
- Higher `max_workers` reduces wall-clock time but:
  - Increases load on the API.
  - Increases the number of concurrent retries when the API is flaky.
- The config exposes `max_workers` so it can be tuned:
  - Smaller for more stability / less load.
  - Larger when the API is healthy and you need speed. 

The use of concurrency came about as individually attempting one call at a time resulted in a rate of about 150 company sites an hour. 

### 3. Local Failures vs Global Failure (In Progress)

- If a company repeatedly fails (HTTP errors, JSON errors, or timeout), the scraper:
  - Logs the issue.
  - Skips that company.
  - Continues with the rest.
- If a single page for a company fails JSON parsing after multiple attempts, pagination for that company stops.
- If a job record lacks a valid `jobId`, `Job.from_api` raises `ValueError`, and that job is skipped.

This approach keeps the run progressing and produces a mostly complete dataset, at the cost of potentially missing some jobs for a few bad companies/pages instead of failing the entire run.

### 4. Simple In-Memory DB vs Real Database

- `InMemoryDB` is intentionally simple:
  - No concurrency controls.
  - No incremental persistence.
  - Entire dataset stored in memory then flushed to disk at the end.

In production, a data pipeline would likely store in a real database rather than in-memory.

## How to Run Script, Install Dependencies, and Run Tests

### Setup the Project

Ensure working directory is set to project folder.
- Run docker on separate terminal.

- Then run the following:
```bash
python test_api_connection.py
pytest tests.py

python -m venv .venv
source .venv/bin/activate 
pip install -e '.[test]'

python -m src.swe.scraper
```

## Summary Statistics
After a succesful run of the scraper, it has obtained and stored into the DB the following results:
- Total number of companies processed: [5000]
- Total jobs stored: [82380]
- Total applicants counted: [5899654]
- Concurrency: [50] workers
- Total time taken: [6285.39]s


(Currently IP due to issue with retry logic. Script gets caught retrying companies such as 188 repeatedly rather than breaking out and continuing unless manually terminated)

========================= Results Summary =========================
Total number of companies processed: 5000
Total jobs stored: 82380
Total applicants counted: 5899654
Concurrency: 50 workers
Total time taken: 6285.39s