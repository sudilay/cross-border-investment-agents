"""Experiment harness — runs all 9 configurations across all 25 user stories."""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

# Ensure deal_eval is importable when run directly
_PKG_ROOT = Path(__file__).parent.parent
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))

logger = logging.getLogger(__name__)


def run_single_story(graph, story: dict, cfg_dict: dict) -> dict:
    """Run one story through the graph; return a result dict."""
    from deal_eval.metrics.reporter import compute_story_metrics
    from deal_eval.metrics.tracker import tracker

    tracker.start_run()
    initial_state = {
        "query_id": story["query_id"],
        "deal_input": {k: v for k, v in story.items() if k != "ground_truth"},
        "agent_traces": [],
        "retry_count": 0,
    }
    try:
        result = graph.invoke(initial_state)
        verdict = result.get("verdict") or {}
    except Exception as exc:
        logger.error("Graph invoke failed for %s: %s", story["query_id"], exc)
        verdict = {"decision": "INSUFFICIENT_INFO", "confidence": 0.0,
                   "risk_score": 50, "manager_rationale": f"Error: {exc}",
                   "top_risks": [], "required_conditions": [], "citations": []}

    metrics = tracker.snapshot()
    verdict["metrics"] = metrics.model_dump()

    task_metrics = compute_story_metrics({"verdict": verdict, "metrics": metrics.model_dump()}, story)
    return {
        "exp_id": cfg_dict.get("exp_id", "?"),
        "query_id": story["query_id"],
        "verdict": verdict,
        **task_metrics,
    }


def run_experiment_batch(
    config_paths: list[Path],
    story_ids: list[str],
    all_stories: list[dict],
    repeats: int,
    output_dir: Path,
) -> None:
    from deal_eval.config import GraphConfig
    from deal_eval.graph.builder import build_graph
    from deal_eval.metrics.reporter import print_summary_table, write_results_csv

    story_map = {s["query_id"]: s for s in all_stories}
    all_rows: list[dict] = []

    for cfg_path in config_paths:
        cfg = GraphConfig.from_yaml(cfg_path)
        exp_id = cfg.exp_id or cfg_path.stem
        cfg_dict = cfg.model_dump()
        cfg_dict["exp_id"] = exp_id
        # Patch so inject_config includes exp_id
        cfg = GraphConfig(**cfg_dict)

        click_echo = print  # fallback; overridden in CLI context
        logger.info("=== Running experiment: %s ===", exp_id)

        graph = build_graph(cfg)

        for qid in story_ids:
            story = story_map.get(qid)
            if not story:
                logger.warning("Story %s not found — skipping", qid)
                continue
            for run_idx in range(repeats):
                logger.info("  %s run %d/%d …", qid, run_idx + 1, repeats)
                try:
                    row = run_single_story(graph, story, cfg_dict)
                    row["run_idx"] = run_idx + 1
                    all_rows.append(row)
                    logger.info("    → %s (accuracy=%.0f, tokens=%d)",
                                row.get("decision"), row.get("decision_accuracy", 0),
                                row.get("total_tokens", 0))
                except Exception as exc:
                    logger.error("    FAILED: %s", exc)

    # Save CSV
    # Flatten verdict out of rows for CSV
    csv_rows = []
    for row in all_rows:
        flat = {k: v for k, v in row.items() if k != "verdict"}
        csv_rows.append(flat)

    if csv_rows:
        csv_path = output_dir / "results.csv"
        write_results_csv(csv_rows, csv_path)
        logger.info("Results saved to %s", csv_path)
        print_summary_table(csv_path)

    # Also save full JSON
    json_path = output_dir / "results_full.json"
    json_path.write_text(json.dumps(all_rows, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    logger.info("Full results saved to %s", json_path)


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    parser = argparse.ArgumentParser()
    parser.add_argument("--config", nargs="+", required=True)
    parser.add_argument("--stories", default=None)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()

    from deal_eval.config import BASE_DIR
    sf = Path(args.stories) if args.stories else BASE_DIR / "data" / "user_stories" / "stories.json"
    all_stories = json.loads(sf.read_text(encoding="utf-8"))["stories"]
    story_ids = [s["query_id"] for s in all_stories]

    import datetime
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.output_dir) if args.output_dir else BASE_DIR / "experiments" / "results" / ts
    out_dir.mkdir(parents=True, exist_ok=True)

    run_experiment_batch(
        config_paths=[Path(c) for c in args.config],
        story_ids=story_ids,
        all_stories=all_stories,
        repeats=args.repeats,
        output_dir=out_dir,
    )
