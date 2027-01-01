"""Offline integration tests for v4 vision in `run_turn` (Fast-Path, Agentic Pull, cache prefix).

Zero live API calls: a scripted fake client plays the model. The real PCA9548A PDF is rendered for real
(pymupdf, in memory), so page numbers come from the real visual index (Fig 7 is on page 8).
"""

import json
from types import SimpleNamespace

import pytest
from openai.types.responses import ResponseInputItemParam
from pydantic import TypeAdapter

from src.v2.agent import AgentError
from src.v2.catalog import PROJECT_ROOT, load_catalog
from src.v4 import case_agent
from src.v4.case_agent import INSPECT_DATASHEET_PAGES_TOOL, run_turn, start_case_v4
from src.v4.ingestion import load_manifest
from src.v4.prompts import CASE_HISTORY_START
from tests import run_evals_v4
from tests.test_agent_v4 import content_text, embed, texts
from tests.v3_support import FakeClient, router_response, triage_payload, triage_response

MANIFEST = load_manifest(PROJECT_ROOT / "data" / "ingested" / "manifest.json")
CATALOG = load_catalog(PROJECT_ROOT / "data" / "catalog.json")
PCA = "datasheet:pca9548a"
FIG7 = "Check Fig 7 on the PCA9548A: what is the pass gate voltage at 3.3 V supply?"
PLAIN = "PCA9548A channel 3 is stuck low. Which pin is RESET?"
CURVE = "What does the pass gate voltage curve look like versus supply voltage?"
MARKER = {"role": "user", "content": [{"type": "input_text", "text": CASE_HISTORY_START}]}


def triage():
    return triage_response(triage_payload(sources=(PCA,)))


def turn(state, message, client, **kwargs):
    kwargs.setdefault("embed_query", embed)
    kwargs.setdefault("manifest", MANIFEST)
    return run_turn(state, message, CATALOG, client, PROJECT_ROOT, **kwargs)


def usage(inp, out, total, cached, reasoning):
    return SimpleNamespace(
        input_tokens=inp, output_tokens=out, total_tokens=total,
        input_tokens_details=SimpleNamespace(cached_tokens=cached),
        output_tokens_details=SimpleNamespace(reasoning_tokens=reasoning),
    )


def tool_call_response(arguments, *, name="inspect_datasheet_pages", call_id="call_1", response_id="resp_1", extra=()):
    calls = [SimpleNamespace(type="function_call", name=name, arguments=arguments, call_id=call_id)]
    calls += [SimpleNamespace(type="function_call", name=name, arguments=arguments, call_id=c) for c in extra]
    return SimpleNamespace(id=response_id, output=calls, output_parsed=None, usage=usage(1000, 200, 1200, 100, 50))


def round_two_response():
    response = triage()
    response.usage = usage(500, 100, 600, 300, 20)
    return response


def pull_client(r1):
    return FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[r1, round_two_response()])


# --------------------------------------------------------------------------- #
# Text-only, Fast-Path, disabled
# --------------------------------------------------------------------------- #

def test_text_only_turn_is_one_call_with_tools_on_auto():
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[triage()])
    result = turn(start_case_v4("c"), PLAIN, client)
    assert len(client.triage_calls) == 1
    call = client.triage_calls[0]
    assert call["tools"] == [INSPECT_DATASHEET_PAGES_TOOL] and call["tool_choice"] == "auto"
    assert call["parallel_tool_calls"] is False
    dumped = json.dumps(call["input"])
    assert "input_image" not in dumped and "input_file" not in dumped
    assert any(t.startswith("<datasheet_visual_index") for t in texts(call))
    assert result.vision.triggered is False and result.vision.trigger_mode == "none" and result.vision.doc_id == PCA


def test_tool_schema_is_strict_and_takes_pages_only():
    tool = INSPECT_DATASHEET_PAGES_TOOL
    assert tool["type"] == "function" and tool["name"] == "inspect_datasheet_pages" and tool["strict"] is True
    assert tool["parameters"]["required"] == ["pages"] and tool["parameters"]["additionalProperties"] is False
    assert list(tool["parameters"]["properties"]) == ["pages"]
    assert tool["parameters"]["properties"]["pages"]["items"] == {"type": "integer"}


