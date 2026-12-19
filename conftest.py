"""Put the repository's script directories on the import path for the tests."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
for sub in ("verify", "baselines", "suite/generate", "tests", "site"):
    sys.path.insert(0, str(ROOT / sub))
