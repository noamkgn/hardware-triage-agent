from openai import OpenAI
from src.config import AGENT_MODEL, OPENAI_API_KEY
from src.prompts import SYSTEM_PROMPT
from src.schemas import TriageResult

client = OpenAI(api_key=OPENAI_API_KEY)


def run_triage(issue_description: str) -> TriageResult:
    response = client.beta.chat.completions.parse(
        model=AGENT_MODEL,
        temperature=0,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": issue_description},
        ],
        response_format=TriageResult,
    )

    result = response.choices[0].message.parsed
    if result is None:
        raise ValueError("Model did not return a valid TriageResult.")

    return result