def test_fast_path_attaches_image_to_the_user_report_with_one_call():
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[triage()])
    result = turn(start_case_v4("c"), FIG7, client)
    assert len(client.triage_calls) == 1
    call = client.triage_calls[0]
    assert call["tool_choice"] == "none" and call["tools"] == [INSPECT_DATASHEET_PAGES_TOOL]
    last = call["input"][-1]
    assert last["role"] == "user" and last["content"][0]["type"] == "input_text"
    images = [item for item in last["content"] if item["type"] == "input_image"]
    assert len(images) == 1 and images[0]["detail"] == "high"
    assert images[0]["image_url"].startswith("data:image/png;base64,")
    assert sum("input_image" in json.dumps(m) for m in call["input"]) == 1  # only block G carries it
    assert "input_file" not in json.dumps(call["input"])
    vision = result.vision
    assert vision.triggered and vision.trigger_mode == "fast_path" and vision.rendered_pages == (8,)
    assert vision.requested_pages == (8,) and vision.total_png_bytes > 0 and vision.render_latency_ms >= 0
    TypeAdapter(list[ResponseInputItemParam]).validate_python(call["input"])


def test_fast_path_ignores_figures_the_datasheet_does_not_have():
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[triage()])
    result = turn(start_case_v4("c"), "What about Figure 999 on the PCA9548A?", client)
    assert client.triage_calls[0]["tool_choice"] == "auto" and result.vision.trigger_mode == "none"


def test_disabled_vision_is_plain_text_even_with_an_explicit_figure():
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[triage()])
    result = turn(start_case_v4("c"), FIG7, client, enable_vision=False)
    call = client.triage_calls[0]
    assert "tools" not in call and "tool_choice" not in call and "parallel_tool_calls" not in call
    dumped = json.dumps(call["input"])
    assert "input_image" not in dumped and "datasheet_visual_index" not in dumped
    assert result.vision.triggered is False and result.vision.reason == "disabled"


def test_no_datasheet_turn_has_no_tools():
    client = FakeClient(router=[router_response()], triage=[triage_response()])
    result = turn(start_case_v4("c"), "Board does not boot, no idea why.", client)
    assert "tools" not in client.triage_calls[0]
    assert result.vision.reason == "no_datasheet" and result.vision.doc_id is None


# --------------------------------------------------------------------------- #
# Agentic Pull
# --------------------------------------------------------------------------- #

def test_agentic_pull_runs_two_rounds_and_sums_usage():
    client = pull_client(tool_call_response('{"pages": [8]}'))
    result = turn(start_case_v4("case-pull"), CURVE, client)
    assert len(client.triage_calls) == 2
    first, second = client.triage_calls
    assert first["tool_choice"] == "auto" and first["parallel_tool_calls"] is False

    assert second["previous_response_id"] == "resp_1" and second["tool_choice"] == "none"
    assert second["tools"] == [INSPECT_DATASHEET_PAGES_TOOL] and second["instructions"] == first["instructions"]
    assert second["prompt_cache_key"] == "case-pull" and second["timeout"] == first["timeout"]
    assert second["model"] == first["model"] and second["reasoning"] == first["reasoning"]
    (item,) = second["input"]
    assert item["type"] == "function_call_output" and item["call_id"] == "call_1"
    image = next(part for part in item["output"] if part["type"] == "input_image")
    assert image["detail"] == "high" and image["image_url"].startswith("data:image/png;base64,")
    assert item["output"][0]["type"] == "input_text"
    TypeAdapter(list[ResponseInputItemParam]).validate_python(second["input"])

    record = result.record
    assert (record.input_tokens, record.output_tokens, record.total_tokens) == (1500, 300, 1800)
    assert (record.cached_tokens, record.reasoning_tokens) == (400, 70)
    assert record.router_total_tokens == 300 and record.combined_total_tokens == 2100
    assert result.state.total_tokens == 2100
    assert record.triage_latency_ms > 0 and record.total_latency_ms >= record.triage_latency_ms

    vision = result.vision
    assert vision.triggered and vision.trigger_mode == "tool_pull" and vision.rendered_pages == (8,)
    assert vision.requested_pages == (8,) and vision.total_png_bytes > 0 and vision.reason is None


def test_agentic_pull_renders_at_most_two_pages():
    client = pull_client(tool_call_response('{"pages": [8, 12, 17]}'))
    result = turn(start_case_v4("c"), CURVE, client)
    (item,) = client.triage_calls[1]["input"]
    assert sum(part["type"] == "input_image" for part in item["output"]) == 2
    assert result.vision.rendered_pages == (8, 12) and result.vision.requested_pages == (8, 12, 17)


