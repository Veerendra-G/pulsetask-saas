"""Vercel serverless entry point — delegates to the modular backend_python package."""

import sys
from pathlib import Path

root_dir = Path(__file__).resolve().parent.parent
backend_dir = root_dir / "backend_python"

if backend_dir.exists() and str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))
if str(root_dir) not in sys.path:
    sys.path.append(str(root_dir))

from main import app  # noqa: E402, F401
