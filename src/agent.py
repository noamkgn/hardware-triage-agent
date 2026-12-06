import time
from dataclasses import dataclass
from openai import OpenAI
from src.config import AGENT_MODEL, OPENAI_API_KEY
from src.prompts import SYSTEM_PROMPT
from src.schemas import TriageResult

client = OpenAI(api_key=OPENAI_API_KEY)


@dataclass #זה כמו תווית שאחרי זה לא צריך לעשות def __init__ 
class TriageResponse:
    result: TriageResult
    model: str
    latency_sec: float
    prompt_tokens: int
    completion_tokens: int
#additional metadata on top of the result.
#dataclass and not basemodel because we create this data in python and not receive from
#LLM so we don't need heavy validation.
def run_triage(
    issue_description: str,
    temperature: float = 0.0,
    timeout: float = 30.0,
) -> TriageResponse:
    cleaned_input = issue_description.strip()
    if not cleaned_input:
        raise ValueError("issue_description cannot be empty.")
    
    #now to check the running time:
    start_time = time.perf_counter()
    response = client.beta.chat.completions.parse(
        model=AGENT_MODEL,
        temperature=temperature,
        timeout=timeout,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": cleaned_input},
        ],
        response_format=TriageResult,
    )
    latency_sec = round(time.perf_counter() - start_time, 2)

    if not response.choices:
        raise ValueError("Model returned no choices.")

    message = response.choices[0].message
    if message.refusal:
        raise ValueError(f"Model refused the request: {message.refusal}")
    if message.parsed is None:
        raise ValueError("Model did not return a valid TriageResult.")

    usage = response.usage
    return TriageResponse(
        result=message.parsed,
        model=AGENT_MODEL,
        latency_sec=latency_sec,
        prompt_tokens=usage.prompt_tokens if usage else 0,
        completion_tokens=usage.completion_tokens if usage else 0,
    )