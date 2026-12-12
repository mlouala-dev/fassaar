"""Read and write desktop Fassaar projects, including legacy line pairs."""

import json
import os
import tempfile
from pathlib import Path


def read_project(path):
    with Path(path).open(encoding="utf-8-sig") as handle:
        project = json.load(handle)
    if not isinstance(project, dict) or not isinstance(project.get("lines"), list):
        raise ValueError("A Fassaar project must contain a list of lines.")
    if not isinstance(project.get("base_rule", ""), str):
        raise ValueError("The project rules must be text.")

    lines = []
    for number, line in enumerate(project["lines"], 1):
        if isinstance(line, list) and len(line) == 2:
            line = dict(zip(("latin", "arabic"), line))
        if not isinstance(line, dict) or any(
            not isinstance(line.get(field), str) for field in ("arabic", "latin")
        ):
            raise ValueError(f"Project line {number} must contain source and translation text.")
        for field in ("time", "tokens"):
            if field in line and type(line[field]) not in (int, float):
                raise ValueError(f"Project line {number} contains invalid {field} metadata.")
        if line.get("report") is not None and not isinstance(line["report"], dict):
            raise ValueError(f"Project line {number} contains invalid report data.")
        lines.append(line)
    return {**project, "base_rule": project.get("base_rule", ""), "lines": lines}


def write_project(path, project):
    path = Path(path).resolve()
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
            mode="w", encoding="utf-8", newline="\n", delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(project, handle, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def edited_translations(previous, current):
    """Keep the old training behavior for manual edits to existing translations."""
    old_translations = {line["arabic"]: line["latin"] for line in previous["lines"]}
    return {
        line["arabic"]: line["latin"] for line in current["lines"]
        if old_translations.get(line["arabic"])
        and old_translations[line["arabic"]] != line["latin"]
        and line["latin"] != (line.get("report") or {}).get("translation")
    }
