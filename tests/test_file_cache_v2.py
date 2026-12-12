"""Offline tests for src/v2/file_cache.py (fake Files API client, no network)."""

import hashlib
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import httpx2
import openai
import pytest
from pydantic import ValidationError

from src.v2.catalog import CatalogEntry
from src.v2.file_cache import (
    CachedFileRecord,
    FileCacheError,
    FileCacheResult,
    OpenAIFileCache,
    is_missing_file_error,
)

#Fixed binary PDF test bytes and their computed SHA-256 hash, used as the baseline across most tests.
PDF_BYTES = b"%PDF-1.4 fake datasheet bytes"
PDF_SHA = hashlib.sha256(PDF_BYTES).hexdigest()


# --- Fixtures ------------------------------------------------------------------------------

# Builds a valid datasheet CatalogEntry with optional field overrides.
def make_entry(sha: str = PDF_SHA, **overrides) -> CatalogEntry:
    data = {
        "doc_id": "datasheet:chip", "doc_type": "DATASHEET", "title": "Chip",
        "manufacturer": None, "relative_path": "data/datasheets/chip.pdf", "sha256": sha,
        "page_count": 5, "eligible": True, "ineligible_reason": None, "summary": "",
        "triggers": [], "part_numbers": ["CHIP"], "aliases": [], "variants": [],
    }
    data.update(overrides)
    return CatalogEntry.model_validate(data)

# Creates a temporary repo directory containing the fake chip.pdf datasheet.
@pytest.fixture
def repo(tmp_path: Path) -> Path:
    pdf = tmp_path / "data" / "datasheets" / "chip.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(PDF_BYTES)
    return tmp_path

# Returns an OpenAIFileCache instance pointed at the temporary repo fixture.
@pytest.fixture
def cache(repo: Path) -> OpenAIFileCache:
    return OpenAIFileCache(repo_root=repo)

# Minimal fake for client.files that records create() calls, stores uploaded bytes, and returns preset IDs or raises an error.
class FakeFiles:
     # Initializes the fake with sequential IDs, an optional fixed response or error, and call/upload logs.
    def __init__(self, ids=("file-1", "file-2", "file-3"), response=None, error=None):
        self.ids = list(ids)
        self.fixed_response = response
        self.error = error
        self.calls: list[dict] = []
        self.uploaded: list[bytes] = []

    # Records purpose, timeout, binary mode, and file bytes, then raises error or returns a fake upload response.
    def create(self, *, file, purpose, timeout=None, **kwargs):
        self.calls.append({"purpose": purpose, "timeout": timeout, "binary": "b" in getattr(file, "mode", "")})
        self.uploaded.append(file.read())
        if self.error:
            raise self.error
        if self.fixed_response is not None:
            return self.fixed_response
        return SimpleNamespace(id=self.ids.pop(0))

# Builds a fake OpenAI client namespace paired with its underlying FakeFiles spy.
def make_client(**kwargs):
    files = FakeFiles(**kwargs)
    return SimpleNamespace(files=files), files

# Constructs a real OpenAI 404/400/500 SDK exception with a mock httpx Request and Response.
def api_error(cls, message, body=None):
    status = {openai.NotFoundError: 404, openai.BadRequestError: 400}.get(cls, 500)
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    return cls(message, response=httpx2.Response(status, request=request), body=body)

# Constructs a real OpenAI 401, 429, or 500 SDK exception for non-missing-file status tests.
def status_error(status: int, message: str):
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    response = httpx2.Response(status, request=request)
    cls = {401: openai.AuthenticationError, 429: openai.RateLimitError, 500: openai.InternalServerError}[status]
    return cls(message, response=response, body=None)

# Verifies the real OpenAI Files.create signature accepts file/purpose/timeout and supports purpose="user_data".
def test_fake_matches_installed_sdk_signature():
    from openai.resources.files import Files

    params = inspect.signature(Files.create).parameters
    assert {"file", "purpose", "timeout"} <= set(params)
    from typing import get_args

    from openai.types import FilePurpose

    assert "user_data" in get_args(FilePurpose)


