# Hardware Triage Agent

[![CI](https://github.com/noamkgn/hardware-triage-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/noamkgn/hardware-triage-agent/actions/workflows/ci.yml)

A multi-turn assistant that triages hardware bench failures. It reads a fault report, routes it to the relevant
datasheets, playbooks and safety procedures in a curated catalog, and returns a structured, schema-validated
assessment. Every citation is checked against the documents that were actually loaded for the turn.

The repository keeps four generations side by side: `v1` (single-shot), `v2` (router + catalog), `v3` (multi-turn case
state) and `v4.1` (Hybrid RAG + Prompt Caching + On-Demand Single-Page Vision). **The Streamlit UI runs `v4.1`**
(`app/ui.py` imports `run_turn` and `start_case_v4` from `src/v4/case_agent.py`); `v1`-`v3` remain frozen baselines in
the repository, and `v4.1` is also exercised by its offline tests, the ingestion scripts and the opt-in
`tests.run_evals_v4` runner.

## Architecture

### v4.1 (`src/v4/`): Hybrid RAG + Prompt Caching + On-Demand Vision

```mermaid
flowchart TB
    subgraph OFF["Offline, deterministic ingestion (no LLM calls)"]
        PDF["data/datasheets/*.pdf"] --> ING["scripts.ingest_datasheets"]
        ING --> CARD["Component Card<br/>*.card.md"]
        ING --> CH["Table-preserving chunks<br/>*.chunks.json + manifest.json"]
        CH --> EMB["scripts.embed_datasheets<br/>dense embeddings *.embeddings.json"]
    end
    subgraph ON["Online turn: src/v4/case_agent.py::run_turn"]
        RT["Router + retrieval plan<br/>+ datasheet carry-over (as v3)"] --> HR["Hybrid RAG<br/>BM25 + dense fused by RRF"]
        HR --> PFX["Cache-ordered input<br/>A + B + B2 + C0 + C, then per-turn D-G"]
        PFX --> R1["Round 1: triage call"]
        R1 -->|"Fast-Path: Fig N named in the report<br/>pages rendered into the report, 1 call"| VAL
        R1 -->|"Agentic Pull: inspect_datasheet_pages<br/>1-2 pages, Round 2 answers"| VAL
        R1 -->|"text only, 1 call"| VAL["Grounding check + Pydantic validation"]
    end
    CARD --> PFX
    CH --> HR
    EMB --> HR
    VAL --> CS["New CaseState<br/>(no page images in history)"]
```

Each v4.1 turn (`src/v4/case_agent.py::run_turn`):

1. **Route and carry over:** same router, retrieval plan and datasheet carry-over as v3, run against an in-memory catalog
   overlay built from `data/ingested/manifest.json`.
2. **Hybrid RAG** (`src/v4/retriever.py`): Okapi BM25 over a hardware-aware tokenizer and dense cosine similarity over
   the precomputed embeddings (`text-embedding-3-small`, 512 dimensions), fused with Reciprocal Rank Fusion
   (`rrf_k = 15`, `top_k = 10`, at most 2400 tokens of excerpts). If dense retrieval is not possible the result falls
   back to BM25 and records the reason (`mode = "bm25_fallback"`); it never hides the fallback.
3. **Cache-ordered prefix** (`src/v4/prompts.py`): the model input is ordered from most to least stable. The prefix
   `A` (sticky safety SOPs), `B` (datasheet Component Card), `B2` (visual index), `C0` (constant
   `<case_history_start/>` marker) and `C` (append-only history pairs) comes first. The variable blocks come after it:
   `D` playbooks, `E` retrieved excerpts, `F` turn state and `G` the current `<user_report>`. `prompt_cache_key` is
   the case id.
4. **On-Demand Single-Page Vision** (`src/v4/vision.py`): no PDF is ever attached. When the active datasheet has figure
   pages, a compact visual index and the `inspect_datasheet_pages` tool are sent on every such turn, so the cached
   prefix never flips. **Fast-Path:** the report names "Fig N", so those pages are rendered into the report and the
   call runs with `tool_choice="none"`. **Agentic Pull:** the model may call the tool once with 1 or 2 page numbers; the
   pages are returned in a `function_call_output` and a second call answers. Rendering is capped at
   `MAX_VISION_PAGES_PER_TURN = 2` (150 DPI, `detail="high"`), and images are never stored in `CaseState` history,
   so they cannot disturb the cached prefix on later turns. Text-only turns still cost one API call.
5. **Validation:** unchanged from v3 (grounding check, then Pydantic).

`V4TurnResult.vision` is never `None`: its `reason` field states why nothing was rendered (`disabled`,
`no_datasheet`, `pdf_not_found`, `no_visual_pages`, `invalid_tool_call: ...`).

### v3 (`src/v3/`): frozen baseline (no longer run by the UI)

```mermaid
flowchart LR
    UI["Caller<br/>(the UI now runs v4.1)"] --> CS["CaseState<br/>src/v3/case_state.py"]
    CS --> R["Router<br/>(small model)"]
    R --> RP["Retrieval plan + datasheet carry-over<br/>+ sticky safety SOPs"]
    RP --> T["Grounded triage<br/>(one Responses API call)"]
    T --> V["Grounding check +<br/>Pydantic validation"]
    V --> CS
    V --> I["LLMOps & Grounding Inspector"]
    I --> UI
```

Each v3 turn (`src/v3/case_agent.py::run_turn`):

1. **Router** (`src/v2/router.py`): a small model reads the untrusted report plus a compact catalog summary and returns
   only `selected_doc_ids` and `mentioned_parts`. It never triages.
2. **Retrieval plan** (`src/v2/catalog.py`): validates router output against `data/catalog.json`, applies budgets,
   and matches safety triggers with deterministic regexes.
3. **Datasheet carry-over** (`src/v3/carry_over.py`): decides `NONE`, `NEW`, `KEPT`, `CARRIED` or `CLEARED` for the
   active datasheet, so follow-up questions keep their context.
4. **Triage**: one Responses API call with a cache-friendly input order (stable blocks first).
5. **Validation**: a grounding check rejects citations to documents that were not loaded, and Pydantic
   (`src/v2/schemas.py`) enforces the output contract.

Core properties (shared by v3 and v4.1 unless noted):

- **Multi-turn case state.** `CaseState` is a frozen, JSON-serializable Pydantic model, limited to `MAX_TURNS = 5`
  (v4.1 uses `MAX_TURNS_V4 = 10`).
  `run_turn` never mutates it: a new state is returned only after every step succeeded, so a failed turn consumes
  nothing.
- **Grounding against a catalog.** `data/catalog.json` lists 5 datasheets (PDF), 5 playbooks (Markdown) and 2 safety
  SOPs (Markdown). It is generated by `scripts/index_docs.py`, and a test fails if the committed file is stale.
- **Safety first.** Safety SOPs are triggered by deterministic patterns and stay in force for later turns of the case.
  A term that is directly negated in its own clause ("no smoke", "without sparks") does not fire, so a denial in
  turn 1 does not pin a safety SOP to the whole case. Anything less explicit ("not sure if there is smoke") still
  fires: the matcher fails safe. The schema separates diagnostic steps by kind (`SAFETY`, `ISOLATION`, `MEASUREMENT`).
- **No silent repair.** Refusals, unknown citations, unparsed responses and missing documents raise explicit errors.
  Validators strip and de-duplicate but never truncate or invent content. User input length is enforced the same way:
  a message over `MAX_USER_MESSAGE_CHARS` (4000) is rejected with an error, never cut.
- **Input isolation and API guardrails.** The user message is untrusted data inside `<user_report>` tags, and
  `sanitize_untrusted` (`src/v2/router.py`) neutralizes every structural prompt tag in it for both the router and the
  triage call. The default OpenAI client uses `DEFAULT_MAX_RETRIES = 1`, and calls have explicit timeouts (triage
  120 s, router 30 s, file upload 60 s). Schema and parse failures (`pydantic.ValidationError`) are shown as a clean
  message without a traceback, and the failed turn is not consumed.
- **OpenAI Files API cache.** Datasheet PDFs are uploaded lazily and their `file_id`s are cached in
  `.cache/file_ids.json`, keyed by the PDF's SHA-256, so an edited PDF gets a fresh upload.
  If a cached `file_id` is reported missing by OpenAI, the file is re-uploaded once (`force_refresh`) and the turn is
  retried. Under Docker this path is `/app/.cache`, mounted as a named volume.
- **Streamlit UI (runs v4.1)** with a per-case sidebar (status, tokens, estimated cost), a supported-catalog list,
  prominent safety warnings, and two sidebar toggles under "v4.1 options": **Enable On-Demand Vision** and **Use dense
  embeddings (Hybrid RAG)** (off = BM25-only retrieval). Cases are limited to `MAX_TURNS_V4 = 10` turns. Each turn has
  a **LLMOps & Grounding Inspector** showing the datasheet decision, loaded and router-selected `doc_id`s, mentioned
  parts, triggered safety rules, validation overrides, latency, token usage and cost estimate, plus:
  - **Hybrid RAG retrieval** metadata: mode, document, chunk count and IDs, approximate excerpt and card tokens,
    retrieval latency, and the fallback reason if any.
  - **On-Demand Vision** metadata: trigger mode, requested and rendered pages, DPI, detail, PNG bytes, render latency,
    or the reason vision was not triggered.
  - **Local page previews** of the inspected datasheet pages, re-rendered from the local PDF (no API call). A render
    failure is shown as a warning, never hidden.

Design rationale for v2 is in [`docs/DESIGN_CANVAS.md`](docs/DESIGN_CANVAS.md).

## Quick start

An OpenAI API key is required to run the app. Copy `.env.example` to `.env` and set `OPENAI_API_KEY`.

### Docker Compose (recommended)

```bash
cp .env.example .env        # then edit .env and set OPENAI_API_KEY
docker compose up --build
```

Open <http://127.0.0.1:8501>.

The container runs as the non-root user `appuser`, publishes the port on `127.0.0.1` only, defines a Python-based
`HEALTHCHECK` against Streamlit's health endpoint, and keeps the file-id cache in the `file-cache` named volume.
`.env` is never copied into the image; Compose injects it at runtime.

### Local (Python 3.11 venv)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then edit .env and set OPENAI_API_KEY
python -m streamlit run app/ui.py
```

`app/ui.py` adds the project root to `sys.path` itself, so no `PYTHONPATH` setting is needed. The UI runs the **v4.1**
pipeline (`src/v4/case_agent.py`; see the note at the top).

## Tests, evals and CI

Offline test suite (Windows PowerShell, from the project root):

```powershell
.venv\Scripts\python.exe -m pytest -q
```

Last verified result: **1007 passed, 1 skipped, 1 xfailed** (about 15 s). The suite needs no `.env` and makes no API
calls (`tests/conftest.py` sets a dummy `OPENAI_API_KEY` so modules import cleanly, and the OpenAI client is mocked or
injected).

Offline ingestion and embedding scripts for v4.1 (the generated files are committed under `data/ingested/`):

```powershell
.venv\Scripts\python.exe -m scripts.ingest_datasheets                 # offline: PDF -> Markdown, chunks, Component Cards, manifest
.venv\Scripts\python.exe -m scripts.embed_datasheets --dry-run        # offline: lists what would be embedded, 0 API calls
.venv\Scripts\python.exe -m scripts.embed_datasheets                  # LIVE: OpenAI embeddings calls (add --force to re-embed)
```

The live evaluation runners are **opt-in**. Their names do not start with `test_`, so `pytest` never collects them,
and they need a real `OPENAI_API_KEY` and spend API credits:

| Runner | Targets | Dataset |
| --- | --- | --- |
| `python -m tests.run_evals` | v1 single-shot agent | `data/eval_cases.json` |
| `python -m tests.run_evals_v2` | v2 agent | `data/eval_cases_v2.json` |
| `python -m tests.run_evals_v3` | v3 multi-turn agent | `data/eval_cases_v3.json` |
| `python -m tests.run_evals_v4` | v4.1 Hybrid RAG + vision | `data/eval_cases_benchmark.json` (default) |

`run_evals_v2`, `run_evals_v3` and `run_evals_v4` accept `--dry-run` to validate the dataset and list cases without any
API call. Reports are written to `runs/`, which is git-ignored. `run_evals_v4` also supports:

```powershell
.venv\Scripts\python.exe -m tests.run_evals_v4 --dry-run
.venv\Scripts\python.exe -m tests.run_evals_v4 --dataset data/eval_cases_v4_vision.json   # 4-case vision suite
.venv\Scripts\python.exe -m tests.run_evals_v4 --id bm_pca9548a_4turns --bm25-only        # ablation: no query embeddings
.venv\Scripts\python.exe -m tests.run_evals_v4 --no-vision                                # ablation: text-only v4
```

Other flags: `--id` (repeatable), `--min-rate`, `--runs-dir`, `--output`, `--reasoning-effort`,
`--router-reasoning-effort`.

Latest live v3 run (2026-12-19, `runs/eval_v3_20261219_180909.json`): 7 of 7 cases and 16 of 16 turns passed (100%),
using the default models. This is a small, focused multi-turn regression suite (datasheet carry-over, sticky safety,
scope handling, prompt injection), not a broad benchmark. That report is a local file and is not committed.

### Benchmark comparison (v3 vs v4 vs v4.1)

Computed from the four committed reports in `benchmarks/`. The first three ran the same 5-case, 12-turn dataset
(`data/eval_cases_benchmark.json`) with the same models (`gpt-6.2-sol` triage, `gpt-6-luna` router) and the same cost
assumption (`triage_uncached_at_cache_write_30m`). The last ran the separate 4-case vision dataset
(`data/eval_cases_v4_vision.json`), so it is **not** comparable to v3 on cost or tokens.

| Metric | v3 baseline | v4 Hybrid RAG | v4.1 (+ cache order + vision) | v4.1 vision suite |
| --- | --- | --- | --- | --- |
| Report file | `baseline_v3.json` | `v4_hybrid_rag.json` | `v4_1_benchmark.json` | `v4_1_vision.json` |
| Pass rate (cases) | 4/5 (80%) | 5/5 (100%) | 5/5 (100%) | 4/4 (100%) |
| Turns | 12 (11 passed) | 12 (12 passed) | 12 (12 passed) | 5 (5 passed) |
| Estimated cost (USD) | $1.5275 | $0.2459 | $0.2539 | $0.2128 |
| Cost savings vs v3 | none (baseline) | 83.9% | 83.4% | n/a (different dataset) |
| Triage input tokens | 587,186 | 74,489 | 82,417 | 76,213 |
| Cached tokens (% of triage input) | 8,242 (1.4%) | 6,144 (8.2%) | 12,507 (15.2%) | 2,294 (3.0%) |
| Combined tokens (triage + router) | 623,306 | 110,488 | 118,864 | 91,069 |
| Latency p50 / mean per turn (ms) | 14,798 / 14,001 | 8,945 / 9,372 | 9,690 / 9,865 | 10,349 / 9,780 |
| Vision triggers (turns) | n/a | n/a | 0/12 | 4/5 (1 fast-path, 3 tool-pull, 4 pages rendered) |

Notes:

- `p50` is `statistics.median` over every turn's `total_latency_ms` (router + retrieval + triage, end to end). It is
  recomputed here and differs slightly from the `p50_turn_latency_ms` field stored in the JSON files, which is not used.
  `mean` is the mean of the same values.
- "Pass rate" counts cases. "Cached tokens %" is `cached_tokens / input_tokens` of the triage calls only. Combined
  tokens are the report's `total_tokens`, which includes the router.
- Cost is an estimate from the runner's pricing assumption, not a billed amount. Each number is one run, with no
  repetitions or confidence intervals. The v3 failure is one case (`bm_pca9548a_4turns`, 1 failed turn).
- The cached share is modest in every run (1.4% to 15.2%), so the savings vs v3 come mostly from sending retrieved
  excerpts instead of the full PDF (587k vs 74k-82k triage input tokens), not from the prompt cache. v4.1 cost about
  3% more than v4 on this dataset (triage input tokens were also 11% higher), and did not trigger vision on the
  standard benchmark.
- The vision suite passed 4 of 4 cases. Vision was triggered in 4 of 5 turns, rendering pages 8, 12, 17 and 9 of the
  datasheets involved.

**CI** (`.github/workflows/ci.yml`) runs on pushes and pull requests to `main`, and on manual dispatch, with two
parallel jobs and read-only permissions:

- `test`: Python 3.11 on a clean Ubuntu runner, installs `requirements.txt`, runs `python -m pytest`.
- `docker`: builds the image, checks that it runs as `appuser`, and checks that `src.config` and `app.ui_helpers`
  import cleanly inside it (with a dummy key and no network).

## Configuration

Defined in `.env.example` and read by `src/config.py` (via `python-dotenv`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPENAI_API_KEY` | none (required) | OpenAI credentials. `src/config.py` raises if it is missing. |
| `AGENT_MODEL` | `gpt-4o-mini` | Model for the original v1 agent (`src/agent.py`). |
| `JUDGE_MODEL` | `gpt-4o-mini` | Judge model setting. |

The v2/v3 pipeline sets its models in code (`TRIAGE_MODEL = "gpt-6.2-sol"` in `src/v2/agent.py`,
`ROUTER_MODEL = "gpt-6-luna"` in `src/v2/router.py`), and the UI reads only `OPENAI_API_KEY` from the environment.
v4.1 (the pipeline the UI runs) reuses the same two models and embeds queries with `text-embedding-3-small` (512 dimensions, set in
`src/v4/retriever.py`).

## Project structure

```text
.
├── app/
│   ├── ui.py              # Streamlit UI (no triage or prompt logic)
│   └── ui_helpers.py      # View models, cost estimate, user-facing error messages
├── src/
│   ├── config.py          # .env loading (v1 settings)
│   ├── agent.py, prompts.py, schemas.py   # v1 single-shot agent
│   ├── v2/                # router, catalog, file cache, agent, schemas
│   ├── v3/                # case state, carry-over, history, router turn, case agent, prompts (frozen baseline)
│   └── v4/                # ingestion, hybrid retriever, vision, prompts, case agent (v4.1)
├── data/
│   ├── catalog.json       # document catalog (generated by scripts/index_docs.py)
│   ├── datasheets/        # PDFs
│   ├── ingested/          # v4 manifest, Markdown, chunks, Component Cards, embeddings
│   ├── playbooks/         # Markdown
│   ├── safety/            # Markdown safety SOPs
│   └── eval_cases*.json   # evaluation datasets (v1-v3, v4 benchmark, v4 vision)
├── benchmarks/            # committed eval reports behind the comparison table
├── scripts/               # index_docs.py, ingest_datasheets.py, embed_datasheets.py
├── tests/                 # offline pytest suite + opt-in run_evals*.py runners
├── docs/DESIGN_CANVAS.md
├── runs/                  # live eval reports (git-ignored)
├── Dockerfile, docker-compose.yml, .dockerignore
├── .github/workflows/ci.yml
├── .env.example
└── requirements.txt
```
