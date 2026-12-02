import importlib.util
import sys
from pathlib import Path

FLEET = Path(__file__).resolve().parent.parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


probe = load("fleet_probe", FLEET / "files/fleet-probe.py")
report = load("fleet_report", FLEET / "filter_plugins/fleet.py")