# --- Cold miss / warm hit -----------------------------------------------------------------------

# Verifies a cold miss uploads binary PDF bytes with purpose="user_data", writes file_ids.json, and returns cache_hit=False.
def test_cold_miss_uploads_and_creates_cache(cache, repo):
    client, files = make_client()
    result = cache.get_or_upload(make_entry(), client)
    assert isinstance(result, FileCacheResult)
    assert (result.file_id, result.cache_hit, result.doc_id, result.sha256) == (
        "file-1", False, "datasheet:chip", PDF_SHA,
    )
    assert result.upload_latency_ms is not None and result.upload_latency_ms >= 0
    assert len(files.calls) == 1
    assert files.calls[0]["purpose"] == "user_data"
    assert files.calls[0]["binary"] is True
    assert files.uploaded == [PDF_BYTES]
    stored = json.loads((repo / ".cache" / "file_ids.json").read_text(encoding="utf-8"))
    assert set(stored) == {PDF_SHA}
    assert stored[PDF_SHA]["file_id"] == "file-1" and stored[PDF_SHA]["filename"] == "chip.pdf"
    CachedFileRecord.model_validate(stored[PDF_SHA])

# Confirms the default cache_path resolves to <repo_root>/.cache/file_ids.json.
def test_default_cache_path_is_under_repo_root(cache, repo):
    assert cache.cache_path == repo / ".cache" / "file_ids.json"

# Verifies a custom timeout is forwarded to client.files.create.
def test_upload_passes_timeout(cache):
    client, files = make_client()
    cache.get_or_upload(make_entry(), client, timeout=12.5)
    assert files.calls[0]["timeout"] == 12.5

# Ensures a second lookup returns the cached file_id with cache_hit=True, upload_latency_ms=None, and no extra API call.
def test_warm_hit_makes_no_api_call(cache):
    client, files = make_client()
    first = cache.get_or_upload(make_entry(), client)
    second = cache.get_or_upload(make_entry(), client)
    assert second.cache_hit is True and second.upload_latency_ms is None
    assert second.file_id == first.file_id and second.uploaded_at == first.uploaded_at
    assert len(files.calls) == 1

# Verifies a warm cache hit succeeds without passing an OpenAI client.
def test_warm_hit_needs_no_client(cache):
    client, _ = make_client()
    cache.get_or_upload(make_entry(), client)
    assert cache.get_or_upload(make_entry()).cache_hit is True

# Verifies a new OpenAIFileCache instance reads entries written by a previous instance.
def test_cache_persists_across_instances(repo):
    client, files = make_client()
    OpenAIFileCache(repo_root=repo).get_or_upload(make_entry(), client)
    again = OpenAIFileCache(repo_root=repo).get_or_upload(make_entry(), client)
    assert again.cache_hit is True and len(files.calls) == 1

# Verifies two live cache instances immediately observe each other's writes and invalidations from disk.
def test_instances_do_not_serve_stale_state(repo):
    a, b = OpenAIFileCache(repo_root=repo), OpenAIFileCache(repo_root=repo)
    client, files = make_client()
    a.get_or_upload(make_entry(), client)
    assert b.get_or_upload(make_entry()).cache_hit is True  # b sees a's write
    assert a.invalidate(PDF_SHA) is True
    with pytest.raises(ValueError, match="client is required"):
        b.get_or_upload(make_entry())  # b sees the removal too

# Confirms uploaded_at is a valid ISO-8601 timestamp with zero UTC offset.
def test_uploaded_at_is_utc_iso(cache):
    from datetime import datetime, timedelta

    client, _ = make_client()
    result = cache.get_or_upload(make_entry(), client)
    assert datetime.fromisoformat(result.uploaded_at).utcoffset() == timedelta(0)

