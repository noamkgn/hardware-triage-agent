from types import SimpleNamespace

import openai
import pytest
from pydantic import ValidationError

import src.agent as agent_module
from src.agent import TriageResponse, run_triage
from src.prompts import SYSTEM_PROMPT
from src.schemas import TriageResult

#SimpleNamespace: A built-in Python tool for creating a quick 'cardboard cutout' object whose fields can be accessed 
# using dot notation (like obj.beta.chat.completions.parse) — without having to write full classes.
def _make_client(parse_fn) -> SimpleNamespace:
    """Build an object shaped like client.beta.chat.completions.parse."""
    completions = SimpleNamespace(parse=parse_fn)
    return SimpleNamespace(beta=SimpleNamespace(chat=SimpleNamespace(completions=completions)))

#The purpose of _make_client is to build a fake OpenAI client that looks identical to the real one from the outside — 
# so run_triage can call client.beta.chat.completions.parse(...) without crashing and without making actual network requests.
#  It saves you from manually constructing this nested object every time, and lets you inject whatever behavior you want
#  at the end of the chain for a given test: in one case, a blocker that raises an error on any network access attempt,
#  and in another, a function that records the request and returns a fake response.

def _make_response(parsed=None, refusal=None, usage="default") -> SimpleNamespace:
    if usage == "default":
        usage = SimpleNamespace(prompt_tokens=120, completion_tokens=45)
    message = SimpleNamespace(parsed=parsed, refusal=refusal)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)

#The purpose of _make_response is to build a fake API response in the exact nested structure that OpenAI returns 
# from calling .parse(), so run_triage can extract data from it without realizing there isn't a real server behind it.

#monkeypatch: A built-in pytest fixture that temporarily replaces an object or variable in your code 
# (such as src.agent.client or src.agent.time) during the test, and automatically restores the original at the end of the test.
@pytest.fixture(autouse=True)
def block_live_api(monkeypatch):
    """Default client: any call fails loudly, so no test can reach the network."""

    def _forbidden(*args, **kwargs):
        raise RuntimeError("Live API call attempted in offline test")

    monkeypatch.setattr(agent_module, "client", _make_client(_forbidden))

#block_live_api (the outer one): Runs automatically before every test in the file and disconnects the real OpenAI client, 
# ensuring no test can accidentally reach the internet and incur costs.

# Factory Fixture (install_fake): Instead of injecting a pre-built object, the fixture returns a function that each test 
# can call with the parameters tailored to its needs ("this time return a valid response", "this time raise APITimeoutError").
@pytest.fixture
def parsed_result(valid_payload) -> TriageResult:
    return TriageResult(**valid_payload)

#The purpose of parsed_result is to provide the tests in the file with a valid, ready-to-use TriageResult object, 
#without having to rewrite TriageResult(**valid_payload) at the beginning of every test.


@pytest.fixture
def install_fake(monkeypatch):
    """Install a fake client returning `response`; returns the list of recorded kwargs."""

    def _install(response=None, raises=None) -> list[dict]: 
        calls: list[dict] = []
    # _install Receives from the test what to return or which error to raise, replaces the real OpenAI client with a fake one,
    #  and returns a list to the test that will record all calls made.
        def fake_parse(**kwargs):
            calls.append(kwargs)
            if raises is not None:
                raise raises
            return response
        # fake_parse sits in place of the real OpenAI function; every time the code calls .parse(), it records the parameters
        # that were sent, and then returns the fake response or raises the configured error.
        monkeypatch.setattr(agent_module, "client", _make_client(fake_parse))
        return calls

    return _install

#The overall purpose of install_fake is to give each test full, safe control over OpenAI's runtime behavior — 
# without accessing the live network, while simultaneously recording all requests sent to the API so they can be inspected 
# at the end of the test.

# --- input validation ---

@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_input_raises_and_does_not_call_client(install_fake, blank):
    calls = install_fake(response=_make_response())

    with pytest.raises(ValueError, match="cannot be empty"):
        run_triage(blank)

    assert calls == []


#The purpose of test_blank_input_raises_and_does_not_call_client is to ensure that run_triage stops early ("Fail Fast")
#  when given empty or whitespace-only input — raising a clear ValueError, and just as importantly, 
# not making an API call to the OpenAI client.


def test_input_whitespace_is_stripped_before_api_call(install_fake, parsed_result):
    calls = install_fake(response=_make_response(parsed=parsed_result))

    run_triage("  \n  Board resets randomly.  \t ")

    assert len(calls) == 1
    assert calls[0]["messages"][1] == {"role": "user", "content": "Board resets randomly."}

# Verify that leading and trailing whitespace is stripped from issue_description
# before it is sent as the user message to the API.


def test_guard_stub_blocks_unmocked_calls():
    # No fake installed: the autouse guard must stop the call.
    with pytest.raises(RuntimeError, match="Live API call attempted"):
        run_triage("Board resets randomly.")

#"test_guard_stub_blocks_unmocked_calls" Ensures that block_live_api indeed runs automatically and blocks any attempt 
# to call the API in a test that hasn't installed a mock.

# --- success path ---

def test_success_returns_triage_response(install_fake, parsed_result):
    install_fake(response=_make_response(parsed=parsed_result))

    response = run_triage("Board resets randomly.")

    assert isinstance(response, TriageResponse)
    assert response.result is parsed_result

# test_success_returns_triage_response Verify run_triage returns a TriageResponse wrapping the exact parsed
#  TriageResult from the API.

