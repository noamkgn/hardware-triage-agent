"""OpenAI PDF file cache for v2 (docs/DESIGN_CANVAS.md, Steps 4 and 7).

Datasheets are uploaded to the Files API lazily, the first time a run needs them.
The returned `file_id` is cached in `.cache/file_ids.json`, keyed by the PDF's
SHA-256, so an edited PDF automatically gets a fresh upload. `file_id`s never go into
`data/catalog.json`.

State is never silently repaired: a corrupt cache file, a key that disagrees with its
record, a PDF that no longer matches the catalog hash, or an upload response without
an id all raise `FileCacheError`. The OpenAI client is injected; this module does not
import `openai`, so it also needs no API key.
"""

import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from src.v2.catalog import PROJECT_ROOT, CatalogEntry

DEFAULT_UPLOAD_TIMEOUT_SEC = 60.0

# Custom exception raised for corrupt cache files, hash mismatches, missing PDFs, or unusable upload responses.
class FileCacheError(RuntimeError):
    """The cache, the PDF on disk or the upload response is in a state we refuse to guess about."""

# Strips whitespace and raises ValueError if the resulting string is empty.
def _require_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be blank.")
    return cleaned

# Immutable Pydantic model representing one cached PDF upload entry stored in file_ids.json.
class CachedFileRecord(BaseModel):
    """One cache entry, as stored in file_ids.json."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    file_id: str
    sha256: str
    doc_id: str
    filename: str
    uploaded_at: str  # UTC ISO-8601

    # Ensures all five string fields are stripped and non-blank.
    @field_validator("file_id", "sha256", "doc_id", "filename", "uploaded_at")
    @classmethod
    def text_must_not_be_blank(cls, value: str, info: Any) -> str:
        return _require_text(value, info.field_name)

    # Validates that uploaded_at is a timezone-aware ISO-8601 timestamp in UTC.
    @field_validator("uploaded_at")
    @classmethod
    def uploaded_at_is_utc_iso(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"uploaded_at is not ISO-8601: {value!r}.") from exc
        if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(None):
            raise ValueError(f"uploaded_at must be UTC: {value!r}.")
        return value

# Immutable result returned by get_or_upload, including cache_hit status and optional upload latency.
class FileCacheResult(BaseModel):
    """What `get_or_upload` returns. `upload_latency_ms` is None on a cache hit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    file_id: str
    sha256: str
    doc_id: str
    cache_hit: bool
    uploaded_at: str
    upload_latency_ms: float | None

    # Ensures file_id, sha256, doc_id, and uploaded_at are stripped and non-blank.
    @field_validator("file_id", "sha256", "doc_id", "uploaded_at")
    @classmethod
    def text_must_not_be_blank(cls, value: str, info: Any) -> str:
        return _require_text(value, info.field_name)

# Computes and returns the lowercase hex SHA-256 digest of a file on disk.
def _sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

