"""Command-line interface for deal-eval.

Run from src/projects/p208/:
    python -m deal_eval.cli index --all
    python -m deal_eval.cli run --story US-001 --config exp5_full_stack.yaml
    python -m deal_eval.cli bench --all-configs --all-stories --repeats 3
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import os

import click

# Force UTF-8 I/O on Windows (Turkish chars in KB docs)
os.environ.setdefault("PYTHONUTF8", "1")
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Ensure the package root is on sys.path when running as a script
_PKG_ROOT = Path(__file__).parent.parent
if str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))


@click.group()
def cli():
    """Cross-Border Investment Decision Workflow — deal-eval CLI."""


@cli.command("index")
@click.option("--kb", default=None, help="Index a single KB by ID.")
@click.option("--all", "index_all", is_flag=True, help="Index all KBs.")
@click.option("--force", is_flag=True, help="Drop and recreate existing collections.")
def index_cmd(kb: str | None, index_all: bool, force: bool):
    """Build Chroma vector store collections from the KB markdown files."""
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from deal_eval.retrieval.indexer import index_all as _index_all, index_kb

    if index_all:
        results = _index_all(force=force)
        for kb_id, count in results.items():
            click.echo(f"  {kb_id}: {count} docs indexed")
    elif kb:
        count = index_kb(kb, force=force)
        click.echo(f"  {kb}: {count} docs indexed")
    else:
        click.echo("Specify --kb <id> or --all", err=True)
        sys.exit(1)


@cli.command("run")
@click.option("--story", required=True, help="Query ID from stories.json (e.g. US-001).")
@click.option(
    "--config",
    default="exp5_full_stack.yaml",
    help="Experiment config YAML (relative to experiments/configs/).",
)
@click.option("--stories-file", default=None, help="Path to stories.json (default: data/user_stories/stories.json).")
@click.option("--output", default=None, help="Save verdict JSON to this path.")
def run_cmd(story: str, config: str, stories_file: str | None, output: str | None):
    """Run a single user story through the full pipeline."""
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from deal_eval.config import BASE_DIR, GraphConfig
    from deal_eval.graph.builder import build_graph
    from deal_eval.metrics.reporter import print_console_summary
    from deal_eval.metrics.tracker import tracker
    from deal_eval.schemas import RunMetrics

    # Load story
    sf = Path(stories_file) if stories_file else BASE_DIR / "data" / "user_stories" / "stories.json"
    all_stories = json.loads(sf.read_text(encoding="utf-8", errors="replace"))
    story_obj = next((s for s in all_stories["stories"] if s["query_id"] == story), None)
    if not story_obj:
        click.echo(f"Story not found: {story}", err=True)
        sys.exit(1)

    # Load config
    config_path = _resolve_config(config, BASE_DIR)
    cfg = GraphConfig.from_yaml(config_path)

    # Build & run graph
    graph = build_graph(cfg)
    tracker.start_run()

    initial_state = {
        "query_id": story_obj["query_id"],
        "deal_input": {k: v for k, v in story_obj.items() if k != "ground_truth"},
        "agent_traces": [],
        "retry_count": 0,
    }

    result = graph.invoke(initial_state)
    verdict = result.get("verdict", {})
    metrics = tracker.snapshot()

    click.echo(f"\nQuery:    {story}")
    click.echo(f"Decision: {verdict.get('decision', '?')}")
    click.echo(f"Confidence: {verdict.get('confidence', 0):.2f}")
    click.echo(f"Risk score: {verdict.get('risk_score', '?')}")
    click.echo(f"Rationale: {verdict.get('manager_rationale', '')[:200]}")

    print_console_summary(metrics, query_id=story)

    if output:
        Path(output).write_text(json.dumps(verdict, indent=2, ensure_ascii=False), encoding="utf-8")
        click.echo(f"Verdict saved to {output}")


@cli.command("bench")
@click.option("--all-configs", "all_configs", is_flag=True, help="Run all 9 experiment configs.")
@click.option("--config", "configs", multiple=True, help="Config YAML to run (repeatable).")
@click.option("--all-stories", "all_stories_flag", is_flag=True, help="Run all 25 user stories.")
@click.option("--story", "stories", multiple=True, help="Story query_id to run (repeatable).")
@click.option("--repeats", default=1, help="Number of repeated runs per story (default 1; use 3 for paper).")
@click.option("--output-dir", default=None, help="Where to write results (default: experiments/results/<timestamp>).")
def bench_cmd(all_configs, configs, all_stories_flag, stories, repeats, output_dir):
    """Run the full 5.12 experiment matrix."""
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    from deal_eval.config import BASE_DIR
    from experiments.run_experiment import run_experiment_batch

    configs_dir = BASE_DIR / "experiments" / "configs"
    if all_configs:
        config_paths = sorted(configs_dir.glob("*.yaml"))
    elif configs:
        config_paths = [_resolve_config(c, BASE_DIR) for c in configs]
    else:
        click.echo("Specify --config <yaml> (repeatable) or --all-configs", err=True)
        sys.exit(1)

    sf = BASE_DIR / "data" / "user_stories" / "stories.json"
    all_s = json.loads(sf.read_text(encoding="utf-8"))["stories"]
    if all_stories_flag:
        story_ids = [s["query_id"] for s in all_s]
    elif stories:
        story_ids = list(stories)
    else:
        story_ids = [s["query_id"] for s in all_s]

    import datetime
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(output_dir) if output_dir else BASE_DIR / "experiments" / "results" / ts
    out_dir.mkdir(parents=True, exist_ok=True)

    run_experiment_batch(
        config_paths=config_paths,
        story_ids=story_ids,
        all_stories=all_s,
        repeats=repeats,
        output_dir=out_dir,
    )


@cli.command("aggregate")
@click.option(
    "--results-dir",
    default="experiments/results",
    help="Directory containing result subdirs or CSV files (searched recursively).",
)
@click.option("--output", default=None, help="Write merged CSV to this path.")
def aggregate_cmd(results_dir: str, output: str | None):
    """Merge results from multiple separate bench runs and print a unified summary table.

    Usage: run each experiment separately, then aggregate at the end:

        python run.py bench --config exp5_full_stack.yaml --all-stories
        python run.py bench --config exp6_no_memory.yaml  --all-stories
        python run.py aggregate --results-dir experiments/results --output experiments/results/merged.csv
    """
    import csv as _csv
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from deal_eval.config import BASE_DIR
    from deal_eval.metrics.reporter import print_summary_table

    base = Path(results_dir) if Path(results_dir).is_absolute() else BASE_DIR / results_dir

    # Collect all results.csv files under base (any depth)
    csv_files = sorted(base.rglob("results.csv"))
    if not csv_files:
        click.echo(f"No results.csv files found under {base}", err=True)
        sys.exit(1)

    click.echo(f"Found {len(csv_files)} results file(s):")
    all_rows: list[dict] = []
    seen_exp_story: set[tuple] = set()

    for csv_path in csv_files:
        click.echo(f"  {csv_path}")
        with open(csv_path, encoding="utf-8") as f:
            rows = list(_csv.DictReader(f))
        for row in rows:
            key = (row.get("exp_id", ""), row.get("query_id", ""), row.get("run_idx", "1"))
            if key not in seen_exp_story:
                all_rows.append(row)
                seen_exp_story.add(key)

    click.echo(f"\nTotal rows after deduplication: {len(all_rows)}")

    # Write merged CSV
    out_path = Path(output) if output else base / "merged_results.csv"
    if all_rows:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            writer = _csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
            writer.writeheader()
            writer.writerows(all_rows)
        click.echo(f"Merged CSV written to: {out_path}")
        print_summary_table(out_path)


def _resolve_config(config: str, base_dir: Path) -> Path:
    p = Path(config)
    if p.is_absolute() and p.exists():
        return p
    # Try relative to configs dir
    candidate = base_dir / "experiments" / "configs" / config
    if candidate.exists():
        return candidate
    # Try as direct path
    if p.exists():
        return p
    raise FileNotFoundError(f"Config not found: {config}")


if __name__ == "__main__":
    cli()
