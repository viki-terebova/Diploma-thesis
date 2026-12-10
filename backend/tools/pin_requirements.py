"""Write requirements.txt and requirements-dev.txt with the exact versions installed in this environment.

Run it with the Python of backend/.venv after the tests pass:

    .venv/Scripts/python tools/pin_requirements.py

Only the dependencies of ariadne-doc-assistant are written, not everything in the environment. A package
that Linux would need but that is not installed here (e.g. uvloop on Windows) is reported and left out,
because its version was never tested.
"""

from __future__ import annotations

import sys
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = "ariadne-doc-assistant"
BACKEND = Path(__file__).resolve().parents[1]
LINUX = {  # the Docker image (backend/Dockerfile)
    "sys_platform": "linux", "platform_system": "Linux", "os_name": "posix",
    "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
    "python_full_version": ".".join(map(str, sys.version_info[:3])),
    "implementation_name": "cpython", "platform_python_implementation": "CPython", "platform_machine": "x86_64",
}


def closure(environment: dict[str, str], extras: set[str], missing: set[str]) -> dict[str, str]:
    """Name -> installed version of every package needed by Ariadne in the given environment."""
    found: dict[str, tuple[str, set[str]]] = {}
    todo = [(ROOT, extras)]
    while todo:
        name, wanted = todo.pop()
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            missing.add(name)
            continue
        key = canonicalize_name(dist.metadata["Name"])
        known = found.get(key, ("", set()))[1]
        if key in found and wanted <= known:
            continue
        found[key] = (dist.version, known | wanted)
        for line in dist.requires or []:
            requirement = Requirement(line)
            if requirement.marker is None or any(
                requirement.marker.evaluate({**environment, "extra": extra}) for extra in {""} | wanted
            ):
                todo.append((requirement.name, set(requirement.extras)))
    found.pop(canonicalize_name(ROOT))
    return {name: version for name, (version, _) in found.items()}


def pinned(extras: set[str], missing: set[str]) -> dict[str, str]:
    """Name -> 'name==version', with a marker for packages needed on only one of Linux and Windows."""
    linux = closure(LINUX, extras, missing)
    here = closure({}, extras, set())
    lines = {}
    for name in sorted(linux.keys() | here.keys()):
        marker = ""
        if name not in linux:
            marker = '; sys_platform == "win32"'
        elif name not in here:
            marker = '; sys_platform != "win32"'
        lines[name] = f"{name}=={linux.get(name) or here[name]}{marker}"
    return lines


def main() -> None:
    missing: set[str] = set()
    runtime = pinned(set(), missing)
    development = pinned({"dev"}, missing)
    header = "# Exact versions installed and tested in backend/.venv. Written by tools/pin_requirements.py.\n"
    (BACKEND / "requirements.txt").write_text(header + "\n".join(runtime.values()) + "\n", encoding="utf-8")
    dev_only = [line for name, line in development.items() if name not in runtime]
    (BACKEND / "requirements-dev.txt").write_text(
        header + "-r requirements.txt\n" + "\n".join(dev_only) + "\n", encoding="utf-8"
    )
    if missing:
        print("not installed here, left out:", ", ".join(sorted(missing)))


if __name__ == "__main__":
    main()
