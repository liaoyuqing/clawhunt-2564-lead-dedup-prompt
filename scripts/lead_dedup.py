#!/usr/bin/env python
"""命令行入口包装：把 src 加进 sys.path，无需 pip 安装即可运行。

    python scripts/lead_dedup.py validate
    python scripts/lead_dedup.py evaluate
    python scripts/lead_dedup.py demo --candidate cand-0029
    python scripts/lead_dedup.py serve-mock --port 0
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from lead_dedup.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
