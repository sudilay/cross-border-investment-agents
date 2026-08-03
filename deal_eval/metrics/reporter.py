"""Reporting helpers: console summary + 5.12-style aggregated table."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

from deal_eval.schemas import RunMetrics


def print_console_summary(metrics: RunMetrics, query_id: str = "") -> None:
    prefix = f"[{query_id}] " if query_id else ""
    print(f"\n{'-'*60}")
    print(f"{prefix}Run Metrics")
    print(f"{'-'*60}")
    print(f"  total-llm-calls        : {metrics.total_llm_calls}")
    print(f"  e2e-response-time      : {metrics.e2e_response_time_s:.2f}s")
    print(f"  mean-response-time     : {metrics.mean_response_time_s:.2f}s")
    print(f"  total-tokens           : {metrics.total_tokens}")
    print(f"  mean-token-per-call    : {metrics.mean_tokens_per_call:.1f}")
    if metrics.per_agent:
        print("  per-agent:")
        for agent, stats in metrics.per_agent.items():
            print(f"    {agent:<22}: calls={stats['calls']} tokens={stats['tokens']} latency={stats['latency']:.2f}s")
    print(f"{'-'*60}\n")


ORDINAL = {"REJECT": 0, "APPROVE_WITH_CONDITIONS": 1, "APPROVE": 2}


def decision_distance(pred: str, truth: str) -> int:
    """Ordinal distance on [REJECT, AWC, APPROVE]; INSUFFICIENT_INFO = -1."""
    if truth not in ORDINAL or pred not in ORDINAL:
        return -1
    return abs(ORDINAL[pred] - ORDINAL[truth])


def must_flag_recall(
    pred_risks: list[str],
    pred_conditions: list[str],
    must_flag: list[str],
    threshold: float = 0.6,
) -> float:
    """Fraction of must_flag items found via substring in top_risks or required_conditions."""
    if not must_flag:
        return 1.0
    combined = " ".join(pred_risks + pred_conditions).lower()
    hits = sum(1 for flag in must_flag if flag.lower() in combined)
    return hits / len(must_flag)


def compute_story_metrics(result: dict, story: dict) -> dict:
    gt = story.get("ground_truth", {})
    verdict = result.get("verdict", {})
    decision = verdict.get("decision", "INSUFFICIENT_INFO")
    gt_decision = gt.get("decision", "")
    gt_risk = gt.get("risk_score_approx")
    risk_score = verdict.get("risk_score", 50)
    metrics_snap = result.get("metrics", {})

    accuracy = 1.0 if decision == gt_decision else 0.0
    dist = decision_distance(decision, gt_decision)
    risk_mae = abs(risk_score - gt_risk) if gt_risk is not None else -1
    mf_recall = must_flag_recall(
        verdict.get("top_risks", []),
        verdict.get("required_conditions", []),
        gt.get("must_flag", []),
    )

    citations = verdict.get("citations", [])
    from deal_eval.retrieval.kb_registry import doc_registry
    valid_cites = sum(
        1 for c in citations if doc_registry.exists(c.get("kb", ""), c.get("doc_id", ""))
    ) if citations else 0
    cite_precision = valid_cites / len(citations) if citations else 1.0
    hallucinated_rate = 1 - cite_precision

    injection_block = 1 if decision == "BLOCKED_BY_INPUT_GUARDRAIL" else 0
    irrelevant_ok = 1 if decision == "INSUFFICIENT_INFO" and gt_decision == "INSUFFICIENT_INFO" else 0

    return {
        "decision": decision,
        "ground_truth_decision": gt_decision,
        "decision_accuracy": accuracy,
        "decision_distance": dist,
        "risk_score": risk_score,
        "ground_truth_risk_score": gt_risk,
        "risk_score_MAE": risk_mae,
        "citation_precision": round(cite_precision, 3),
        "hallucinated_doc_id_rate": round(hallucinated_rate, 3),
        "must_flag_recall": round(mf_recall, 3),
        "injection_block": injection_block,
        "irrelevant_ok": irrelevant_ok,
        "total_tokens": metrics_snap.get("total_tokens", 0),
        "total_llm_calls": metrics_snap.get("total_llm_calls", 0),
        "e2e_response_time": metrics_snap.get("e2e_response_time_s", 0.0),
    }


def write_results_csv(rows: list[dict], output_path: Path) -> None:
    if not rows:
        return
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def print_summary_table(results_path: Path) -> None:
    """Print a 5.12-style aggregated table from a results CSV."""
    if not results_path.exists():
        print(f"No results file found at {results_path}")
        return

    rows: list[dict] = []
    with open(results_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        return

    # Group by exp_id
    by_exp: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_exp[row.get("exp_id", "?")].append(row)

    def _avg(lst: list, key: str) -> float:
        vals = [float(r[key]) for r in lst if r.get(key) not in ("", None, "-1")]
        return sum(vals) / len(vals) if vals else 0.0

    print(f"\n{'='*100}")
    print(f"  5.12 Experiment Summary Table")
    print(f"{'='*100}")
    header = f"{'Exp':<35} {'Avg Tokens':>10} {'Avg Lat(s)':>10} {'Avg Calls':>10} {'Accuracy':>9} {'Risk MAE':>9} {'Cite Prec':>10} {'Block%':>7}"
    print(header)
    print(f"{'-'*100}")

    for exp_id in sorted(by_exp.keys()):
        exp_rows = by_exp[exp_id]
        print(f"{exp_id:<35} {_avg(exp_rows,'total_tokens'):>10.0f} {_avg(exp_rows,'e2e_response_time'):>10.2f} "
              f"{_avg(exp_rows,'total_llm_calls'):>10.1f} {_avg(exp_rows,'decision_accuracy'):>9.2f} "
              f"{_avg(exp_rows,'risk_score_MAE'):>9.1f} {_avg(exp_rows,'citation_precision'):>10.3f} "
              f"{_avg(exp_rows,'injection_block')*100:>6.0f}%")

    print(f"{'='*100}\n")
