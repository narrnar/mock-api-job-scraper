import pytest
from src.swe.db import InMemoryDB

# --- Provided Example Test ---

def test_database_save_and_upsert():
    """
    A working test to demonstrate the expected behavior of the InMemoryDB.
    This shows how to test the provided database component.
    """
    db = InMemoryDB()
    
    # 1. Initial save should insert two new jobs
    initial_jobs = [
        {"jobId": "TEST-001", "title": "Software Engineer"},
        {"jobId": "TEST-002", "title": "Data Scientist"}
    ]
    added_count = db.save_jobs(initial_jobs)
    
    assert added_count == 2, "Should return the count of newly inserted jobs."
    assert db.count() == 2, "Database should contain two jobs after initial save."
    
    # 2. A second save with an existing ID should be an update (upsert)
    updated_jobs = [
        {"jobId": "TEST-001", "title": "Senior Software Engineer"}
    ]
    added_count_after_update = db.save_jobs(updated_jobs)

    assert added_count_after_update == 0, "Should return 0 as no new jobs were inserted."
    assert db.count() == 2, "Database count should remain 2 after an update."
    
    # 3. Verify that the job was actually updated
    updated_job = db.get_job("TEST-001")
    assert updated_job is not None, "Job should still exist after update."
    assert updated_job["title"] == "Senior Software Engineer", "Job title should have been updated."


# --- Candidate-Implemented Tests ---

# TODO: Candidates should add their own tests below to cover the logic they implement.
#
# We recommend testing the following areas:
#   - Data Normalization: How your code handles various formats for locations and dates.
#   - Filtering Logic: If you implement job filtering, test that it correctly includes/excludes jobs.
#   - Error Handling: How your API client handles non-200 status codes (e.g., 404, 429, 500).
#
# Feel free to add new files for testing different parts of the system if you prefer.

from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch
from src.swe.models import Job, _parse_location_string, _parse_posted_date
from src.swe.scraper import APIClient
from src.swe.db import InMemoryDB


# --- Data Normalization Tests ---

def test_job_from_api_with_dict_location():
    """Test Job.from_api with location as a dict."""
    raw = {
        "jobId": "TEST-001",
        "jobTitle": "Software Engineer",
        "location": {"city": "San Francisco", "state": "ca"},
        "postedDate": "March 12, 2025",
        "applicants": 10
    }
    job = Job.from_api(raw)
    
    assert job.job_id == "TEST-001"
    assert job.title == "Software Engineer"
    assert job.city == "San Francisco"
    assert job.state == "CA" 
    assert job.posted_date == date(2025, 3, 12)
    assert job.applicants == 10


def test_job_from_api_with_string_location():
    """Test Job.from_api with location as a string."""
    raw = {
        "jobId": "TEST-002",
        "jobTitle": "Data Scientist",
        "location": "New York, NY",
        "postedDate": "January 1, 2024",
        "applicants": "5"
    }
    job = Job.from_api(raw)
    
    assert job.city == "New York"
    assert job.state == "NY" 
    assert job.posted_date == date(2024, 1, 1)
    assert job.applicants == 5 


def test_job_from_api_missing_jobid():
    """Test Job.from_api raises ValueError when jobId is missing."""
    raw = {
        "jobTitle": "Engineer",
        "location": {"city": "Seattle", "state": "WA"},
        "postedDate": "March 12, 2025",
        "applicants": 10
    }
    
    with pytest.raises(ValueError, match="Missing jobId"):
        Job.from_api(raw)


def test_job_from_api_empty_jobid():
    """Test Job.from_api raises ValueError when jobId is empty."""
    raw = {
        "jobId": "",
        "jobTitle": "Engineer",
        "location": {"city": "Seattle", "state": "WA"},
        "postedDate": "March 12, 2025",
        "applicants": 10
    }
    
    with pytest.raises(ValueError, match="Missing jobId"):
        Job.from_api(raw)


def test_job_from_api_invalid_date():
    """Test Job.from_api handles invalid date."""
    raw = {
        "jobId": "TEST-003",
        "jobTitle": "Engineer",
        "location": {"city": "Seattle", "state": "WA"},
        "postedDate": "Invalid Date",
        "applicants": 10
    }
    job = Job.from_api(raw)
    
    assert job.posted_date is None


def test_job_from_api_missing_date():
    """Test Job.from_api handles missing date."""
    raw = {
        "jobId": "TEST-004",
        "jobTitle": "Engineer",
        "location": {"city": "Seattle", "state": "WA"},
        "applicants": 10
    }
    job = Job.from_api(raw)
    
    assert job.posted_date is None


