"""Run the CLI directly from a cloned Skill without installing the package."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
sys.path.insert(0, str(SRC))

from creality_print_automation.cli import main

raise SystemExit(main())

