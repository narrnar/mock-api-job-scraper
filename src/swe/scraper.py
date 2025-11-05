import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

import requests

from src.swe.db import InMemoryDB
from src.swe.models import Job

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.yaml"


def load_config() -> Dict[str, Any]:
    """ Load configuration from config.yaml if PyYAML is available, otherwise use sane defaults. """
    defaults: Dict[str, Any] = {
        "api": {
            "url": "http://127.0.0.1:5005",
            "timeout": 60,
            "retry": {
                "max_attempts": 6,
                "backoff_factor": 0.2,
                "max_backoff": 2.0,
                "status_codes": [429, 500, 502, 503, 504],
            },
            "company_timeout_seconds": 180,
        }
    }

    try:
        import yaml

        if CONFIG_PATH.exists():
            with CONFIG_PATH.open("r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            if isinstance(data, dict):
                defaults["api"].update(data.get("api", {}))
    except Exception:
        # If yaml isn't installed or file unreadable --> fall back to defaults
        pass

    return defaults

def _sleep(seconds: float) -> None:
    time.sleep(seconds)


class APIClient:
    def __init__(self, base_url: str, timeout: int, retry_cfg: Dict[str, Any]):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retry_status_codes: List[int] = list(retry_cfg.get("status_codes", []))
        self.max_attempts: int = int(retry_cfg.get("max_attempts", 5))
        self.backoff_factor: float = float(retry_cfg.get("backoff_factor", 0.2))
        self._request_count = 0
        self._request_lock = threading.Lock()

    def _request_with_retries(self, path: str, params: Optional[Dict[str, Any]] = None) -> Optional[requests.Response]:
        """ Make a request with retries. Thread-safe. """
        url = f"{self.base_url}{path}"
        attempt = 0
        max_backoff = float(getattr(self, "max_backoff", getattr(self, "backoff_factor", 0.2)))
        while attempt < self.max_attempts:
            try:
                resp = requests.get(url, params=params, timeout=self.timeout)
                with self._request_lock:
                    self._request_count += 1
                
                if resp.status_code in self.retry_status_codes:
                    attempt += 1
                    sleep_s = min(self.backoff_factor * (2 ** (attempt - 1)), max_backoff)
                    sleep_s *= (0.8 + 0.4 * random.random())
                    _sleep(sleep_s)
                    continue
                return resp
            except requests.RequestException:
                with self._request_lock:
                    self._request_count += 1
                attempt += 1
                sleep_s = min(self.backoff_factor * (2 ** (attempt - 1)), max_backoff)
                sleep_s *= (0.8 + 0.4 * random.random())
                _sleep(sleep_s)
        return None

    def _get_json_safe(self, resp: requests.Response) -> Optional[Dict[str, Any]]:
        """
        Safely parse JSON from a response.
        
        Returns the parsed JSON dict, or None if parsing fails.
        Caller should retry the request if None is returned (could be transient error).
        """
        try:
            return resp.json()
        except json.JSONDecodeError:
            # Invalid JSON
            return None

    def fetch_company_list(self) -> List[str]:
        """ Fetch the list of companies. """
        resp = self._request_with_retries("/companies")
        if not resp or resp.status_code != 200:
            return []
        data = self._get_json_safe(resp)
        if not data:
            print(f"Error: Failed to retrieve valid company list from {resp.url} after {self.max_attempts} attempts.")
            return []
        
        companies = data.get("companies", [])
        if not isinstance(companies, list):
            return []
        return [str(c) for c in companies]

    def fetch_company_jobs(self, company: str) -> List[Dict[str, Any]]:
        """ Fetch the jobs for a company with pagination support. """
        jobs: List[Dict[str, Any]] = []
        next_token: Optional[str] = None
        
        while True:
            params: Dict[str, Any] = {"company": company}
            if next_token:
                params["pageToken"] = next_token
            
            # Retry this page if JSON parsing fails (could be transient)
            page_attempt = 0
            data = None
            while page_attempt < 3:  # Retry up to 3 times for JSON errors
                resp = self._request_with_retries("/jobs", params=params)
                if not resp or resp.status_code != 200:
                    # Non-200 status or request failed - break out of retry loop
                    break
                
                data = self._get_json_safe(resp)
                if data is not None:
                    # Successfully parsed JSON - break out of retry loop
                    break
                
                # JSON parsing failed - retry the request
                page_attempt += 1
                if page_attempt < 3:
                    _sleep(self.backoff_factor * (2 ** page_attempt))
            
            if not data:
                # Failed to get valid JSON after retries - give up on this page
                break
            
            page_jobs = data.get("jobs", [])
            if isinstance(page_jobs, list):
                jobs.extend(page_jobs)
            
            next_token = data.get("nextPageToken")
            if not next_token:
                break
        
        return jobs


def compute_totals(records: List[Dict[str, Any]]) -> Tuple[int, int]:
    total_jobs = len(records)
    total_applicants = 0
    for r in records:
        try:
            total_applicants += int(r.get("applicants", 0))
        except Exception:
            pass
    return total_jobs, total_applicants


def process_company(
    company: str,
    base_url: str,
    timeout: int,
    retry_cfg: Dict[str, Any],
    results_queue: List[Tuple[str, List[Dict[str, Any]]]],
    results_lock: threading.Lock,
    progress_lock: threading.Lock,
    completed_count: List[int],
    total_companies: int,
    company_timeout_seconds: int
) -> Tuple[str, int]:
    """
    Process a single company: fetch jobs and normalize.
    Returns normalized records without DB writes to reduce lock contention.
    
    Returns: (company, num_jobs_stored)
    """
    # Each thread gets its own APIClient instance
    client = APIClient(base_url=base_url, timeout=timeout, retry_cfg=retry_cfg)
    
    started = time.time()
    raw_jobs = client.fetch_company_jobs(company)
    company_records: List[Dict[str, Any]] = []
    
    # Normalize jobs
    for raw in raw_jobs:
        if time.time() - started > company_timeout_seconds:
            break
        try:
            job = Job.from_api(raw)
            record = job.to_record()
            company_records.append(record)
        except ValueError:
            continue
    
    # Store results in queue for batch DB writes
    with results_lock:
        results_queue.append((company, company_records))
    
    with progress_lock:
        completed_count[0] += 1
        completed = completed_count[0]
        # Log progress
        if completed % 25 == 0 or completed == total_companies:
            elapsed = time.time() - start_time
            rate = completed / elapsed if elapsed > 0 else 0
            eta = (total_companies - completed) / rate if rate > 0 else 0
            print(f"[Progress: {completed}/{total_companies} ({100*completed/total_companies:.1f}%) | "
                  f"Rate: {rate:.1f} companies/sec | ETA: {eta:.0f}s]")
    
    return (company, len(company_records))


def main():
    """
    Main scraper function.
    """
    global start_time
    print("=== Job Scraper Starting ===")
    start_time = time.time()
    
    cfg = load_config()
    api_cfg = cfg.get("api", {})
    base_url: str = api_cfg.get("url", "http://127.0.0.1:5005")
    timeout: int = int(api_cfg.get("timeout", 60))
    retry_cfg: Dict[str, Any] = api_cfg.get("retry", {})
    company_timeout_seconds: int = int(api_cfg.get("company_timeout_seconds", 180))
    
    # Increased default max_workers for local Docker API (can handle much more)
    max_workers: int = int(api_cfg.get("max_workers", 50))

    # Initial client for fetching company list
    client = APIClient(base_url=base_url, timeout=timeout, retry_cfg=retry_cfg)
    db = InMemoryDB()
    
    # Thread-safe locks and shared state
    results_queue: List[Tuple[str, List[Dict[str, Any]]]] = []
    results_lock = threading.Lock()
    progress_lock = threading.Lock()
    completed_count = [0]

    companies_to_process = client.fetch_company_list()
    if not companies_to_process:
        print("No companies to process. Exiting.")
        return
    
    total_companies = len(companies_to_process)
    print(f"Processing {total_companies} companies with {max_workers} concurrent workers...")
    print("Using batched DB writes to reduce lock contention...")
    
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        # Submit all company processing tasks
        future_to_company = {
            executor.submit(
                process_company,
                company,
                base_url,
                timeout,
                retry_cfg,
                results_queue,
                results_lock,
                progress_lock,
                completed_count,
                total_companies,
                company_timeout_seconds
            ): company
            for company in companies_to_process
        }
        
        # Collect results as they complete and batch DB writes
        batch_size = 50 
        batch_count = 0
        
        for future in as_completed(future_to_company):
            company = future_to_company[future]
            try:
                company_name, jobs_count = future.result()
                batch_count += 1
                
                if batch_count >= batch_size:
                    with results_lock:
                        if results_queue:
                            batch_records = []
                            for _, records in results_queue:
                                batch_records.extend(records)
                            db.save_jobs(batch_records)
                            results_queue.clear()
                    batch_count = 0
            except Exception as exc:
                print(f"Company {company} generated an exception: {exc}")
        
        with results_lock:
            if results_queue:
                batch_records = []
                for _, records in results_queue:
                    batch_records.extend(records)
                db.save_jobs(batch_records)
                results_queue.clear()
    
    print(f"Processing complete. Calculating final statistics...")
    
    # Persist to file at the end
    output_path = Path(__file__).resolve().parents[2] / "data" / "jobs.json"
    db.save_to_file(output_path)

    # Summary
    total_jobs_stored = db.count()
    # Compute total applicants from stored records in db
    all_stored_jobs = db.get_all_jobs()
    _, total_applicants = compute_totals(all_stored_jobs)

    print("\n" + "="*25 + " Results Summary " + "="*25)
    print(f"Total number of companies processed: {total_companies}")
    print(f"Total jobs stored: {total_jobs_stored}")
    print(f"Total applicants counted: {total_applicants}")
    print(f"Concurrency: {max_workers} workers")
    print(f"Total time taken: {time.time() - start_time:.2f}s")
    print("="*70)

if __name__ == "__main__":
    main()