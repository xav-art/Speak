"""Zero-console Windows GUI entry point for Speak (runs under pythonw.exe)."""

import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# Silence stdout/stderr cleanly when launched under pythonw.exe with no console handle
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from speak import main

if __name__ == "__main__":
    raise SystemExit(main())
