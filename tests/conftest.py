"""Делает корень проекта доступным для импорта: тесты лежат в tests/, а
market_watch.py — в корне."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