# Raises ValueError on a cache miss when no client is provided, without creating .cache.
def test_upload_without_client_raises_value_error(cache, repo):
    with pytest.raises(ValueError, match="client is required"):
        cache.get_or_upload(make_entry())
    assert not (repo / ".cache").exists()

# Stores separate cache entries for two PDFs with different SHA-256 hashes.
def test_distinct_pdfs_get_distinct_entries(cache, repo):
    other = repo / "data" / "datasheets" / "other.pdf"
    other.write_bytes(b"%PDF other")
    other_entry = make_entry(
        hashlib.sha256(b"%PDF other").hexdigest(), doc_id="datasheet:other",
        relative_path="data/datasheets/other.pdf",
    )
    client, _ = make_client()
    cache.get_or_upload(make_entry(), client)
    cache.get_or_upload(other_entry, client)
    assert len(json.loads(cache.cache_path.read_text(encoding="utf-8"))) == 2

# Triggers a fresh upload when a PDF is modified on disk and its catalog sha256 is updated.
def test_edited_pdf_with_updated_catalog_gets_fresh_upload(cache, repo):
    client, files = make_client()
    cache.get_or_upload(make_entry(), client)
    new_bytes = PDF_BYTES + b" edited"
    (repo / "data" / "datasheets" / "chip.pdf").write_bytes(new_bytes)
    result = cache.get_or_upload(make_entry(hashlib.sha256(new_bytes).hexdigest()), client)
    assert result.cache_hit is False and result.file_id == "file-2"


# --- force_refresh / invalidate ---------------------------------------------------------------------

# Re-uploads a cached PDF when force_refresh=True and overwrites the stored file_id.
def test_force_refresh_reuploads_and_updates_cache(cache):
    client, files = make_client()
    cache.get_or_upload(make_entry(), client)
    result = cache.get_or_upload(make_entry(), client, force_refresh=True)
    assert result.cache_hit is False and result.file_id == "file-2"
    assert cache.get_or_upload(make_entry()).file_id == "file-2"
    assert len(files.calls) == 2

# Removes a cached entry via invalidate() so the next lookup performs a fresh upload.
def test_invalidate_then_reupload(cache):
    client, files = make_client()
    cache.get_or_upload(make_entry(), client)
    assert cache.invalidate(PDF_SHA) is True
    assert json.loads(cache.cache_path.read_text(encoding="utf-8")) == {}
    result = cache.get_or_upload(make_entry(), client)
    assert result.cache_hit is False and result.file_id == "file-2"

# Returns False without creating .cache when invalidate() is called before any cache file exists.
def test_invalidate_missing_cache_file_returns_false_without_creating_it(cache, repo):
    assert cache.invalidate(PDF_SHA) is False
    assert not (repo / ".cache").exists()

# Returns False and leaves file_ids.json byte-for-byte unchanged when invalidating an absent hash.
def test_invalidate_unknown_key_returns_false_and_leaves_file_untouched(cache):
    client, _ = make_client()
    cache.get_or_upload(make_entry(), client)
    before = cache.cache_path.read_text(encoding="utf-8")
    assert cache.invalidate("f" * 64) is False
    assert cache.cache_path.read_text(encoding="utf-8") == before

# Raises FileCacheError instead of silently ignoring a corrupt cache during invalidate().
def test_invalidate_on_corrupt_cache_raises(cache):
    cache.cache_path.parent.mkdir()
    cache.cache_path.write_text("{oops", encoding="utf-8")
    with pytest.raises(FileCacheError):
        cache.invalidate(PDF_SHA)


# --- Guardrails ---------------------------------------------------------------------------------------

