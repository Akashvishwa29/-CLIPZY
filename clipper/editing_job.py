"""Job-scoped editing policy and internal diagnostics."""
from __future__ import annotations

import inspect
import json
import time
from contextvars import ContextVar
from dataclasses import asdict
from functools import wraps
from pathlib import Path
from typing import Any, Callable

_current: ContextVar[dict[str, Any] | None] = ContextVar("editing_job", default=None)


def editing_job(kind: str):
    """Keep policy and diagnostics independent for concurrent generation requests."""
    def decorate(run: Callable):
        signature = inspect.signature(run)

        @wraps(run)
        def wrapped(*args, **kwargs):
            options = signature.bind(*args, **kwargs).arguments.get("options")
            started = time.monotonic()
            trace: dict[str, Any] = {
                "workflow": kind,
                "mode": "advanced" if getattr(options, "advanced_editing_enabled", False) else "standard",
                "processing_mode": getattr(options, "processing_mode", "local"),
                "stages": [],
                "advanced_stages": [],
                "cloud_requests": [],
                "external_asset_requests": [],
                "models_loaded": [],
                "warnings": [],
                "clips": [],
            }
            token = _current.set(trace)
            try:
                result = run(*args, **kwargs)
                trace["status"] = result["status"]
                return result
            except Exception as exc:
                trace["status"] = "failed"
                trace["warnings"].append(type(exc).__name__)
                raise
            finally:
                _current.reset(token)
                directory = trace.pop("_directory", None)
                if directory is not None:
                    trace["elapsed_seconds"] = round(time.monotonic() - started, 3)
                    path = directory / "editing_job.json"
                    pending = path.with_suffix(".tmp")
                    pending.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
                    pending.replace(path)

        return wrapped

    return decorate


def attach_job(directory: Path, options: Any) -> None:
    trace = _current.get()
    if trace is not None:
        trace["_directory"] = directory
        trace["settings"] = asdict(options)
        trace["skipped_stages"] = [] if options.advanced_editing_enabled else ["advanced editing"]


def cloud_enabled() -> bool:
    trace = _current.get()
    return trace is None or trace["processing_mode"] == "hybrid"


def record_job(key: str, entry: Any, *, unique: bool = False) -> None:
    trace = _current.get()
    if trace is not None and (not unique or entry not in trace[key]):
        trace[key].append(entry)
