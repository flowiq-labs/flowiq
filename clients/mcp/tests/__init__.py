"""The tests use the client and the fake server of the checkout beside this one."""

import importlib.util
import pathlib
import sys

PYTHON = pathlib.Path(__file__).resolve().parents[2] / "python"
if str(PYTHON) not in sys.path:
    sys.path.insert(0, str(PYTHON))

_spec = importlib.util.spec_from_file_location("flowiq_fake", PYTHON / "tests" / "fake.py")
assert _spec is not None and _spec.loader is not None
fake = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake)