def test_request_wiring_defaults(install_fake, parsed_result):
    calls = install_fake(response=_make_response(parsed=parsed_result))

    run_triage("  Board resets randomly.  ")

    assert len(calls) == 1
    kwargs = calls[0]
    assert kwargs["model"] == agent_module.AGENT_MODEL
    assert kwargs["temperature"] == 0.0
    assert kwargs["timeout"] == 30.0
    assert kwargs["response_format"] is TriageResult
    assert kwargs["messages"] == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "Board resets randomly."},
    ]

# test_request_wiring_defaults Verify that run_triage makes exactly one API call and wires all default request arguments correctly:
# configured AGENT_MODEL, temperature=0.0, timeout=30.0, response_format=TriageResult,
# and messages containing SYSTEM_PROMPT followed by the user input stripped of leading/trailing whitespace.

def test_custom_temperature_and_timeout_are_passed_through(install_fake, parsed_result):
    calls = install_fake(response=_make_response(parsed=parsed_result))

    run_triage("Board resets randomly.", temperature=0.3, timeout=5.0)

    assert calls[0]["temperature"] == 0.3
    assert calls[0]["timeout"] == 5.0

# Verify that custom temperature and timeout values passed by the caller
# are forwarded directly to the API request instead of being overridden by defaults.

# --- TriageResponse metadata ---

def test_metadata_model_and_tokens(monkeypatch, install_fake, parsed_result):
    monkeypatch.setattr(agent_module, "AGENT_MODEL", "fake-model-1")
    install_fake(response=_make_response(parsed=parsed_result))

    response = run_triage("Board resets randomly.")

    assert response.model == "fake-model-1"
    assert response.prompt_tokens == 120
    assert response.completion_tokens == 45

# Verify that run_triage populates response metadata accurately:
# the configured model name and the token counts extracted from the API usage object.

def test_missing_usage_defaults_tokens_to_zero(install_fake, parsed_result):
    install_fake(response=_make_response(parsed=parsed_result, usage=None))

    response = run_triage("Board resets randomly.")

    assert response.prompt_tokens == 0
    assert response.completion_tokens == 0

# Verify that when the API response has usage=None, run_triage handles it gracefully
# and defaults both prompt_tokens and completion_tokens to 0 instead of raising an error.

def test_latency_is_measured_and_rounded(monkeypatch, install_fake, parsed_result):
    install_fake(response=_make_response(parsed=parsed_result))
    times = iter([10.0, 11.234])
    # Replace only the module-level `time` reference used by src.agent,
    # so the global time module (and pytest's own timing) is untouched.
    monkeypatch.setattr(agent_module, "time", SimpleNamespace(perf_counter=lambda: next(times)))

    response = run_triage("Board resets randomly.")

    assert response.latency_sec == 1.23

# Verify that run_triage measures API call latency using time.perf_counter
# and rounds latency_sec to 2 decimal places, using a deterministic fake clock
# scoped only to src.agent so pytest's own timing is unaffected.

# --- refusal / empty parse ---

def test_refusal_raises_value_error(install_fake):
    install_fake(response=_make_response(parsed=None, refusal="I can't help with that."))

    with pytest.raises(ValueError, match="I can't help with that."):
        run_triage("Board resets randomly.")

# Verify that when the model refuses the request (parsed=None and refusal message is set),
# run_triage raises a ValueError that preserves the model's refusal reason in the error message.

def test_missing_parsed_result_raises_value_error(install_fake):
    install_fake(response=_make_response(parsed=None, refusal=None))

    with pytest.raises(ValueError, match="did not return a valid TriageResult"):
        run_triage("Board resets randomly.")

# Verify that when the API returns neither a parsed TriageResult nor a refusal
# (parsed=None and refusal=None), run_triage raises a ValueError clearly stating
# that no valid TriageResult was returned.

def test_empty_choices_raises_value_error(install_fake):
    install_fake(response=SimpleNamespace(choices=[], usage=None))

    with pytest.raises(ValueError, match="no choices"):
        run_triage("Board resets randomly.")

# Verify that when the API response has an empty choices list, run_triage raises
# a clear ValueError instead of crashing with an IndexError.


# --- error propagation (no silent swallowing) ---

def test_api_timeout_propagates(install_fake):
    # The exception only stores the request object, so a stand-in avoids
    # importing the HTTP library directly.
    fake_request = SimpleNamespace(method="POST", url="https://example.invalid", headers={})
    error = openai.APITimeoutError(request=fake_request)
    install_fake(raises=error)

    with pytest.raises(openai.APITimeoutError):
        run_triage("Board resets randomly.")

# Verify that an openai.APITimeoutError raised by the API client propagates out of run_triage
# untouched (no silent swallowing or wrapping), using a lightweight SimpleNamespace stand-in
# for the required request object.

def test_generic_api_error_propagates(install_fake):
    install_fake(raises=RuntimeError("network down"))

    with pytest.raises(RuntimeError, match="network down"):
        run_triage("Board resets randomly.")

# Verify that unexpected or generic exceptions raised during the API call (such as a RuntimeError)
# propagate out of run_triage untouched, preserving both the original exception type and message.

def test_parsing_validation_error_propagates(install_fake):
    try:
        TriageResult.model_validate({})
    except ValidationError as exc:
        validation_error = exc
    install_fake(raises=validation_error)

    with pytest.raises(ValidationError):
        run_triage("Board resets randomly.")

# Verify that a Pydantic ValidationError raised during structured output parsing
# propagates out of run_triage untouched. A real ValidationError instance is generated
# by validating an empty dict against TriageResult since Pydantic does not support
# simple direct instantiation of ValidationError.
