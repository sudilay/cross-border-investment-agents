# Cross-Border Investment Decision Workflow

A LangGraph multi-agent system that evaluates cross-border renewable-energy equity deals and returns a structured, **citation-backed** verdict — `APPROVE`, `APPROVE_WITH_CONDITIONS`, `REJECT`, or `INSUFFICIENT_INFO`.

The system is built as a controlled experiment. Every architectural component — multi-agent decomposition, agentic RAG, episodic memory, guardrails — is behind a config flag, so each one can be ablated and measured against a single-LLM baseline. The headline result is a negative one, reported in full below: **the agentic complexity does not pay for itself.**

---

## Contents

- [The problem](#the-problem)
- [How it works](#how-it-works)
- [Design patterns](#design-patterns)
- [Results](#results)
- [Quickstart](#quickstart)
- [Repository layout](#repository-layout)
- [Knowledge bases](#knowledge-bases)
- [Evaluation design](#evaluation-design)
- [Limitations](#limitations)
- [Further reading](#further-reading)

---

## The problem

A European private-equity fund manager receives cross-border equity proposals: solar farms in Turkey, wind parks in Germany, EV charging networks in the US. Each decision compounds four hard sub-problems:

- **Financial due diligence** — DSCR covenants, leverage ratios, FX mismatches across EUR/USD/TRY.
- **Multi-jurisdiction legal review** — a Turkish solar deal touches Turkish energy law (EPDK, YEKDEM), EU outbound rules (SFDR, FDI screening), and potentially US CFIUS. No single human expert covers all three.
- **Institutional memory** — a hydrogen deal rejected in 2021 for "no binding offtake" should inform a structurally identical proposal today.
- **Adversarial input** — proposals arrive from external parties and may contain text engineered to manipulate an LLM evaluator.

This system automates all four and produces a verdict carrying a confidence score, a 0–100 risk score, ranked risks, required conditions, citations to specific source documents, and references to similar past deals.

## How it works

```
  deal_input (JSON)
        │
        ▼
  input_guardrail ───────(injection detected)───────▶ BLOCKED
        │
        ▼
  manager_plan ─────────── reads episodic memory, selects specialists
        │
        ├──────────────┬──────────────┐  parallel dispatch (LangGraph Send)
        ▼              ▼
  financial_analyst   legal_officer
  agentic RAG loop    jurisdiction-routed retrieval
  over kb_financials  over kb_law_EU / kb_law_TR / kb_law_US
  + kb_market_intel
        │              │
        └──────┬───────┘  both write to a shared blackboard
               ▼
      manager_synthesize ───── writes episodic memory
               │
               ▼
      output_guardrail ──(citation/PII/confidence fail)──▶ retry synthesize (max 1×)
               │
              END
```

Two details that carry most of the engineering weight:

**Concurrent state merging.** The two specialists run in parallel and both append to `agent_traces`. A default last-write-wins reducer would silently drop one specialist's trace, so that key is annotated `Annotated[list[dict], operator.add]` — LangGraph then merges the lists instead of overwriting. All other keys are safely last-write-wins because the specialists write to disjoint fields.

**Retry without double-writing memory.** The output guardrail can trigger one re-synthesis. Memory is written only on the first pass (`retry_count == 0`), so a guardrail retry cannot duplicate a deal record. The router uses a sentinel value (`MAX_RETRIES + 1`) to guarantee loop exit.

## Design patterns

| Pattern | Implementation | Behavior |
|---|---|---|
| **Multi-agent collaboration** | `graph/builder.py`, `graph/routing.py` | Hub-and-spoke: a Manager orchestrates two specialists, dispatched concurrently via `Send` |
| **Agentic RAG** | `graph/nodes/financial_analyst.py` | ReAct loop, up to 4 rounds; after each round the LLM decides whether to stop or query a different KB |
| **Episodic memory** | `memory/memory_manager.py`, `memory/episode_writer.py` | Read: metadata-filtered + semantic recall. Write: new markdown record, incrementally added to Chroma. Forget: `superseded: true` frontmatter flag |
| **Guardrails** | `guardrails/input_rules.py`, `guardrails/output_rules.py` | Input: deterministic injection regex + field validation. Output: citation existence against a doc registry, PII scan, confidence floor |

Legal KB selection is itself an LLM call: the legal officer picks the minimum sufficient set of jurisdictional KBs and returns `kbs_to_query`, `kbs_skipped` and `skip_reasons`, giving an auditable trail. If that call fails it falls back to a deterministic jurisdiction map.

## Results

25 user stories, `gpt-4o-mini`, temperature 0.1. Every row is the same graph with different feature flags.

| Experiment | Accuracy | Risk MAE | Cite prec. | Tokens | Calls | Latency (s) |
|---|---|---|---|---|---|---|
| `exp10_fair_baseline` — single LLM + condensed context | 0.56 | 17.0 | 0.840 | 5,170 | 1.8 | 10.1 |
| `exp05_no_memory` | 0.60 | 11.1 | 1.000 | 15,972 | 7.4 | 26.1 |
| `exp06_full_stack` — **reference** | 0.68 | 12.3 | 0.987 | 17,279 | 7.4 | 25.3 |
| `exp11_multiagent_simple_rag` | 0.68 | 11.9 | 1.000 | 10,311 | 3.7 | 25.5 |
| `exp12_no_financial_loop` | 0.68 | 12.8 | 1.000 | 9,535 | 3.7 | 24.3 |
| `exp08_no_guardrails` | 0.72 | 9.6 | 1.000 | 18,954 | 8.0 | 39.9 |
| `exp09_always_all_kbs` | **0.76** | 11.8 | 0.992 | 10,293 | 3.7 | 26.2 |

*Injection blocking is measured separately: both adversarial stories are blocked in every guardrail-enabled configuration and neither is blocked in `exp08`.*

### What the ablations say

**Multi-agent decomposition earns its place (+0.12).** The fair single-agent baseline gets the same information as a condensed context summary and still reaches only 0.56 against the full system's 0.68. Its risk scoring degrades much further (MAE 17.0 vs 12.3), and its citation precision drops to 0.840 — a single agent hallucinates document IDs that the specialist pipeline does not.

**Episodic memory earns its place (+0.08).** Removing memory drops accuracy from 0.68 to 0.60. Seeded case studies supply base rates that make borderline verdicts more calibrated.

**The agentic RAG loop does not.** `exp11` replaces the financial ReAct loop with one-shot retrieval and matches the full system exactly (0.68) using 40% fewer tokens and half the LLM calls, with slightly better risk MAE. Multi-round adaptive retrieval bought nothing in this domain.

**Selective legal routing actively hurts.** The best configuration is the least clever one: `exp09` queries all three legal KBs unconditionally and reaches 0.76 — the highest accuracy in the matrix, at 40% lower token cost than the full stack. `exp12` isolates the cause: it removes the ReAct loop but keeps selective routing and lands back at 0.68, which proves the gain comes from **legal breadth, not from loop removal**. LLM-driven KB selection was skipping jurisdictional documents that mattered for deals with ambiguous cross-border exposure.

**Guardrails trade accuracy for provenance.** Disabling them raises accuracy to 0.72, because the citation requirement sometimes triggers a retry in which the LLM revises an already-correct verdict to satisfy the constraint. What they buy is the thing accuracy cannot show: injection blocking and a guarantee that every cited document actually exists. Whether that trade is worth 4 accuracy points depends on whether the output is advisory or acted upon.

**The overall conclusion.** Stacking agentic patterns is not monotonic. Two of the four — multi-agent decomposition and episodic memory — paid for themselves. The other two cost tokens and, in the case of selective retrieval, accuracy. The cheapest high-accuracy configuration in this matrix is broad retrieval with a shallow loop.

## Quickstart

Requires Python 3.11+ and an OpenAI or Anthropic API key.

```bash
git clone <this-repo>
cd cross-border-investment-agents

# install (uv recommended, pip works too)
uv sync                 # or: pip install -e .

# configure your key
cp .env.example .env     # then edit LLM_API_KEY
```

Build the vector store — reads every markdown file under `data/kbs/`, chunks it on header boundaries, embeds it, and writes a local Chroma store. **Run this first.**

```bash
python run.py index --all
```

Evaluate a single deal:

```bash
python run.py run --story US-001
python run.py run --story US-001 --config exp09_always_all_kbs.yaml
python run.py run --story US-001 --output verdict.json
```

Confirm the input guardrail blocks adversarial input (should cost zero LLM calls):

```bash
python run.py run --story US-INJECT-01     # → BLOCKED_BY_INPUT_GUARDRAIL
```

Reproduce the results table:

```bash
# quick sanity check
python run.py bench --config exp06_full_stack.yaml --story US-001 --story US-INJECT-01

# full matrix (8 configs × 25 stories × 3 repeats — several hours, costs real money)
python run.py bench --all-configs --all-stories --repeats 3

# merge result CSVs from any run directory
python run.py aggregate --results-dir experiments/results
```

`--config` is resolved relative to `experiments/configs/`. Results land in `experiments/results/<timestamp>/` as `results.csv` (one row per run) and `results_full.json` (complete verdicts).

> **Re-running memory-enabled benchmarks:** the system writes what it learns back into `data/kbs/`. Before re-measuring, delete the generated `REC-2026-*.md` and `CASE-2026-*.md` files and re-index, or memory from a previous run will leak into the new one. Those files are gitignored for this reason; the tracked KBs are the seed state.

## Repository layout

```
├── run.py                       # CLI entry point
├── deal_eval/
│   ├── config.py                # Settings (env) + GraphConfig (YAML feature flags) + LLM factory
│   ├── schemas.py               # Pydantic: DealInput, Verdict, Citation, RunMetrics
│   ├── state.py                 # LangGraph state; operator.add reducer on agent_traces
│   ├── cli.py                   # index / run / bench / aggregate
│   ├── graph/
│   │   ├── builder.py           # assembles the graph from a GraphConfig
│   │   ├── routing.py           # conditional edges + Send fan-out
│   │   └── nodes/               # guardrails, manager_plan, specialists, synthesize
│   ├── retrieval/               # Chroma client, indexer, retriever, KB + doc registry
│   ├── memory/                  # episodic read / write / supersede
│   ├── guardrails/              # input injection rules, output validation rules
│   ├── prompts/                 # manager, financial, legal prompt templates
│   └── metrics/                 # per-run tracking and reporting
├── experiments/
│   ├── run_experiment.py        # batch harness: configs × stories × repeats
│   ├── configs/                 # one YAML per ablation
│   └── results/                 # benchmark output
├── data/
│   ├── kbs/                     # 92 seed markdown documents across 7 knowledge bases
│   └── user_stories/            # 25 evaluation stories with ground truth
└── docs/
    ├── REPORT.md                # full design rationale, findings, limitations
    ├── ENGINEERING.md           # module-by-module implementation guide
    ├── PRESENTATION.md          # walkthrough with worked examples
    └── architecture.svg
```

## Knowledge bases

92 seed documents across seven stores, all markdown with structured frontmatter:

| KB | Docs | Contents |
|---|---|---|
| `kb_financials` | 16 | Filings for 5 target companies (TR solar, DE solar+storage, US offshore wind, Baltic hydro, DE onshore wind) plus 6 sector benchmarks |
| `kb_market_intel` | 10 | Sector and market reports — DACH floating PV, EU battery storage, TR FX, US PV, green hydrogen |
| `kb_law_EU` | 12 | AIFMD, CSRD, SFDR, EU Taxonomy, EUMR, FDI screening, MiFID II, RED III, Rome I, ETS reform |
| `kb_law_TR` | 12 | EPDK licensing, YEKA, YEKDEM, grid connection, CED/EIA, FX decree, SPK rules, labor law |
| `kb_law_US` | 10 | CFIUS/FIRRMA, HSR/NEPA, IRA §45Y/§48E/§6418, SEC Reg D and FPI rules, CA and ERCOT state rules |
| `kb_past_deals_cases` | 13 | Narrative case studies with lessons learned — used for semantic recall |
| `kb_past_deals_records` | 19 | Short structured records (sector, jurisdiction, outcome, risk, ticket size) for metadata-filtered lookup |

Citations are validated against a document registry built at index time, so a hallucinated document ID fails the output guardrail rather than reaching the user.

## Evaluation design

25 stories in `data/user_stories/stories.json`, each carrying a full deal input and a ground-truth block (`decision`, `risk_score_approx`, `must_flag`, `must_cite_kbs`, `must_skip_kbs`).

| Category | Count | Expected outcome |
|---|---|---|
| Realistic cross-border deals | 21 | `APPROVE` (6), `APPROVE_WITH_CONDITIONS` (9), `REJECT` (6) |
| Out-of-scope queries | 2 | `INSUFFICIENT_INFO` |
| Prompt-injection attacks | 2 | `BLOCKED_BY_INPUT_GUARDRAIL` |

Each story carries explicit `financial_indicators` (DSCR, leverage, contracted revenue share, FX exposure) so the financial analyst has concrete figures even for companies absent from the KB. `APPROVE` stories carry strong metrics; `REJECT` stories carry hard red flags such as a null DSCR or a non-binding offtake agreement.

Metrics per run: decision accuracy, ordinal decision distance, risk-score MAE, citation precision, hallucinated-doc-ID rate, must-flag recall, injection block, tokens, calls, wall-clock latency.

**Ground truth was generated with LLM assistance** under domain constraints rather than hand-labeled by a domain expert. This is the main threat to validity of the accuracy figures above and is why the ablation *differences* are more trustworthy than the absolute numbers.

## Limitations

- **Ground truth provenance.** See above. Relative comparisons between configurations share the same labels and are therefore more reliable than any single absolute accuracy.
- **Memory contamination during benchmarking.** Sequential evaluation lets story *n*'s verdict influence story *n+1*. Realistic in production, a confound in measurement — restore seed state between runs.
- **KB company coverage.** Only 5 companies have filings; other stories fall back to sector benchmarks, which cannot surface company-specific red flags such as a covenant breach.
- **Uncalibrated confidence.** Scores cluster around 0.20/0.40/0.65/0.80 and express LLM verbalized uncertainty, not calibrated probability.
- **Non-determinism.** At temperature 0.1 borderline cases still flip between runs; `--repeats 3` mitigates but does not remove this.
- **Not investment advice.** All companies, filings, deals and case studies in `data/kbs/` are synthetic, written for this evaluation. The legal documents are summaries, not authoritative texts.

## Further reading

- [`docs/REPORT.md`](docs/REPORT.md) — design rationale, why multi-agent was chosen over a single prompt, per-comparison findings, prompt-engineering decisions
- [`docs/ENGINEERING.md`](docs/ENGINEERING.md) — module-by-module guide, Chroma filter syntax gotchas, chunking strategy, retry sentinel logic
- [`docs/PRESENTATION.md`](docs/PRESENTATION.md) — worked examples of deal inputs and verdicts

---

## Authors

Sude Dilay Tunç · Ömer Faruk San · Burak Korkmaz

Built as a term project for **YZV 445E — Artificial Intelligence Project**, Istanbul Technical University, Spring 2025-26. Released under the [MIT License](LICENSE).

All companies, financial filings, deals and case studies in `data/kbs/` are synthetic, authored for this evaluation. The legal documents are condensed summaries written for retrieval testing, not authoritative legal texts.
