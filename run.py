"""Convenience entry point — run from repo root or src/projects/p208/.

Examples:
    cd src/projects/p208
    python run.py index --all
    python run.py run --story US-001 --config exp5_full_stack.yaml
    python run.py bench --all-configs --all-stories --repeats 3
"""
import os
import sys
from pathlib import Path

# Force UTF-8 I/O on Windows (avoids cp1254 issues with Turkish chars)
os.environ.setdefault("PYTHONUTF8", "1")
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Put deal_eval on the path
sys.path.insert(0, str(Path(__file__).parent))

from deal_eval.cli import cli  # noqa: E402

if __name__ == "__main__":
    cli()