# Persistent sha256-to-CachedFileRecord cache backed by a JSON file read fresh from disk.
class OpenAIFileCache:
    """`sha256 -> CachedFileRecord`, persisted as JSON and always read fresh from disk."""

    # Configures repo_root and cache_path, defaulting to PROJECT_ROOT and .cache/file_ids.json.
    def __init__(self, cache_path: Path | None = None, repo_root: Path | None = None) -> None:
        self.repo_root = Path(repo_root) if repo_root is not None else PROJECT_ROOT
        self.cache_path = Path(cache_path) if cache_path is not None else self.repo_root / ".cache" / "file_ids.json"

    # --- storage -------------------------------------------------------------------
    
    # Reads and validates all cache entries from disk, raising FileCacheError on corruption or key mismatch.
    def _read(self) -> dict[str, CachedFileRecord]:
        if not self.cache_path.exists():
            return {}
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise FileCacheError(f"{self.cache_path} is not valid JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise FileCacheError(f"{self.cache_path} must contain a JSON object, got {type(raw).__name__}.")
        records: dict[str, CachedFileRecord] = {}
        for key, value in raw.items():
            try:
                record = CachedFileRecord.model_validate(value)
            except ValidationError as exc:
                raise FileCacheError(f"{self.cache_path}: malformed entry for key {key!r}: {exc}") from exc
            if record.sha256 != key:
                raise FileCacheError(
                    f"{self.cache_path}: key {key!r} does not match the record's sha256 {record.sha256!r}."
                )
            records[key] = record
        return records

    # Atomically persists sorted cache records via a same-directory temp file and os.replace.
    def _write(self, records: dict[str, CachedFileRecord]) -> None:
        """Atomic write: temp file in the same directory, closed, then os.replace."""
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({k: v.model_dump() for k, v in sorted(records.items())}, indent=2) + "\n"
        tmp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", newline="\n", dir=self.cache_path.parent,
                prefix=".file_ids.", suffix=".tmp", delete=False,
            ) as tmp:
                tmp_name = tmp.name
                tmp.write(text)
            os.replace(tmp_name, self.cache_path)  # handle is closed: required on Windows
        except BaseException:
            if tmp_name is not None:
                Path(tmp_name).unlink(missing_ok=True)
            raise

    # --- public API ------------------------------------------------------------------
    
    # Verifies the datasheet on disk, returns a cached file_id on hit, or uploads and caches it on miss.
    def get_or_upload(
        self,
        entry: CatalogEntry,
        client: Any = None,
        *,
        force_refresh: bool = False,
        timeout: float = DEFAULT_UPLOAD_TIMEOUT_SEC,
    ) -> FileCacheResult:
        """Return the cached file id for a datasheet, uploading it first if needed."""
        if entry.doc_type != "DATASHEET":
            raise ValueError(f"{entry.doc_id} is a {entry.doc_type}; only datasheets are uploaded.")
        if not entry.eligible:
            raise ValueError(f"{entry.doc_id} is not eligible ({entry.ineligible_reason}).")

        root = self.repo_root.resolve()
        path = (root / entry.relative_path).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"{entry.doc_id}: relative_path {entry.relative_path!r} escapes the repo root.")
        if not path.is_file():
            raise FileCacheError(f"{entry.doc_id}: PDF not found at {path}.")
        actual = _sha256_of(path)
        if actual != entry.sha256:
            raise FileCacheError(
                f"{entry.doc_id}: file on disk has sha256 {actual} but the catalog says {entry.sha256}. "
                "Re-run scripts.index_docs."
            )

        cached = self._read().get(actual)
        if cached is not None and not force_refresh:
            return FileCacheResult(
                file_id=cached.file_id, sha256=actual, doc_id=entry.doc_id, cache_hit=True,
                uploaded_at=cached.uploaded_at, upload_latency_ms=None,
            )

        if client is None:
            raise ValueError("A client is required to upload; none was provided.")
        start = time.perf_counter()
        with path.open("rb") as f:
            response = client.files.create(file=f, purpose="user_data", timeout=timeout)
        latency_ms = (time.perf_counter() - start) * 1000

        file_id = getattr(response, "id", None)
        if not isinstance(file_id, str) or not file_id.strip():
            raise FileCacheError(f"{entry.doc_id}: upload response had no usable id.")

        record = CachedFileRecord(
            file_id=file_id, sha256=actual, doc_id=entry.doc_id, filename=path.name,
            uploaded_at=datetime.now(timezone.utc).isoformat(),
        )
        records = self._read()  # fresh read: another instance may have written meanwhile
        records[actual] = record
        self._write(records)
        return FileCacheResult(
            file_id=record.file_id, sha256=actual, doc_id=entry.doc_id, cache_hit=False,
            uploaded_at=record.uploaded_at, upload_latency_ms=latency_ms,
        )

    # Removes a single sha256 entry from the cache file, returning False without creating the file if absent.
    def invalidate(self, sha256: str) -> bool:
        """Forget one entry. False (and no file created) when there was nothing to remove."""
        if not self.cache_path.exists():
            return False
        records = self._read()
        if sha256 not in records:
            return False
        del records[sha256]
        self._write(records)
        return True


# ==============================================================================
# Missing-file detection (for the agent's "re-upload on 404" step)
# ==============================================================================

# Regex and phrase list used to recognize OpenAI missing-file errors without matching unrelated 400/404s.
_FILE_CONTEXT = re.compile(r"\bfile(?:_id)?\b|\bfile-[A-Za-z0-9]+", re.IGNORECASE)
_MISSING_PHRASES = (
    "not found", "no such", "does not exist", "doesn't exist", "could not find",
    "cannot find", "not exist", "was deleted", "has expired", "file_not_found",
)

# Returns True only when a 400/404 exception specifically indicates a missing uploaded file.
def is_missing_file_error(exc: BaseException, file_id: str | None = None) -> bool:
    """True only for a 404/400 that says an uploaded file is missing.

    Model-not-found 404s, schema 400s, auth, rate-limit and server errors are False.
    When `file_id` is given, the error text must mention that exact id.
    """
    status = getattr(exc, "status_code", None)
    if status not in (400, 404):
        return False
    text = f"{getattr(exc, 'message', '')} {getattr(exc, 'body', '')} {exc}"
    lowered = text.lower()
    has_phrase = any(phrase in lowered for phrase in _MISSING_PHRASES)
    if file_id is not None:
        target = file_id.strip()
        if not target:
            return False
        return target in text and (has_phrase or status == 404)
    return bool(_FILE_CONTEXT.search(text)) and has_phrase