# Rejects PLAYBOOK, SAFETY_SOP, and ineligible entries with ValueError before any upload or cache write.
@pytest.mark.parametrize(
    "overrides",
    [
        {"doc_type": "PLAYBOOK", "doc_id": "playbook:x", "relative_path": "data/playbooks/x.md"},
        {"doc_type": "SAFETY_SOP", "doc_id": "safety:x", "relative_path": "data/safety/x.md"},
        {"eligible": False, "ineligible_reason": "EXCEEDS_MAX_PAGES_35"},
    ],
)
def test_ineligible_or_wrong_type_rejected_before_anything(cache, repo, overrides):
    client, files = make_client()
    with pytest.raises(ValueError):
        cache.get_or_upload(make_entry(**overrides), client)
    assert files.calls == [] and not (repo / ".cache").exists()

# Raises FileCacheError when the datasheet file does not exist on disk.
def test_missing_pdf_raises(cache, repo):
    (repo / "data" / "datasheets" / "chip.pdf").unlink()
    client, files = make_client()
    with pytest.raises(FileCacheError, match="not found"):
        cache.get_or_upload(make_entry(), client)
    assert files.calls == []

# Raises FileCacheError when the file's SHA-256 on disk disagrees with the catalog entry.
def test_disk_vs_catalog_hash_mismatch_raises(cache, repo):
    client, files = make_client()
    with pytest.raises(FileCacheError, match="catalog says"):
        cache.get_or_upload(make_entry("a" * 64), client)
    assert files.calls == [] and not (repo / ".cache").exists()

# Verifies disk hash integrity is still enforced on warm cache hits.
def test_hash_mismatch_is_checked_even_when_cached(cache, repo):
    client, _ = make_client()
    cache.get_or_upload(make_entry(), client)
    (repo / "data" / "datasheets" / "chip.pdf").write_bytes(b"changed")
    with pytest.raises(FileCacheError, match="catalog says"):
        cache.get_or_upload(make_entry())

# Rejects relative_path values that escape repo_root with ValueError.
def test_path_escape_rejected(cache):
    client, files = make_client()
    with pytest.raises(ValueError, match="escapes"):
        cache.get_or_upload(make_entry(relative_path="../outside.pdf"), client)
    assert files.calls == []


# --- Corrupt cache state --------------------------------------------------------------------------------

# Helper returning a valid raw CachedFileRecord dictionary for corruption tests.
def good_record(**overrides) -> dict:
    data = {
        "file_id": "file-9", "sha256": PDF_SHA, "doc_id": "datasheet:chip", "filename": "chip.pdf",
        "uploaded_at": "2026-01-01T00:00:00+00:00",
    }
    data.update(overrides)
    return data

# Raises FileCacheError across 11 malformed cache payloads without calling the API or overwriting the file.
@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "",
        "[]",
        json.dumps({PDF_SHA: "file-1"}),
        json.dumps({PDF_SHA: {"file_id": "file-1"}}),
        json.dumps({PDF_SHA: good_record(file_id="  ")}),
        json.dumps({PDF_SHA: good_record(extra="x")}),
        json.dumps({PDF_SHA: good_record(uploaded_at="yesterday")}),
        json.dumps({PDF_SHA: good_record(uploaded_at="2026-01-01T00:00:00")}),  # no timezone
        json.dumps({PDF_SHA: good_record(uploaded_at="2026-01-01T00:00:00+02:00")}),  # not UTC
        json.dumps({"b" * 64: good_record()}),  # key != record.sha256
    ],
)
def test_corrupt_cache_raises_and_is_not_wiped(cache, content):
    cache.cache_path.parent.mkdir()
    cache.cache_path.write_text(content, encoding="utf-8")
    client, files = make_client()
    with pytest.raises(FileCacheError):
        cache.get_or_upload(make_entry(), client)
    assert files.calls == []
    assert cache.cache_path.read_text(encoding="utf-8") == content

# Accepts and serves a valid externally written file_ids.json entry.
def test_valid_hand_written_cache_is_used(cache):
    cache.cache_path.parent.mkdir()
    cache.cache_path.write_text(json.dumps({PDF_SHA: good_record()}), encoding="utf-8")
    result = cache.get_or_upload(make_entry())
    assert result.cache_hit is True and result.file_id == "file-9"

