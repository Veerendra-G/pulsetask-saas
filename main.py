"""Root entry shim — delegates to the modular backend_python package."""

import sys
from pathlib import Path

root_dir = Path(__file__).resolve().parent
backend_dir = root_dir / "backend_python"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from backend_python.main import app  # noqa: E402, F401
