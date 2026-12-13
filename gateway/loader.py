"""Dynamic module loader for numbered project directories (e.g. 01-csip-aus-doe-enforcer)."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

from fastapi import APIRouter

ROOT_DIR = Path(__file__).resolve().parent.parent
PROJECTS_DIR = ROOT_DIR / "projects"

_LOADED_ENGINES: dict[str, Any] = {}


def _load_submodule(pkg_name: str, sub_name: str, file_path: Path) -> types.ModuleType:
    full_name = f"{pkg_name}.{sub_name}"
    if full_name in sys.modules:
        return sys.modules[full_name]
    spec = importlib.util.spec_from_file_location(full_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create spec for {file_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    return module


def load_project_router(project_id: str, folder_name: str) -> APIRouter:
    """Load `models.py`, `engine.py`, and `router.py` from a project directory."""
    project_path = PROJECTS_DIR / folder_name
    if not project_path.is_dir():
        raise FileNotFoundError(f"Project folder missing: {project_path}")

    pkg_name = f"iot_project_{project_id}"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(project_path)]
        sys.modules[pkg_name] = pkg

    if (project_path / "models.py").is_file():
        _load_submodule(pkg_name, "models", project_path / "models.py")
    if (project_path / "engine.py").is_file():
        engine_mod = _load_submodule(pkg_name, "engine", project_path / "engine.py")
        _LOADED_ENGINES[project_id] = engine_mod
    router_mod = _load_submodule(pkg_name, "router", project_path / "router.py")
    router = getattr(router_mod, "router", None)
    if not isinstance(router, APIRouter):
        raise TypeError(
            f"{project_path / 'router.py'} must define a FastAPI APIRouter named 'router'"
        )
    return router


def get_loaded_engine(project_id: str) -> Any | None:
    """Return a loaded project engine module if mounted."""
    return _LOADED_ENGINES.get(project_id)