# Raises FileCacheError without wiping a corrupt cache file during a force_refresh.
def test_corruption_discovered_after_upload_does_not_wipe(cache):
    client, _ = make_client()
    original = cache.get_or_upload(make_entry(), client)
    cache.cache_path.write_text("{broken", encoding="utf-8")
    with pytest.raises(FileCacheError):
        cache.get_or_upload(make_entry(), client, force_refresh=True)
    assert cache.cache_path.read_text(encoding="utf-8") == "{broken"
    assert original.file_id == "file-1"


# --- Bad upload responses -----------------------------------------------------------------------------------

# Raises FileCacheError without writing to disk when the upload response lacks a valid string id.
@pytest.mark.parametrize(
    "response",
    [SimpleNamespace(id=None), SimpleNamespace(id=""), SimpleNamespace(id="   "), SimpleNamespace(), SimpleNamespace(id=123)],
)
def test_blank_or_missing_id_raises_without_writing(cache, repo, response):
    client, files = make_client(response=response)
    with pytest.raises(FileCacheError, match="no usable id"):
        cache.get_or_upload(make_entry(), client)
    assert len(files.calls) == 1
    assert not (repo / ".cache").exists()

# Lets OpenAI API errors propagate unchanged without creating a cache file.
def test_api_error_propagates_without_writing(cache, repo):
    client, _ = make_client(error=api_error(openai.BadRequestError, "bad file"))
    with pytest.raises(openai.BadRequestError):
        cache.get_or_upload(make_entry(), client)
    assert not (repo / ".cache").exists()


# --- Atomic writes ----------------------------------------------------------------------------------------------

# Confirms atomic writes leave only file_ids.json in .cache with no leftover temp files.
def test_no_temp_files_left_after_write(cache):
    client, _ = make_client()
    cache.get_or_upload(make_entry(), client)
    assert [p.name for p in cache.cache_path.parent.iterdir()] == ["file_ids.json"]

# Cleans up the temp file and preserves the previous cache intact if os.replace fails.
def test_failed_replace_cleans_up_and_keeps_old_file(cache, monkeypatch):
    client, _ = make_client()
    cache.get_or_upload(make_entry(), client)
    before = cache.cache_path.read_text(encoding="utf-8")

    def boom(*args, **kwargs):
        raise OSError("disk says no")

    monkeypatch.setattr("src.v2.file_cache.os.replace", boom)
    with pytest.raises(OSError, match="disk says no"):
        cache.get_or_upload(make_entry(), client, force_refresh=True)
    assert cache.cache_path.read_text(encoding="utf-8") == before
    assert [p.name for p in cache.cache_path.parent.iterdir()] == ["file_ids.json"]

# Automatically creates missing nested parent directories for a custom cache_path.
def test_custom_cache_path_creates_parent_dirs(repo):
    path = repo / "deep" / "nested" / "ids.json"
    client, _ = make_client()
    OpenAIFileCache(cache_path=path, repo_root=repo).get_or_upload(make_entry(), client)
    assert path.is_file()


# --- Models -----------------------------------------------------------------------------------------------------------

# Verifies CachedFileRecord and FileCacheResult strip strings, forbid extras, reject blanks, and are immutable.
def test_models_are_frozen_and_strict():
    record = CachedFileRecord(**good_record(file_id="  file-1 "))
    assert record.file_id == "file-1"
    with pytest.raises(ValidationError):
        record.file_id = "x"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        CachedFileRecord(**good_record(), unexpected=1)
    with pytest.raises(ValidationError):
        FileCacheResult(
            file_id="", sha256="a", doc_id="d", cache_hit=True, uploaded_at="t", upload_latency_ms=None
        )