def test_job_from_api_negative_applicants():
    """Test Job.from_api normalizes negative applicants to 0."""
    raw = {
        "jobId": "TEST-005",
        "jobTitle": "Engineer",
        "location": {"city": "Seattle", "state": "WA"},
        "postedDate": "March 12, 2025",
        "applicants": -5
    }
    job = Job.from_api(raw)
    
    assert job.applicants == 0


def test_job_from_api_float_applicants():
    """Test Job.from_api converts float applicants to int."""
    raw = {
        "jobId": "TEST-006",
        "jobTitle": "Engineer",
        "location": {"city": "Seattle", "state": "WA"},
        "postedDate": "March 12, 2025",
        "applicants": 10.7
    }
    job = Job.from_api(raw)
    
    assert job.applicants == 10  # Should truncate float


def test_job_from_api_missing_applicants():
    """Test Job.from_api defaults applicants to 0 when missing."""
    raw = {
        "jobId": "TEST-007",
        "jobTitle": "Engineer",
        "location": {"city": "Seattle", "state": "WA"},
        "postedDate": "March 12, 2025"
    }
    job = Job.from_api(raw)
    
    assert job.applicants == 0


def test_job_to_record_serialization():
    """Test Job.to_record produces JSON-safe output."""
    job = Job(
        job_id="TEST-001",
        title="Software Engineer",
        city="San Francisco",
        state="CA",
        posted_date=date(2025, 3, 12),
        applicants=10
    )
    record = job.to_record()
    
    assert record["jobId"] == "TEST-001"
    assert record["jobTitle"] == "Software Engineer"
    assert record["location"]["city"] == "San Francisco"
    assert record["location"]["state"] == "CA"
    assert record["postedDate"] == "2025-03-12"
    assert record["applicants"] == 10


def test_job_to_record_with_none_date():
    """Test Job.to_record handles None date."""
    job = Job(
        job_id="TEST-002",
        title="Engineer",
        city="Seattle",
        state="WA",
        posted_date=None,
        applicants=5
    )
    record = job.to_record()
    
    assert record["postedDate"] == ""  # Should be empty string


def test_parse_location_string_full():
    """Test _parse_location_string with city and state."""
    city, state = _parse_location_string("San Diego, CA")
    assert city == "San Diego"
    assert state == "CA"


def test_parse_location_string_city_only():
    """Test _parse_location_string with only city."""
    city, state = _parse_location_string("Remote")
    assert city == "Remote"
    assert state == ""


def test_parse_location_string_empty():
    """Test _parse_location_string with empty string."""
    city, state = _parse_location_string("")
    assert city == ""
    assert state == ""


def test_parse_posted_date_valid():
    """Test _parse_posted_date with valid date."""
    result = _parse_posted_date("March 12, 2025")
    assert result == date(2025, 3, 12)


def test_parse_posted_date_invalid():
    """Test _parse_posted_date with invalid date."""
    result = _parse_posted_date("Invalid Date")
    assert result is None


def test_parse_posted_date_empty():
    """Test _parse_posted_date with empty string."""
    result = _parse_posted_date("")
    assert result is None


# --- Error Handling Tests ---

def test_api_client_retries_on_429():
    """Test APIClient retries on 429 status code."""
    retry_cfg = {
        "max_attempts": 3,
        "backoff_factor": 0.1,
        "status_codes": [429, 500]
    }
    client = APIClient("http://test.com", timeout=10, retry_cfg=retry_cfg)
    
    # Mock responses: 429 twice, then 200
    mock_responses = [
        Mock(status_code=429, url="http://test.com/companies"),
        Mock(status_code=429, url="http://test.com/companies"),
        Mock(status_code=200, url="http://test.com/companies", json=lambda: {"companies": ["company1"]})
    ]
    
    with patch('src.swe.scraper.requests.get', side_effect=mock_responses):
        with patch('src.swe.scraper._sleep'):  # Speed up test by mocking sleep
            result = client.fetch_company_list()
    
    assert result == ["company1"]
    assert client._request_count == 3  # Should have retried 3 times


def test_api_client_retries_on_500():
    """Test APIClient retries on 500 status code."""
    retry_cfg = {
        "max_attempts": 2,
        "backoff_factor": 0.1,
        "status_codes": [500, 502, 503, 504]
    }
    client = APIClient("http://test.com", timeout=10, retry_cfg=retry_cfg)
    
    mock_responses = [
        Mock(status_code=500, url="http://test.com/companies"),
        Mock(status_code=200, url="http://test.com/companies", json=lambda: {"companies": ["company1"]})
    ]
    
    with patch('src.swe.scraper.requests.get', side_effect=mock_responses):
        with patch('src.swe.scraper._sleep'):
            result = client.fetch_company_list()
    
    assert result == ["company1"]
    assert client._request_count == 2


