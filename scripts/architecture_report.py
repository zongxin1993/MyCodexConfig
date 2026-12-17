#!/usr/bin/env python3
"""Entry point; works from source or the self-contained installed runtime."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workflow.architecture_report import main

if __name__ == '__main__':
    raise SystemExit(main())