# Verifies that FileCacheError inherits from RuntimeError so callers catching RuntimeError also catch cache errors.
def test_file_cache_error_is_runtime_error():
    assert issubclass(FileCacheError, RuntimeError)


# --- is_missing_file_error ----------------------------------------------------------------------------------------------

# Checks that a 404 (NotFoundError) for a missing file returns True both without a file_id and when matching file-abc is passed.
def test_file_404_is_missing_file():
    exc = api_error(openai.NotFoundError, "No such File object: file-abc", {"error": {"message": "No such File object: file-abc"}})
    assert is_missing_file_error(exc) is True
    assert is_missing_file_error(exc, "file-abc") is True

# Checks that when the error mentions file-abc but a different file_id (file-zzz) is checked, it returns False because
#  it does not match our file.
def test_file_404_for_other_id_is_not_ours():
    exc = api_error(openai.NotFoundError, "No such File object: file-abc")
    assert is_missing_file_error(exc, "file-zzz") is False

# Tests a 404 with generic wording: returns True when matching file-abc, and False when file_id is missing/blank and no
# missing-file phrase appears.
def test_file_404_with_id_but_unusual_wording():
    exc = api_error(openai.NotFoundError, "Problem with file-abc")
    assert is_missing_file_error(exc, "file-abc") is True
    assert is_missing_file_error(exc) is False  # no id to match and no missing phrase
    assert is_missing_file_error(exc, "") is False
    assert is_missing_file_error(exc, "   ") is False

# Verifies that a 400 (BadRequestError) stating a file could not be found returns True overall and for file-abc, 
# but False for file-other.
def test_missing_file_400():
    exc = api_error(openai.BadRequestError, "Could not find file with id file-abc", {"error": {"param": "input"}})
    assert is_missing_file_error(exc) is True
    assert is_missing_file_error(exc, "file-abc") is True
    assert is_missing_file_error(exc, "file-other") is False

# Checks that even when the top-level message is generic ("Invalid input"), a missing-file message inside 
# body still returns True.
def test_missing_file_detected_from_body_only():
    exc = api_error(openai.BadRequestError, "Invalid input", {"error": {"message": "File file-abc does not exist."}})
    assert is_missing_file_error(exc, "file-abc") is True
    assert is_missing_file_error(exc) is True

# Ensures a 404 for a missing model is not treated as a missing file (False), even when file-abc is passed.
def test_model_404_is_not_a_missing_file():
    exc = api_error(openai.NotFoundError, "The model `gpt-6-luna` does not exist or you do not have access to it.")
    assert is_missing_file_error(exc) is False
    assert is_missing_file_error(exc, "file-abc") is False

# Ensures a 400 caused by an invalid response_format schema returns False rather than being misclassified as a missing file.
def test_schema_400_is_not_a_missing_file():
    exc = api_error(openai.BadRequestError, "Invalid schema for response_format 'RouterOutput': additionalProperties is required.")
    assert is_missing_file_error(exc) is False
    assert is_missing_file_error(exc, "file-abc") is False

# Checks that a 400 mentioning file (unsupported file type) without missing-file wording returns False.
def test_generic_400_mentioning_file_without_missing_wording():
    exc = api_error(openai.BadRequestError, "Unsupported file type for input_file.")
    assert is_missing_file_error(exc) is False

# Parametrizes over 401, 429, and 500 to confirm those status codes always return False, even if the 
# text mentions a missing file.
@pytest.mark.parametrize("status", [401, 429, 500])
def test_other_statuses_are_never_missing_file(status):
    exc = status_error(status, "No such File object: file-abc")
    assert is_missing_file_error(exc) is False
    assert is_missing_file_error(exc, "file-abc") is False

# Verifies that non-SDK Python exceptions (ValueError, FileNotFoundError) always return False.
def test_non_api_exceptions_are_false():
    assert is_missing_file_error(ValueError("No such file: file-abc")) is False
    assert is_missing_file_error(FileNotFoundError("file-abc")) is False