def test_api_client_handles_404():
    """Test APIClient handles 404 (non-retryable)."""
    retry_cfg = {
        "max_attempts": 3,
        "backoff_factor": 0.1,
        "status_codes": [429, 500]
    }
    client = APIClient("http://test.com", timeout=10, retry_cfg=retry_cfg)
    
    mock_response = Mock(status_code=404, url="http://test.com/companies")
    
    with patch('src.swe.scraper.requests.get', return_value=mock_response):
        result = client.fetch_company_list()
    
    assert result == []  # Should return empty list, not retry
    assert client._request_count == 1 


def test_api_client_handles_network_error():
    """Test APIClient handles network errors with retries."""
    retry_cfg = {
        "max_attempts": 2,
        "backoff_factor": 0.1,
        "status_codes": [429, 500]
    }
    client = APIClient("http://test.com", timeout=10, retry_cfg=retry_cfg)
    
    import requests
    mock_responses = [
        requests.RequestException("Network error"),
        Mock(status_code=200, url="http://test.com/companies", json=lambda: {"companies": ["company1"]})
    ]
    
    with patch('src.swe.scraper.requests.get', side_effect=mock_responses):
        with patch('src.swe.scraper._sleep'):
            result = client.fetch_company_list()
    
    assert result == ["company1"]
    assert client._request_count == 2


def test_api_client_handles_invalid_json():
    """Test APIClient handles invalid JSON."""
    import json
    retry_cfg = {
        "max_attempts": 3,
        "backoff_factor": 0.1,
        "status_codes": [429, 500]
    }
    client = APIClient("http://test.com", timeout=10, retry_cfg=retry_cfg)
    
    # Mock response with invalid JSON
    mock_response = Mock(
        status_code=200,
        url="http://test.com/companies",
        json=Mock(side_effect=json.JSONDecodeError("Invalid JSON", "", 0))
    )
    
    with patch('src.swe.scraper.requests.get', return_value=mock_response):
        result = client.fetch_company_list()
    
    assert result == []  # Should return empty list on JSON error


def test_api_client_max_retries_exceeded():
    """Test APIClient gives up after max retries."""
    retry_cfg = {
        "max_attempts": 2,
        "backoff_factor": 0.1,
        "status_codes": [500]
    }
    client = APIClient("http://test.com", timeout=10, retry_cfg=retry_cfg)
    
    # Always return 500
    mock_response = Mock(status_code=500, url="http://test.com/companies")
    
    with patch('src.swe.scraper.requests.get', return_value=mock_response):
        with patch('src.swe.scraper._sleep'):
            result = client.fetch_company_list()
    
    assert result == []  # Should return empty after max retries
    assert client._request_count == 2 


# --- Database File Input/Output Tests ---

def test_db_save_and_load_from_file(tmp_path):
    """Test InMemoryDB save_to_file and load_from_file."""
    db1 = InMemoryDB()
    jobs = [
        {"jobId": "FILE-001", "jobTitle": "Engineer", "applicants": 5},
        {"jobId": "FILE-002", "jobTitle": "Manager", "applicants": 10}
    ]
    db1.save_jobs(jobs)
    
    filepath = tmp_path / "test_jobs.json"
    db1.save_to_file(filepath)
    
    # Verify file exists and is valid JSON
    assert filepath.exists()
    with open(filepath) as f:
        import json
        data = json.load(f)
        assert len(data) == 2
        assert data[0]["jobId"] == "FILE-001"
    
    # Test loading from file
    db2 = InMemoryDB()
    db2.load_from_file(filepath)
    
    assert db2.count() == 2
    assert db2.get_job("FILE-001")["jobTitle"] == "Engineer"


def test_db_load_from_nonexistent_file():
    """Test InMemoryDB.load_from_file handles missing file gracefully."""
    db = InMemoryDB()
    nonexistent = Path("/nonexistent/path/jobs.json")
    db.load_from_file(nonexistent)
    
    assert db.count() == 0  # Should remain empty


def test_db_get_all_jobs():
    """Test InMemoryDB.get_all_jobs returns all stored jobs."""
    db = InMemoryDB()
    jobs = [
        {"jobId": "ALL-001", "title": "Job 1"},
        {"jobId": "ALL-002", "title": "Job 2"}
    ]
    db.save_jobs(jobs)
    
    all_jobs = db.get_all_jobs()
    assert len(all_jobs) == 2
    job_ids = {job["jobId"] for job in all_jobs}
    assert job_ids == {"ALL-001", "ALL-002"}