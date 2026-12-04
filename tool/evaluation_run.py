"""Keep the original and learned functions and checkpoints together for each test run."""
import json
import re
import shutil
from contextlib import contextmanager
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

from filelock import FileLock, Timeout

from tool.atomatic_calculator.new import new_registry

TEMPLATE = Path(__file__).resolve().parent / "atomatic_calculator"
_originals = TEMPLATE
SETTINGS = ("pipeline", "model", "dataset_dir", "dataset_file", "test_mode",
            "mysql_database", "enable_function_reuse", "agent2b2_mode",
            "check_each_sp_with_agent3", "new_registry_top_k", "new_registry_min_score")


def original_path():
    return _originals / "origin.py"


@lru_cache(maxsize=4)
def _load_original(path):
    spec = spec_from_file_location(path.stem, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def original_module(name):
    return _load_original(_originals / (name + ".py"))


def resume_settings(base, run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Use the 32-character run ID printed by the original test.")
    path = base / run_id / "run_manifest.json"
    if not path.is_file():
        raise ValueError(f"Unknown or incomplete run under {base}: {run_id}")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest["run_id"] != run_id:
        raise ValueError("The run manifest does not match the requested ID.")
    return {name: manifest["settings"][name] for name in SETTINGS}


@contextmanager
def evaluation_run(base, args):
    global _originals
    run_id = args.resume_run or uuid4().hex
    folder = base / run_id
    if not args.resume_run:
        folder.mkdir(parents=True, exist_ok=False)
    try:
        lock = FileLock(str(folder / ".active.lock"))
        lock.acquire(timeout=0)
    except Timeout as exc:
        raise ValueError(f"Run {run_id} is already active.") from exc
    try:
        originals = folder / "original_functions"
        functions = folder / "functions"
        if not args.resume_run:
            originals.mkdir()
            for name in ("origin.py", "origin_registry.py"):
                shutil.copy2(TEMPLATE / name, originals / name)
            functions.mkdir()
            seed = TEMPLATE / "new"
            registry = json.loads((seed / "new_registry.json").read_text(encoding="utf-8-sig"))
            for name in registry:
                filename = "".join(c if c.isalnum() or c == "_" else "_" for c in name) + ".py"
                shutil.copy2(seed / filename, functions / filename)
            shutil.copy2(seed / "new_registry.json", functions / "new_registry.json")
            manifest = {"run_id": run_id, "settings": {k: getattr(args, k) for k in SETTINGS}}
            (folder / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        for path in (originals / "origin.py", originals / "origin_registry.py", functions / "new_registry.json"):
            if not path.is_file():
                raise ValueError(f"Run is missing a function-library file: {path}")
        entries = json.loads((functions / "new_registry.json").read_text(encoding="utf-8-sig"))
        for name in entries:
            filename = "".join(c if c.isalnum() or c == "_" else "_" for c in name) + ".py"
            if not (functions / filename).is_file():
                raise ValueError(f"Registered function is missing: {functions / filename}")
        _originals = originals
        new_registry.configure_directory(functions)
        print(f"[Run] ID: {run_id}\n[Run] Directory: {folder}", flush=True)
        yield folder
    finally:
        _originals = TEMPLATE
        new_registry.configure_directory(TEMPLATE / "new")
        lock.release()
