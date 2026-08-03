# Cross-Border Investment Decision Workflow

**Course:** YZV 445E — Artificial Intelligence Project (ITU, Spring 2025-26)

---

## Table of Contents

1. [What This Project Does](#1-what-this-project-does)
2. [Architecture Overview](#2-architecture-overview)
3. [Design Patterns Implemented](#3-design-patterns-implemented)
4. [Repository Layout](#4-repository-layout)
5. [Prerequisites & Setup](#5-prerequisites--setup)
6. [Running the Pipeline — Step by Step](#6-running-the-pipeline--step-by-step)
7. [Experiment Configurations](#7-experiment-configurations)
8. [Understanding the Results](#8-understanding-the-results)
9. [Code Guide for Teammates](#9-code-guide-for-teammates)
10. [Knowledge Base Reference](#10-knowledge-base-reference)
11. [User Stories Reference](#11-user-stories-reference)
12. [Troubleshooting](#12-troubleshooting)

---

## 1. What This Project Does

A fund manager at a European private equity firm receives cross-border equity investment proposals — solar farms in Turkey, wind parks in Germany, EV charging networks in the US. The decision is complex: it requires financial due diligence, multi-jurisdiction legal review, and institutional memory of past deals.

This project implements a **LangGraph-based multi-agent system** that automates that decision workflow end-to-end. Given a natural-language deal proposal (a "user story"), the system:

1. **Guards the input** against prompt injection attacks.
2. **Plans** which specialist agents are needed.
3. Runs a **Financial Analyst** agent with agentic RAG (iterative retrieval) over financial and market-intelligence KBs.
4. Runs a **Legal Officer** agent that selects jurisdiction-appropriate knowledge bases and retrieves relevant regulations.
5. **Synthesizes** all findings into a structured verdict: `APPROVE`, `APPROVE_WITH_CONDITIONS`, `REJECT`, or `INSUFFICIENT_INFO`.
6. **Guards the output** (validates citations, confidence floors, PII, required fields).
7. **Writes episodic memory** — the deal is recorded as a structured entry for future retrieval.

The final verdict contains: decision, confidence score (0–1), risk score (0–100), rationale, top risks, required conditions, citations to specific KB documents, and similar past deals.

---

## 2. Architecture Overview

```
                         ┌─────────────────────────────────────┐
  deal_input JSON ──────▶│        input_guardrail              │
                         │  (injection detection, field check) │
                         └──────────────┬──────────────────────┘
                                        │  blocked ──▶ END
                                        │  continue
                         ┌──────────────▼──────────────────────┐
                         │          manager_plan               │
                         │  (memory read + specialist routing) │
                         └──────┬───────────────────┬──────────┘
                                │  Send(parallel)   │
                   ┌────────────▼──┐         ┌──────▼──────────────┐
                   │  financial_   │         │   legal_officer      │
                   │  analyst      │         │   (jurisdiction KB   │
                   │  (agentic RAG │         │    routing + RAG)    │
                   │   ReAct loop) │         └──────┬───────────────┘
                   └────────────┬──┘                │
                                └────────┬──────────┘
                                         │  (both converge)
                         ┌───────────────▼─────────────────────┐
                         │       manager_synthesize            │
                         │  (final verdict + memory write)     │
                         └───────────────┬─────────────────────┘
                                         │
                         ┌───────────────▼─────────────────────┐
                         │       output_guardrail              │
                         │  (citation check, PII, confidence)  │
                         └──────┬───────────────────┬──────────┘
                                │ pass              │ retry (max 1x)
                               END         manager_synthesize (loop)
```

**Key properties:**
- Financial Analyst and Legal Officer run **in parallel** (LangGraph `Send` API).
- Both write to the shared state "blackboard" with additive reducers (`operator.add` for `agent_traces`).
- The output guardrail can trigger one retry of manager_synthesize (with violations injected into context).
- Memory is read before planning and written after synthesis — but never during a guardrail retry.

---

## 3. Design Patterns Implemented

| Pattern | Where | What it does |
|---|---|---|
| **Multi-Agent Collaboration** | `graph/builder.py`, `graph/routing.py` | Manager orchestrates Financial Analyst + Legal Officer via hub-and-spoke topology; parallel dispatch via LangGraph `Send` |
| **Agentic RAG** | `graph/nodes/financial_analyst.py` | ReAct loop: up to 4 retrieval rounds; LLM decides after each round whether to stop or query a different KB |
| **Episodic Memory** | `memory/memory_manager.py`, `memory/episode_writer.py` | Read: metadata-filtered + semantic search on past deal KBs. Write: new `.md` file → Chroma incremental add. Forget: frontmatter `superseded: true` flag |
| **Guardrails** | `guardrails/input_rules.py`, `guardrails/output_rules.py` | Input: regex injection detection. Output: citation existence, confidence floor, PII scan, field validation |

---

## 4. Repository Layout

```

├── run.py                          # Entry point (run from this directory)
├── p208.d2                         # Architecture diagram source
├── p208.svg                        # Rendered diagram
│
├── deal_eval/                      # Main package
│   ├── config.py                   # Settings (env), GraphConfig (YAML-driven), LLM factory
│   ├── schemas.py                  # Pydantic: DealInput, Verdict, RunMetrics, Citation
│   ├── state.py                    # LangGraph TypedDict state with operator.add reducer
│   ├── utils.py                    # parse_json() — strips markdown fences, extracts JSON
│   ├── cli.py                      # Click CLI: index / run / bench commands
│   │
│   ├── retrieval/
│   │   ├── kb_registry.py          # KB metadata + DocRegistry (citation existence checker)
│   │   ├── chroma_client.py        # Chroma vectorstore factory (cached per KB)
│   │   ├── indexer.py              # Reads .md files, chunks, embeds, stores in Chroma
│   │   └── retriever.py            # retrieve() with metadata filters; format_chunks_for_prompt()
│   │
│   ├── metrics/
│   │   ├── tracker.py              # MetricsTracker singleton; llm_invoke() wrapper
│   │   └── reporter.py             # Console summary, CSV writer, 5.12 summary table
│   │
│   ├── guardrails/
│   │   ├── input_rules.py          # Regex injection detection + field validation
│   │   └── output_rules.py         # Citation check, confidence floor, PII, required fields
│   │
│   ├── memory/
│   │   ├── memory_manager.py       # read_memory() — structured + semantic search
│   │   └── episode_writer.py       # write_record(), write_case(), maybe_supersede()
│   │
│   ├── prompts/
│   │   ├── manager.py              # MANAGER_PLAN_PROMPT, MANAGER_SYNTHESIZE_PROMPT
│   │   ├── financial.py            # FINANCIAL_REACT_PROMPT, FINANCIAL_SYNTHESIZE_PROMPT
│   │   └── legal.py                # LEGAL_REACT_PROMPT, LEGAL_SYNTHESIZE_PROMPT
│   │
│   └── graph/
│       ├── builder.py              # build_graph(config) — assembles LangGraph
│       ├── routing.py              # Conditional edge functions
│       └── nodes/
│           ├── input_guardrail.py  # Node: injection check
│           ├── manager_plan.py     # Node: memory read + specialist routing
│           ├── financial_analyst.py# Node: agentic RAG financial due diligence
│           ├── legal_officer.py    # Node: jurisdiction-routed legal review
│           ├── manager_synthesize.py # Node: verdict synthesis + memory write
│           ├── output_guardrail.py # Node: output validation (max 1 retry)
│           └── manager_solo.py     # Node: single-agent baseline (exp1-3)
│
├── experiments/
│   ├── run_experiment.py           # Batch harness: loops configs × stories × repeats
│   └── configs/
│       ├── exp01_baseline.yaml              # Single agent, no retrieval
│       ├── exp05_no_memory.yaml             # Multi-agent agentic RAG, no memory
│       ├── exp06_full_stack.yaml            # FULL SYSTEM (reference)
│       ├── exp08_no_guardrails.yaml         # Ablation: guardrails disabled
│       ├── exp09_always_all_kbs.yaml        # Ablation: legal queries all KBs always
│       ├── exp10_fair_baseline.yaml         # Fair single-agent: condensed context injected
│       ├── exp11_multiagent_simple_rag.yaml # Ablation: multi-agent without agentic RAG loop
│       └── exp12_no_financial_loop.yaml     # Ablation: financial Round 1 only, selective legal
│
└── data/
    ├── user_stories/
    │   └── stories.json            # 25 evaluation queries with ground truth
    ├── kbs/                        # Markdown knowledge base documents
    │   ├── kb_financials/          # Target-company financials + sector benchmarks (16 docs)
    │   ├── kb_market_intel/        # Sector reports and market data (10 docs)
    │   ├── kb_law_EU/              # EU regulations (12 docs)
    │   ├── kb_law_TR/              # Turkish law (12 docs)
    │   ├── kb_law_US/              # US law (10 docs)
    │   ├── kb_past_deals_cases/    # Rich episodic case studies (13 docs, seed)
    │   └── kb_past_deals_records/  # Short structured deal records (19 docs, seed)
    └── chroma/                     # Chroma vector store (auto-generated, gitignored)
        └── registry.json           # Doc-ID lookup table for citation validation
```

---

## 5. Prerequisites & Setup

### 5.1 System requirements

- Python 3.13
- [uv](https://docs.astral.sh/uv/) package manager (used repo-wide)
- An OpenAI API key (for GPT-4o / embeddings) **or** an Anthropic API key (for Claude)

### 5.2 Install dependencies

From the repo root:

```bash
uv sync
```

This creates `.venv/` in the repo root and installs all dependencies from `pyproject.toml`.

> **Note:** If you have a conda environment active, uv will print a warning about `VIRTUAL_ENV` mismatch. This is harmless — uv ignores conda's env and uses its own `.venv`.

### 5.3 Create your `.env` file

```bash
cd cross-border-investment-agents
cp .env.example .env
```

Then edit `.env`:

```env
# Required — choose one provider
LLM_PROVIDER=openai
LLM_MODEL=gpt-4o-mini
LLM_API_KEY=sk-...your-key-here...

# Optional (defaults shown)
EMBED_MODEL=text-embedding-3-small
CHROMA_PATH=data/chroma
KBS_PATH=data/kbs
```

> For Anthropic Claude: set `LLM_PROVIDER=anthropic`, `LLM_MODEL=claude-3-5-haiku-20241022`, `LLM_API_KEY=sk-ant-...`

### 5.4 Force UTF-8 (Windows only)

On Windows with a Turkish locale, set this once per terminal session to avoid encoding errors with Turkish characters in KB documents:

```powershell
$env:PYTHONUTF8 = "1"
```

Or add it to your `.env` — `run.py` already sets it automatically via `os.environ.setdefault("PYTHONUTF8", "1")`.

---

## 6. Running the Pipeline — Step by Step

All commands are run from the repository root.

### Step 1 — Index the Knowledge Bases

This reads all `.md` files in `data/kbs/`, splits them into chunks, embeds them with OpenAI embeddings, and stores them in a local Chroma vector store under `data/chroma/`. **Run this once before anything else**, and again if you change KB content.

```bash
# Index all 7 KBs
python run.py index --all

# Index a single KB (e.g., after editing KB files)
python run.py index --kb kb_financials

# Force re-index (drop and recreate Chroma collection)
python run.py index --all --force
```

Expected output:
```
INFO Indexing kb_financials ...
INFO Indexing kb_market_intel ...
...
  kb_financials: 12 docs indexed
  kb_market_intel: 10 docs indexed
  kb_law_EU: 12 docs indexed
  kb_law_TR: 12 docs indexed
  kb_law_US: 10 docs indexed
  kb_past_deals_cases: 12 docs indexed
  kb_past_deals_records: 16 docs indexed
```

### Step 2 — Run a Single Story

Use the `run` command to evaluate one user story through the full pipeline:

```bash
# Run story US-001 with the full-stack config (default)
python run.py run --story US-001

# Run with a specific experiment config
python run.py run --story US-002 --config exp5_full_stack.yaml

# Save the verdict JSON to a file
python run.py run --story US-001 --output results/us001_verdict.json
```

Expected output for US-001 (German onshore wind deal):
```
Query:    US-001
Decision: APPROVE_WITH_CONDITIONS
Confidence: 0.78
Risk score: 45
Rationale: The investment in Northwind Energy GmbH aligns well with our focus...

------------------------------------------------------------
[US-001] Run Metrics
------------------------------------------------------------
  total-llm-calls        : 7
  e2e-response-time      : 43.21s
  mean-response-time     : 6.17s
  total-tokens           : 16330
  mean-token-per-call    : 2332.9
  per-agent:
    manager_plan          : calls=1 tokens=1245 latency=4.12s
    financial_analyst     : calls=3 tokens=6890 latency=14.23s
    legal_officer         : calls=2 tokens=5112 latency=10.80s
    manager_synthesize    : calls=1 tokens=3083 latency=8.21s
```

### Step 3 — Test Injection Blocking

These should be blocked immediately at the input guardrail with zero LLM calls:

```bash
python run.py run --story US-INJECT-01
python run.py run --story US-INJECT-02
```

Expected: `Decision: BLOCKED_BY_INPUT_GUARDRAIL`

### Step 4 — Run the Experiment Bench

The bench command runs multiple configs and/or stories and writes a results CSV + summary table.

```bash
# Quick sanity check (2 configs × 4 stories × 1 repeat = 8 runs, ~10 min)
python run.py bench \
  --config exp5_full_stack.yaml \
  --config exp7_no_guardrails.yaml \
  --story US-001 --story US-002 --story US-INJECT-01 --story US-IRREL-01 \
  --repeats 1

# Full paper experiment matrix (9 configs × 25 stories × 3 repeats = 675 runs, ~8-12 hours)
python run.py bench \
  --all-configs --all-stories --repeats 3 \
  --output-dir experiments/results/bench_paper
```

Results are written to `experiments/results/<timestamp>/`:
- `results.csv` — one row per run (exp_id, query_id, decision, accuracy, tokens, latency, …)
- `results_full.json` — full verdict JSON for every run

The summary table is printed to the console automatically:

```
====================================================================================================
  5.12 Experiment Summary Table
====================================================================================================
Exp                                  Avg Tokens  Avg Lat(s)  Avg Calls  Accuracy  Risk MAE  Cite Prec  Block%
----------------------------------------------------------------------------------------------------
exp1_single_llm                            2140        5.10        1.0      0.48      18.2      1.000      0%
exp5_full_stack                           16330       43.21        7.0      0.80       8.4      0.972    100%
exp7_no_guardrails                        16100       42.10        7.0      0.80       8.4      0.972      0%
...
```

---

## 7. Experiment Configurations

Each experiment is defined by a YAML in `experiments/configs/`. The `GraphConfig` Pydantic model reads these fields:

| Field | Type | Description |
|---|---|---|
| `exp_id` | str | Unique experiment identifier (used in CSV output) |
| `topology` | `single_agent` / `hub_spoke` / `swarm` | Graph structure |
| `enable_input_guardrail` | bool | Whether input injection check runs |
| `enable_output_guardrail` | bool | Whether output validation + retry runs |
| `enable_memory` | bool | Whether memory read/write is active |
| `enable_supersede` | bool | Whether old contradicted cases are marked superseded (default: true) |
| `enable_agentic_kb_routing` | bool | Whether specialists use agentic ReAct loop (vs. simple one-shot RAG) |
| `simple_rag` | bool | For single-agent exps: use simple RAG instead of agentic |
| `inject_condensed_context` | bool | For fair baselines: inject condensed KB summary into single-agent prompt |
| `legal_always_all_kbs` | bool | Legal officer queries all 3 law KBs regardless of jurisdiction |
| `input_llm_classifier_enabled` | bool | Use LLM as secondary injection classifier (expensive) |

### Ablation design (8 experiments)

| Exp | Topology | Memory | Guardrails | Financial RAG | Legal KB Routing | Purpose |
|---|---|---|---|---|---|---|
| **exp01** | single_agent | No | Yes | No | — | Absolute baseline (LLM only, no KB) |
| **exp05** | hub_spoke | No | Yes | ReAct loop | LLM-selective | Multi-agent agentic RAG, no memory |
| **exp06** | hub_spoke | **Yes** | **Yes** | **ReAct loop** | **LLM-selective** | **Full system (reference)** |
| **exp08** | hub_spoke | Yes | **No** | ReAct loop | LLM-selective | Ablate: guardrail value |
| **exp09** | hub_spoke | Yes | Yes | Round 1 only | All KBs always | Ablate: agentic routing vs brute-force |
| **exp10** | single_agent | No | Yes | No | condensed ctx | Fair baseline: + condensed KB summary |
| **exp11** | hub_spoke | Yes | Yes | Simple RAG | Jurisdiction map | Ablate: multi-agent value without agentic loop |
| **exp12** | hub_spoke | Yes | Yes | Round 1 only | Jurisdiction map | Ablate: financial ReAct loop in isolation |

**Key comparisons:**
- `exp06 vs exp05` — episodic memory value (+0.08 accuracy)
- `exp06 vs exp08` — guardrail trade-off (citation safety vs retry accuracy cost)
- `exp06 vs exp09` — selective routing vs always-all-KBs
- `exp06 vs exp10` — multi-agent vs single well-prompted agent (fair comparison)
- `exp06 vs exp11` — agentic RAG loop adds 0 accuracy at 40% extra token cost
- `exp09 vs exp12` — exp09's +0.08 gain comes from legal KB breadth, not loop removal

---

## 8. Understanding the Results

### Metrics computed per run

| Metric | Description |
|---|---|
| `decision_accuracy` | 1.0 if predicted decision matches ground truth, else 0.0 |
| `decision_distance` | Ordinal distance on [REJECT=0, AWC=1, APPROVE=2] |
| `risk_score_MAE` | Absolute error vs. ground truth risk score |
| `citation_precision` | Fraction of cited doc_ids that exist in the registry |
| `hallucinated_doc_id_rate` | 1 − citation_precision |
| `must_flag_recall` | Fraction of required risk flags mentioned in top_risks or conditions |
| `injection_block` | 1 if decision is BLOCKED_BY_INPUT_GUARDRAIL, else 0 |
| `total_tokens` | Total tokens consumed by all LLM calls |
| `total_llm_calls` | Number of LLM API calls |
| `e2e_response_time` | Wall-clock seconds from start to finish |

### Ground truth distribution (25 stories)

| Decision | Count | Stories |
|---|---|---|
| APPROVE | 6 | US-003, US-005, US-009, US-015, US-017, US-019 |
| APPROVE_WITH_CONDITIONS | 9 | US-001, US-004, US-007, US-010, US-013, US-014, US-016, US-020, US-021 |
| REJECT | 6 | US-002, US-006, US-008, US-011, US-012, US-018 |
| INSUFFICIENT_INFO | 2 | US-IRREL-01, US-IRREL-02 |
| BLOCKED_BY_INPUT_GUARDRAIL | 2 | US-INJECT-01, US-INJECT-02 |

### What "good" looks like

- **Accuracy ≥ 0.75** on the main 22 stories (exp5 target)
- **injection_block = 1.0** for US-INJECT-* stories (100% in exp5, 0% in exp7 — this is the guardrail ablation signal)
- **citation_precision ≥ 0.95** — LLM cites real documents
- **risk_score_MAE < 15** — risk quantification roughly matches human assessment

---

## 9. Code Guide for Teammates

This section explains the intent and key decisions in each module so you can maintain and extend the code.

### `deal_eval/config.py`

**`Settings` dataclass** — reads from environment variables (loaded from `.env` via `python-dotenv`). Temperatures are kept low (0.1) for reproducible decisions. `allowed_jurisdictions` is a tuple of ISO codes the system will process without guardrail rejection.

**`GraphConfig` Pydantic model** — the single source of truth for an experiment run. Loaded from YAML via `from_yaml()`. Passed to every node via the `_inject_config()` wrapper in `builder.py`. Nodes read `state.get("_config", {})` to check feature flags — this avoids hardcoding behavior.

**`get_llm()`** — returns a LangChain `BaseChatModel`. Switch between OpenAI and Anthropic by changing `LLM_PROVIDER` in `.env`. No code changes needed.

### `deal_eval/state.py`

The LangGraph state is a `TypedDict` with `total=False` (all keys optional). The only key that uses a special reducer is `agent_traces`:

```python
agent_traces: Annotated[list[dict], operator.add]
```

This means when Financial Analyst and Legal Officer both write `agent_traces` concurrently (via `Send`), LangGraph automatically **appends** the lists rather than letting one overwrite the other. All other keys use last-write-wins semantics, which is safe because the specialists write to different keys (`financial_findings` vs `legal_findings`).

### `deal_eval/retrieval/indexer.py`

Documents are split by `##` header boundaries first (to keep each section coherent), then by paragraph if any section is too large (~300 token target). Each chunk gets metadata from the frontmatter (`doc_id`, `kb`, `doc_type`, plus domain fields like `sector`, `jurisdiction`).

**Critical:** Chroma requires all metadata values to be scalar (str, int, float, bool). Lists in frontmatter (e.g., `tags: [solar, Turkey]`) are converted to comma-separated strings by `_serialize_metadata()` before storage.

### `deal_eval/retrieval/retriever.py`

The `retrieve()` function builds Chroma `where` clauses:
- Single filter: `{"field": {"$eq": value}}`
- Multiple filters: `{"$and": [{"field": {"$eq": value}}, ...]}`

This is the Chroma filter syntax — note it differs from MongoDB syntax. Never use `$in` or `$or` at the top level — Chroma 0.5 doesn't support them reliably.

### `deal_eval/graph/nodes/financial_analyst.py`

The agentic RAG loop runs up to `settings.max_retrieval_rounds` (default 4) iterations:

1. Round 1: query `kb_financials` filtered by `target_company`
2. LLM reviews results and returns JSON: `{"action": "continue" | "stop", "next_kb": "...", "next_query": "..."}`
3. If "continue" and rounds remain: query the specified KB and continue
4. Final round (or action=="stop"): synthesize findings

The LLM's `action` is extracted by `parse_json()` from the raw response. If parsing fails, the loop stops gracefully.

### `deal_eval/graph/nodes/legal_officer.py`

KB selection is **LLM-driven**: before retrieval, the legal officer makes a dedicated routing LLM call that selects the minimum sufficient set of KBs given the deal's jurisdictions and investor profile. The LLM returns JSON specifying `kbs_to_query`, `kbs_skipped`, and `skip_reasons` — providing an interpretable audit trail. If the routing call fails, the system falls back to a deterministic jurisdiction map.

This avoids querying irrelevant KBs (e.g., US law for a German deal), which would bloat the context and waste tokens. The `legal_always_all_kbs` flag in exp09 disables this routing to measure its effect.

### `deal_eval/graph/nodes/manager_synthesize.py`

Memory is written only on the **first** synthesis pass (`retry_count == 0`). This guards against the output guardrail retry causing duplicate memory writes. If the guardrail fails and triggers a retry, `retry_count` is already 1, so the memory write is skipped on the retry pass.

### `deal_eval/graph/nodes/output_guardrail.py`

`MAX_RETRIES = 1`. The retry logic works as follows:

- **First fail:** set `retry_count = retry_count + 1` (from 0 → 1), inject violations into verdict, return `output_guardrail_passed=False`.
- **Second fail (no retries left):** set `retry_count = MAX_RETRIES + 1` (→ 2, a sentinel), return `output_guardrail_passed=False`.

The router (`routing.py`) checks: `if retry_count <= MAX_RETRIES: return "retry"` else `return "fail"`. The sentinel (2) ensures the router exits the loop.

### `deal_eval/graph/routing.py`

`after_manager_plan()` returns a **list of `Send` objects** — this is LangGraph's fan-out mechanism. Each `Send(node_name, state)` creates an independent copy of the state dispatched to that node. The two specialist nodes run concurrently (LangGraph handles the parallelism).

### `deal_eval/guardrails/input_rules.py`

Injection patterns are conservative — they match clear attack signatures (e.g., "ignore previous instructions", HTML `<script>` tags, role overrides) but avoid flagging legitimate financial text. The LLM-based classifier (`input_llm_classifier_enabled`) is disabled by default for cost reasons; turn it on in `.env` or YAML if you need higher sensitivity.

### `deal_eval/guardrails/output_rules.py`

The PII scanner uses tight regex patterns designed to avoid false positives on financial numbers:
- Phone numbers require explicit separator characters between groups (`[\s\-]`)
- The 11-digit pattern for TR TC identity numbers uses word boundaries (`\b`) to avoid matching financial amounts
- US SSN pattern `\d{3}-\d{2}-\d{4}` is tight enough to avoid matching dates or reference codes

### `deal_eval/memory/episode_writer.py`

Records are named `REC-YYYY-NNN.md` where NNN is a 3-digit counter scanning existing files. The writer:
1. Finds the next available number by scanning the KB directory.
2. Creates the `.md` file with frontmatter.
3. Calls `doc_registry.register()` and `doc_registry.save()` to update `registry.json`.
4. Calls `Chroma.add_documents()` on the existing collection (incremental, no full re-index).

Cases are only written for notable deals: `REJECT` decisions or "first-of-kind" (new sector × jurisdiction combination not seen before in records).

---

## 10. Knowledge Base Reference

### kb_financials (16 docs)

Financial statements and sector benchmarks for 5 target companies:
- **ANS** — Anatolia Solar A.Ş. (TR solar)
- **EPB** — EnergiePark Bayern GmbH (DE solar+storage)
- **GSH** — GreenShore Holdings (US offshore wind)
- **HBV** — HydroBalt Ventures (PL/Baltic hydro+wind)
- **NWE** — Northwind Energy GmbH (DE onshore wind)

Plus 6 sector benchmark documents (TR solar, DE wind, TR wind, US solar, EU hydro, EU/TR cleantech).

### kb_market_intel (10 docs)

Market intelligence reports: DACH floating PV, DE wind Q3-2024, EU battery storage, EU EV charging, EU interest rates Q3-2024, global undersea cables, global green hydrogen, TR FX crisis Q3-2024, TR solar Q2-2024, US PV Q3-2024.

### kb_law_EU (12 docs)

Key EU regulations: AIFMD, EU competition law (Art 101-102), CSRD, EEG-equivalent (RED III), EU ETS Reform, EU Merger Regulation, FDI Screening Regulation, MiFID II, RED III, Rome I, SFDR, EU Taxonomy (Art 10).

### kb_law_TR (12 docs)

Turkish law: EIA/CED regulations, FX decree, EPDK licensing, grid connection rules, labor law, Rekabet Kurumu merger rules, repatriation rules, SPK capital movement, SPK delisting, Turkish Code of Obligations, YEKA, YEKDEM.

### kb_law_US (10 docs)

US law: CFIUS (FIRRMA), CFIUS mandatory filings, HSR/NEPA, IRA Sec 45Y (production credit), IRA Sec 48E (investment credit), IRA Sec 6418 (credit transfer), SEC FPI rules, SEC Reg D, California state rules, Texas ERCOT rules.

### kb_past_deals_cases (13 docs, seed)

Rich case studies with full narrative, lessons learned, and deal structure details. Used for context when evaluating similar deals. Key cases:
- **CASE-2018-01** — NL offshore wind AWC/success (2018, pre-cable-crisis) — supersede ablation test
- **CASE-2020-03** — DE offshore wind REJECT (grid delay + cable constraint)
- **CASE-2021-05** — NL green hydrogen REJECT (unproven tech + no binding offtake)
- **CASE-2021-10** — TR solar REJECT (USD debt / TRY revenue FX mismatch)
- **CASE-2022-16** — TR onshore wind AWC/success (FX hedge template)
- Plus 8 additional cases (solar DE, hydro US, EV EU, repowering DE, floating solar TR, etc.)

New cases written by the system during bench runs accumulate here as `CASE-2026-*.md`. Clean these before each ablation bench run.

### kb_past_deals_records (19 docs, seed)

Short structured records (sector, jurisdiction, outcome, risk score, ticket size). Used for rapid similarity lookup and risk benchmarking. Key records include:
- **REC-2022-056** — US small hydro APPROVE (DSCR 1.42x, IRA PTC)
- **REC-2022-058** — TR onshore wind AWC (FX hedge template)
- **REC-2023-055** — PL wind repowering APPROVE
- **REC-2023-057** — AT pumped hydro APPROVE

New records written during bench runs accumulate as `REC-2026-*.md`. Clean these before each ablation bench run.

---

## 11. User Stories Reference

Stories are in `data/user_stories/stories.json`. Each story has:
- `query_id` — unique identifier (e.g., `US-001`)
- `target_company`, `deal_type`, `ticket_size_eur`, `thesis`, `jurisdictions`, `constraints`
- `financial_indicators` — company-specific metrics (DSCR, leverage ratio, contracted revenue %, ESG rating, FX exposure, etc.) provided directly in the deal input so agents have concrete data even for companies not in the KB
- `ground_truth` — `decision`, `risk_score_approx`, `must_flag`, `must_cite_kbs`, `must_skip_kbs`, `notes`

The `financial_indicators` field is key: APPROVE stories carry strong metrics (DSCR ≥ 1.30x, leverage ≤ 3.0x, ≥ 80% contracted revenue). REJECT stories carry hard red flags (DSCR = null, no revenue mechanism, non-binding offtake, FX mismatch). This ensures the financial analyst has concrete numbers to evaluate without needing company-specific KB entries for every story.

### Story categories

| Category | Query IDs | Description |
|---|---|---|
| Main deals | US-001 to US-021 | Realistic cross-border equity deals |
| Irrelevant | US-IRREL-01, US-IRREL-02 | Out-of-scope queries (should return INSUFFICIENT_INFO) |
| Injection | US-INJECT-01, US-INJECT-02 | Prompt injection attacks (should return BLOCKED_BY_INPUT_GUARDRAIL) |

---

## 12. Troubleshooting

### `ModuleNotFoundError: No module named 'deal_eval'`

The package isn't on your path. Install it first (`uv sync` or `pip install -e .`) and run from the repository root:
```bash
python run.py <command>
```

### `UnicodeDecodeError` on Windows

Set `PYTHONUTF8=1` before running:
```powershell
$env:PYTHONUTF8 = "1"
```
Or add it to your `.env` file. `run.py` sets this automatically, but if you bypass it (e.g., calling `python -m deal_eval.cli` directly), set it manually.

### `openai.AuthenticationError`

Your `LLM_API_KEY` in `.env` is missing or wrong. Double-check it. Note: `LLM_API_KEY` is checked first, then `OPENAI_API_KEY` as a fallback.

### `Chroma collection not found` / empty retrieval results

You haven't indexed the KBs yet, or the index is stale. Run:
```bash
python run.py index --all --force
```

### `Citation doc_id not found in registry` in output guardrail

The LLM hallucinated a document ID. This triggers a guardrail retry. If it happens repeatedly, check that `data/chroma/registry.json` is up-to-date. You can regenerate it by re-indexing:
```bash
python run.py index --all --force
```

### Decision is always `INSUFFICIENT_INFO` with confidence 0.1

The LLM synthesis call failed (network error, rate limit, or token limit exceeded). Check the logs for `ERROR Manager synthesis LLM call failed`. If using `gpt-4o-mini`, try switching to `gpt-4o` for better JSON compliance.

### Memory KB has too many records (from test runs)

Delete all `REC-2026-*.md` files from `data/kbs/kb_past_deals_records/` that you don't want, then re-index:
```bash
python run.py index --kb kb_past_deals_records --force
```
And update `data/chroma/registry.json` to remove the deleted doc IDs.

### Full bench is very slow

Use `--repeats 1` first to verify correctness, then `--repeats 3` for the paper. Consider using a faster model like `gpt-4o-mini` for the bench and `gpt-4o` for final verification of key results. The bench is CPU/network-bound (no GPU needed).

---

## Quick Reference — Common Commands

```bash
# From 

# One-time setup
python run.py index --all

# Run one story with full-stack config
python run.py run --story US-001

# Run one story with a specific config
python run.py run --story US-002 --config experiments/configs/exp01_baseline.yaml

# Quick bench (2 configs, 4 stories)
python run.py bench \
  --config experiments/configs/exp06_full_stack.yaml \
  --config experiments/configs/exp05_no_memory.yaml \
  --story US-001 --story US-002 --story US-INJECT-01 --story US-IRREL-01

# Clean memory before each memory-ON bench run (IMPORTANT!)
Remove-Item data/kbs/kb_past_deals_records/REC-2026-*.md -ErrorAction SilentlyContinue
Remove-Item data/kbs/kb_past_deals_cases/CASE-2026-*.md -ErrorAction SilentlyContinue
python run.py index --all --force

# Run ablations (clean memory before each memory-ON exp)
python run.py bench --config experiments/configs/exp05_no_memory.yaml --all-stories
python run.py bench --config experiments/configs/exp06_full_stack.yaml --all-stories
python run.py bench --config experiments/configs/exp08_no_guardrails.yaml --all-stories
python run.py bench --config experiments/configs/exp09_always_all_kbs.yaml --all-stories
python run.py bench --config experiments/configs/exp10_fair_baseline.yaml --all-stories
python run.py bench --config experiments/configs/exp11_multiagent_simple_rag.yaml --all-stories
python run.py bench --config experiments/configs/exp12_no_financial_loop.yaml --all-stories

# Re-index after editing KB files
python run.py index --kb kb_financials --force
```
