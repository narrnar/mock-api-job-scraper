import json
import os
from pathlib import Path
from typing import List, Dict, Optional

class InMemoryDB:
    """Simple in-memory database for job storage."""
    
    def __init__(self) -> None:
        self._jobs: Dict[str, Dict] = {}
        # Keyed by jobId --> values are normalized job dicts

    def save_jobs(self, jobs: List[Dict]) -> int:
        """
        Upsert jobs by jobId.
        Returns number of new inserts (not updates).
        """
        if not jobs:
            return 0

        new_inserts = 0
        for job in jobs:
            if not isinstance(job, dict):
                continue
            job_id = job.get("jobId")
            if not job_id:
                # Skip items without a valid identifier
                continue
            if job_id not in self._jobs:
                new_inserts += 1
            # Upsert by ID
            self._jobs[job_id] = job

        return new_inserts

    def get_job(self, job_id: str) -> Dict:
        """Get job by ID."""
        if not job_id:
            return None
        return self._jobs.get(job_id, {})
        
    def count(self) -> int:
        """Total number of jobs stored."""
        return len(self._jobs)
    
    def get_all_jobs(self) -> List[Dict]:
        """Get all stored jobs as a list."""
        return list(self._jobs.values())
        
    def clear(self) -> None:
        """Clear all stored jobs."""
        self._jobs.clear()

    def save_to_file(self, filepath: Path) -> None:
        # List of job dicts
        filepath = Path(filepath)
        filepath.parent.mkdir(parents=True, exist_ok=True)

        jobs_list = list(self._jobs.values())

        # Write to temp file in same directory then replace
        tmp_path = filepath.with_suffix(filepath.suffix + ".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(jobs_list, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, filepath)

    def load_from_file(self, filepath: Path) -> None:
        filepath = Path(filepath)
        # Nothing to load --> leave DB empty
        if not filepath.exists():
            return
        try:
            with filepath.open("r", encoding="utf-8") as f:
                data = json.load(f)
            # Leave DB unchanged if the data is not a list
            if not isinstance(data, list):
                return
            restored: Dict[str, Dict] = {}
            # Iterate over list of job dicts
            for item in data:
                if not isinstance(item, dict):
                    continue
                job_id: Optional[str] = item.get("jobId")
                if not job_id:
                    continue
                restored[job_id] = item

            self._jobs = restored

        except (OSError, json.JSONDecodeError):
            # On read/parse failure --> leave DB unchanged
            return