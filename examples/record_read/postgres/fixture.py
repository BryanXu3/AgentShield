"""Load only the local AccessRisk checkout in a dedicated, single-threaded replay process."""

import hashlib
import os
import sys
from contextlib import contextmanager
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

MANIFEST = Path(__file__).with_name("accessrisk.sha256")
PACKAGES = {"scripts", "accessrisk", "_order_database"}


def check_sources(root):
    """Check source and fixture data before importing any AccessRisk module."""
    root = root.resolve(strict=True)
    checked = set()
    for line in MANIFEST.read_text(encoding="ascii").splitlines():
        expected, relative = line.split("  ")
        path = root / relative
        if (
            path.resolve(strict=True) != path
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            raise ValueError("AccessRisk input changed")
        checked.add(path)
    if len(checked) != 17:
        raise ValueError("Incomplete AccessRisk manifest")
    return checked


def _pop_modules():
    return {
        key: sys.modules.pop(key) for key in tuple(sys.modules) if key.partition(".")[0] in PACKAGES
    }


@contextmanager
def isolated():
    """Preserve the caller's PostgreSQL defaults and any same-named package imports."""
    saved = _pop_modules()
    env = {key: os.environ.pop(key) for key in tuple(os.environ) if key.startswith("PG")}
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        yield
    finally:
        sys.dont_write_bytecode = previous
        for key in tuple(os.environ):
            if key.startswith("PG"):
                del os.environ[key]
        os.environ.update(env)
        _pop_modules()
        sys.modules.update(saved)


@contextmanager
def checkout(root):
    root = root.resolve(strict=True)
    checked = check_sources(root)
    with isolated():
        # These are namespace packages. Do not add the external tree to sys.path.
        for name, path in (
            ("scripts", root / "scripts"),
            ("_order_database", root / "research/grant_reconciliation/database"),
        ):
            namespace = ModuleType(name)
            namespace.__path__ = [str(path)]
            sys.modules[name] = namespace
        spec = spec_from_file_location("accessrisk", root / "src/accessrisk/__init__.py")
        package = module_from_spec(spec)
        sys.modules["accessrisk"] = package
        spec.loader.exec_module(package)
        policy = import_module("accessrisk.pg_grant_acceptance")
        live = import_module("_order_database.live")
        policy.check_approval()
        loaded = {
            Path(module.__file__).resolve()
            for name, module in sys.modules.copy().items()
            if name.partition(".")[0] in PACKAGES and getattr(module, "__file__", None)
        }
        if loaded != {path for path in checked if path.suffix == ".py"}:
            raise ValueError("Unexpected AccessRisk imports")
        yield policy, live
