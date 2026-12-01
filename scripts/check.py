"""Run the synthetic offline test suite from any working directory."""
import sys
import unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'desktop'))
suite = unittest.defaultTestLoader.discover(str(root / 'desktop' / 'tests'))
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
