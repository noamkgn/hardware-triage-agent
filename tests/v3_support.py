"""Shared offline builders for the v3 tests (not a test module; no API, no network)."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.v2.catalog import Catalog
from src.v2.router import RouterOutput
from src.v2.schemas import ModelTriageOutput

CHIP_PDF = b"%PDF-1.4 chip datasheet"
OTHER_PDF = b"%PDF-1.4 other datasheet"
SHA = {"chip": hashlib.sha256(CHIP_PDF).hexdigest(), "other": hashlib.sha256(OTHER_PDF).hexdigest()}


def doc(doc_id: str, doc_type: str, rel: str, **overrides) -> dict:
    base = {
        "doc_id": doc_id, "doc_type": doc_type, "title": f"Title {doc_id}", "manufacturer": None,
        "relative_path": rel, "sha256": "0" * 64, "page_count": None, "eligible": True,
        "ineligible_reason": None, "summary": "", "triggers": [], "part_numbers": [], "aliases": [],
        "variants": [],
    }
    base.update(overrides)
    return base


def make_root(tmp_path: Path) -> Path:
    for sub in ("safety", "playbooks", "datasheets"):
        (tmp_path / "data" / sub).mkdir(parents=True)
    (tmp_path / "data" / "safety" / "smoke.md").write_text("# Smoke SOP\nPower off first.\n", encoding="utf-8")
    (tmp_path / "data" / "playbooks" / "power.md").write_text("# Power playbook\nCheck rails.\n", encoding="utf-8")
    (tmp_path / "data" / "playbooks" / "uart.md").write_text("# UART playbook\nCheck baud.\n", encoding="utf-8")
    (tmp_path / "data" / "datasheets" / "chip.pdf").write_bytes(CHIP_PDF)
    (tmp_path / "data" / "datasheets" / "other.pdf").write_bytes(OTHER_PDF)
    return tmp_path


def make_catalog() -> Catalog:
    return Catalog.model_validate(
        {
            "schema_version": 1,
            "documents": [
                doc("playbook:power", "PLAYBOOK", "data/playbooks/power.md", triggers=["RAIL"]),
                doc("playbook:uart", "PLAYBOOK", "data/playbooks/uart.md", triggers=["UART"]),
                doc("safety:smoke", "SAFETY_SOP", "data/safety/smoke.md", triggers=["BURNING_OR_SMOKE"]),
                doc("datasheet:chip", "DATASHEET", "data/datasheets/chip.pdf", sha256=SHA["chip"],
                    page_count=4, part_numbers=["CHIP1"], variants=["CHIP1-A", "CHIP1-B"]),
                doc("datasheet:other", "DATASHEET", "data/datasheets/other.pdf", sha256=SHA["other"],
                    page_count=4, part_numbers=["OTHER1"]),
                doc("datasheet:big", "DATASHEET", "data/datasheets/big.pdf", page_count=99, eligible=False,
                    ineligible_reason="EXCEEDS_MAX_PAGES_35", part_numbers=["BIG1"]),
            ],
        }
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return make_root(tmp_path)


@pytest.fixture
def catalog() -> Catalog:
    return make_catalog()


def triage_payload(sources=(), **overrides) -> dict:
    grounded = bool(sources)
    data = {
        "outcome_type": "TRIAGE", "scope_status": "IN_SCOPE", "scope_note": None, "category": "POWER",
        "secondary_categories": [], "severity": "HIGH", "confidence": "MEDIUM", "safety_warning": None,
        "hypotheses": [{
            "statement": "Rail sags under load",
            "grounding": "DOCUMENT_GROUNDED" if grounded else "GENERAL_ENGINEERING",
            "source_doc_ids": list(sources),
        }],
        "diagnostic_steps": [{"kind": "SAFETY", "requires_power_off": True, "instruction": "Power off."}],
        "missing_info": ["Scope capture of the rail"],
    }
    data.update(overrides)
    return data


def out_of_scope_payload() -> dict:
    return {
        "outcome_type": "OUT_OF_SCOPE", "out_of_scope_domain": "BOM_SOURCING", "reason": "Sourcing.",
        "suggested_redirect": "Procurement.", "safety_warning": None,
    }


def triage_response(payload=None, usage=(1000, 200, 1200), cached=None):
    payload = payload if payload is not None else triage_payload()
    usage_obj = None
    if usage:
        details = SimpleNamespace(cached_tokens=cached) if cached is not None else None
        usage_obj = SimpleNamespace(
            input_tokens=usage[0], output_tokens=usage[1], total_tokens=usage[2], input_tokens_details=details
        )
    return SimpleNamespace(output_parsed=ModelTriageOutput.model_validate({"result": payload}), usage=usage_obj)


def router_response(ids=(), parts=(), total=300):
    usage = SimpleNamespace(input_tokens=250, output_tokens=50, total_tokens=total)
    return SimpleNamespace(
        output_parsed=RouterOutput(selected_doc_ids=list(ids), mentioned_parts=list(parts)), usage=usage
    )


class FakeClient:
    """Routes `responses.parse` by text_format; queued exceptions are raised."""

    def __init__(self, router=(), triage=(), upload_ids=("file-1", "file-2", "file-3")):
        self.router_queue = list(router)
        self.triage_queue = list(triage)
        self.upload_ids = list(upload_ids)
        self.router_calls: list[dict] = []
        self.triage_calls: list[dict] = []
        self.upload_calls: list[dict] = []
        self.responses = SimpleNamespace(parse=self._parse)
        self.files = SimpleNamespace(create=self._create)

    def _parse(self, **kwargs):
        if kwargs["text_format"] is RouterOutput:
            self.router_calls.append(kwargs)
            item = self.router_queue.pop(0)
        else:
            self.triage_calls.append(kwargs)
            item = self.triage_queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def _create(self, *, file, purpose, timeout=None, **kwargs):
        self.upload_calls.append({"purpose": purpose, "timeout": timeout})
        return SimpleNamespace(id=self.upload_ids.pop(0))