def test_second_tool_call_gets_its_own_output_so_no_call_id_dangles():
    client = pull_client(tool_call_response('{"pages": [8]}', extra=("call_2",)))
    turn(start_case_v4("c"), CURVE, client)
    outputs = client.triage_calls[1]["input"]
    assert [o["call_id"] for o in outputs] == ["call_1", "call_2"]
    assert all(o["type"] == "function_call_output" for o in outputs)
    assert not any(part["type"] == "input_image" for part in outputs[1]["output"])


@pytest.mark.parametrize(
    ("arguments", "name"),
    [
        ('{"pages": [999]}', "inspect_datasheet_pages"),
        ('{"pages": [0]}', "inspect_datasheet_pages"),
        ('{"pages": [true]}', "inspect_datasheet_pages"),
        ('{"pages": ["8"]}', "inspect_datasheet_pages"),
        ('{"pages": []}', "inspect_datasheet_pages"),
        ('{"pages": 8}', "inspect_datasheet_pages"),
        ('{"page": [8]}', "inspect_datasheet_pages"),
        ('[8]', "inspect_datasheet_pages"),
        ("not json {", "inspect_datasheet_pages"),
        ('{"pages": [8]}', "read_file"),
    ],
)
def test_bad_tool_calls_do_not_crash_and_send_an_error_output(arguments: str, name: str):
    client = pull_client(tool_call_response(arguments, name=name))
    result = turn(start_case_v4("c"), CURVE, client)
    assert len(client.triage_calls) == 2
    second = client.triage_calls[1]
    assert second["tool_choice"] == "none" and second["previous_response_id"] == "resp_1"
    (item,) = second["input"]
    assert item["call_id"] == "call_1" and [p["type"] for p in item["output"]] == ["input_text"]
    assert "1 to " in item["output"][0]["text"]  # tells the model the valid page range
    assert result.vision.triggered is False and result.vision.trigger_mode == "none"
    assert result.vision.reason.startswith("invalid_tool_call") and result.vision.rendered_pages == ()
    assert result.record.outcome.outcome_type == "TRIAGE"


def test_round_two_without_parsed_output_raises_and_keeps_state():
    empty = SimpleNamespace(output_parsed=None, usage=None, output=[], id="r2", status="incomplete")
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[tool_call_response('{"pages": [8]}'), empty])
    state = start_case_v4("c")
    with pytest.raises(AgentError):
        turn(state, CURVE, client)
    assert state.turn_count == 0


# --------------------------------------------------------------------------- #
# Prompt-cache prefix
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("first_turn", ["fast_path", "tool_pull"])
def test_prefix_and_tools_are_stable_and_images_never_enter_history(first_turn: str):
    if first_turn == "fast_path":
        triage_queue = [triage(), triage()]
        message = FIG7
    else:
        triage_queue = [tool_call_response('{"pages": [8]}'), round_two_response(), triage()]
        message = CURVE
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"]), router_response()], triage=triage_queue)
    r1 = turn(start_case_v4("case-stable"), message, client)
    assert r1.vision.triggered
    r2 = turn(r1.state, "The downstream line still reads 0 V after the reset pulse.", client)
    assert r2.vision.triggered is False

    t1 = client.triage_calls[0]
    t2 = client.triage_calls[-1]
    cut = t1["input"].index(MARKER) + 1
    assert t2["input"].index(MARKER) + 1 == cut
    assert any(content_text(m).startswith("<datasheet_visual_index") for m in t1["input"][:cut])
    assert json.dumps(t1["input"][:cut]) == json.dumps(t2["input"][:cut])  # A + B + B2 + C0 byte-identical
    assert t1["instructions"] == t2["instructions"] and t1["tools"] == t2["tools"]
    assert t1["parallel_tool_calls"] is t2["parallel_tool_calls"] is False

    history = t2["input"][cut : cut + 2]
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert "data:image" not in json.dumps(t2["input"]) and "input_image" not in json.dumps(t2["input"])
    assert t2["tool_choice"] == "auto"


# --------------------------------------------------------------------------- #
# PDF errors
# --------------------------------------------------------------------------- #

def test_missing_pdf_falls_back_to_text_only(monkeypatch: pytest.MonkeyPatch):
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("no pdf")

    monkeypatch.setattr(case_agent, "resolve_pdf_path", missing)
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[triage()])
    result = turn(start_case_v4("c"), FIG7, client)
    call = client.triage_calls[0]
    assert "tools" not in call and "datasheet_visual_index" not in json.dumps(call["input"])
    assert "input_image" not in json.dumps(call["input"])
    assert result.vision == case_agent.V4VisionMeta(
        triggered=False, trigger_mode="none", doc_id=PCA, reason="pdf_not_found"
    )


