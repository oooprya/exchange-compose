import importlib.util
from pathlib import Path


_legacy_path = Path(__file__).resolve().parent.parent / "handlers.py"
_spec = importlib.util.spec_from_file_location("_legacy_handlers", _legacy_path)
_legacy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_legacy)

router = _legacy.router
