from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, date
from typing import Any, Dict, Optional, Tuple


def _to_str(value: Any, default: str = "") -> str:
    """Normalize a value to a string."""
    if value is None:
        return default
    s = str(value).strip()
    return s if s else default


def _to_int(value: Any, default: int = 0) -> int:
    """Normalize a value to an integer."""
    try:
        # Coerce floats/strings like "10" to int safely
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _parse_posted_date(value: Any) -> date | None:
    """ API format example: "March 12, 2025" """
    s = _to_str(value)
    if not s:
        return None
    try:
        return datetime.strptime(s, "%B %d, %Y").date()
    except ValueError:
        # Fallbacks could be added here if API varies
        return None


def _parse_location_string(value: str) -> Tuple[str, str]:
    """ Parse a free-form location string like "San Diego, CA" into (city, state). """
    if not value:
        return "", ""
    parts = [p.strip() for p in value.split(",")]
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[1]


@dataclass(frozen=True)
class Job:
    job_id: str
    title: str
    city: str
    state: str
    posted_date: date | None
    applicants: int

    @classmethod
    def from_api(cls, raw: Dict[str, Any]) -> "Job":
        # Required identifier; empty -> error
        job_id = _to_str(raw.get("jobId"))
        if not job_id:
            raise ValueError("Missing jobId in job record")

        # Title normalization
        title = _to_str(raw.get("jobTitle"))

        # Location normalization (dict or string)
        loc = raw.get("location") or {}
        if isinstance(loc, dict):
            city = _to_str(loc.get("city"))
            state = _to_str(loc.get("state")).upper()
        else:
            city, state = _parse_location_string(_to_str(loc))
            state = state.upper()

        # Date normalization
        posted_date = _parse_posted_date(raw.get("postedDate"))

        # Applicants normalization (non-negative)
        applicants = _to_int(raw.get("applicants"), default=0)
        if applicants < 0:
            applicants = 0

        return Job(
            job_id=job_id,
            title=title,
            city=city,
            state=state,
            posted_date=posted_date,
            applicants=applicants,
        )

    def to_record(self) -> Dict[str, Any]:
        """ Return a JSON-friendly dict suitable for persistence in InMemoryDB. """
        posted_date_str = self.posted_date.isoformat() if self.posted_date else ""

        return {
            "jobId": self.job_id,
            "jobTitle": self.title,
            "location": {"city": self.city, "state": self.state},
            "postedDate": posted_date_str,  # ISO 8601 string (YYYY-MM-DD) or empty
            "applicants": self.applicants,
        }