def test_path_traversal_in_the_manifest_is_not_swallowed():
    evil = MANIFEST.get(PCA).model_copy(update={"source_pdf": "../outside.pdf"})
    manifest = MANIFEST.model_copy(update={"documents": tuple(evil if d.doc_id == PCA else d for d in MANIFEST.documents)})
    client = FakeClient(router=[router_response([PCA], ["PCA9548A"])], triage=[triage()])
    state = start_case_v4("c")
    with pytest.raises(ValueError, match="must not contain"):
        turn(state, PLAIN, client, manifest=manifest)
    assert client.triage_calls == [] and state.turn_count == 0


# --------------------------------------------------------------------------- #
# Prompt text and eval runner
# --------------------------------------------------------------------------- #

def test_instructions_describe_vision_rules_and_stay_static():
    from src.v4.prompts import build_v4_instructions

    text = build_v4_instructions()
    for needle in (
        "never attached", "inspect_datasheet_pages", "<datasheet_visual_index>", "approximate",
        "Do NOT call it", "do NOT guess or extrapolate", "never a chunk_id", "missing_info",
    ):
        assert needle in text, needle
    assert "NOT rendered" not in text and build_v4_instructions() == text


def test_eval_runner_records_vision_and_counts_it():
    case = {
        "id": "vis", "group": "g", "must_pass": True, "max_turns": 2,
        "turns": [
            {"message": FIG7, "expect": {"outcome_type": "TRIAGE", "datasheet_decision": "NEW"}},
            {"message": CURVE, "expect": {"outcome_type": "TRIAGE", "datasheet_decision": "CARRIED"}},
        ],
    }
    client = FakeClient(
        router=[router_response([PCA], ["PCA9548A"]), router_response()],
        triage=[triage(), tool_call_response('{"pages": [8]}'), round_two_response()],
    )
    record = run_evals_v4.run_case(
        case, CATALOG, client, project_root=PROJECT_ROOT, turn_kwargs={"manifest": MANIFEST, "embed_query": embed}
    )
    assert record["status"] == "PASS"
    assert [t["vision"]["trigger_mode"] for t in record["turns"]] == ["fast_path", "tool_pull"]
    assert record["vision_turns_triggered"] == 2 and record["vision_fast_path_turns"] == 1
    assert record["vision_tool_pull_turns"] == 1 and record["vision_pages_rendered"] == 2
    assert run_evals_v4.vision_summary(None) == "none"
    assert run_evals_v4.vision_summary(result_meta := case_agent.V4VisionMeta(
        triggered=True, trigger_mode="fast_path", rendered_pages=(8, 12))) == "fast_path/p8+p12"
    assert result_meta.triggered


def test_eval_runner_no_vision_flag_and_dry_run(capsys):
    assert run_evals_v4.parse_args([]).no_vision is False
    assert run_evals_v4.parse_args(["--no-vision"]).no_vision is True
    for argv in (["--dry-run"], ["--dry-run", "--no-vision"]):
        assert run_evals_v4.main(argv) == 0
    assert "5 case(s) selected" in capsys.readouterr().out


def test_eval_runner_main_passes_enable_vision_and_writes_vision_totals(tmp_path):
    seen: list[bool] = []

    def fake_turn(state, message, catalog, client, project_root, **kwargs):
        seen.append(kwargs["enable_vision"])
        return run_turn(state, message, catalog, client, project_root, **kwargs)

    for flag, expected in (([], True), (["--no-vision"], False)):
        seen.clear()
        client = FakeClient(router=[router_response([PCA], ["PCA9548A"])] * 6, triage=[triage()] * 12)
        out = tmp_path / f"report{expected}.json"
        run_evals_v4.main(
            ["--id", "bm_pca9548a_4turns", "--output", str(out), *flag],
            client=client, catalog=CATALOG, manifest=MANIFEST, turn_fn=fake_turn,
        )
        report = json.loads(out.read_text(encoding="utf-8"))
        assert set(seen) == {expected} and report["config"]["enable_vision"] is expected
        assert set(report["vision"]) == {
            "vision_turns_triggered", "vision_fast_path_turns", "vision_tool_pull_turns", "vision_pages_rendered"
        }
