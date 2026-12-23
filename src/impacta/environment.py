"""The Python environment the tests run in: interpreter and installed packages.

Coverage only measures the project's own files, so an upgraded package or a
new Python version changes behaviour the map cannot see. The map records the
environment its tests ran in, and selection runs the whole suite when it
differs.

Reading every installed package's metadata takes a while, so the map also
keeps a cheap key: the interpreter's path and modification time, and those of
each directory packages are installed in. Installing, removing or upgrading a
package changes the directory, so while the key matches, nothing needs
reading. The interpreter that runs the tests may not be the one running
Impacta; it is asked in a subprocess only when its key changed, and only when
the caller names it: the path the map holds is data, which a project can ship
with its code, and nothing found there is ever run. Its packages are read from
the folders they are installed in instead.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from importlib import metadata
from pathlib import Path

# Runs in the tests' interpreter, which may not have Impacta installed.
_PROBE = r"""
import json, os, platform, sys
from importlib import metadata
paths = [os.path.realpath(sys.executable)]
paths += [p for p in sys.path if p and os.path.isdir(p)
          and ("site-packages" in p or "dist-packages" in p)]
key = []
for p in dict.fromkeys(paths):
    try:
        st = os.stat(p)
        key.append([p, st.st_mtime_ns if os.name == "nt" else st.st_ctime_ns])
    except OSError:
        pass
packages = {}
for d in metadata.distributions():
    name = d.metadata["Name"]
    if name:
        packages[name] = d.version
python = "%s %s %s %s" % (platform.python_implementation(), platform.python_version(),
                          sys.platform, platform.machine())
print(json.dumps({"python": python, "packages": packages, "key": key,
                  "paths": [p for p in sys.path if p and os.path.isdir(p)]}))
"""


@dataclass
class Environment:
    """What the tests run on."""

    executable: str
    python: str
    packages: dict[str, str] = field(default_factory=dict)
    key: list[tuple[str, int]] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)  # the folders packages are looked for in

    def to_meta(self) -> dict[str, object]:
        return {
            "executable": self.executable,
            "python": self.python,
            "packages": self.packages,
            "key": [list(item) for item in self.key],
            "paths": self.paths,
        }

    @classmethod
    def from_meta(cls, raw: Mapping[str, object]) -> Environment | None:
        try:
            packages = raw["packages"]
            key = raw["key"]
            paths = raw.get("paths", [])  # a map older than this field has none
            if not isinstance(packages, dict) or not isinstance(key, list):
                return None
            if not isinstance(paths, list):
                return None
            return cls(
                executable=str(raw["executable"]),
                python=str(raw["python"]),
                packages={str(k): str(v) for k, v in packages.items()},
                key=[(str(item[0]), int(item[1])) for item in key],
                paths=[str(path) for path in paths],
            )
        except (KeyError, TypeError, ValueError, IndexError):
            return None


class ProbeError(RuntimeError):
    """Raised when the tests' interpreter cannot be asked about its environment."""


def canonical_name(name: str) -> str:
    """A distribution name as packaging compares them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def probe(executable: str | None = None, project: str | None = None) -> Environment:
    """Read the environment of ``executable`` (this interpreter when None)."""
    executable = executable or sys.executable
    if _same_interpreter(executable):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exec(compile(_PROBE, "<impacta-environment>", "exec"), {})
        output = buffer.getvalue()
    else:
        try:
            result = subprocess.run(
                [executable, "-I", "-c", _PROBE],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProbeError(f"cannot run {executable}: {exc}") from exc
        if result.returncode != 0:
            raise ProbeError(result.stderr.strip()[-500:] or "probe failed")
        output = result.stdout
    data = json.loads(output)
    return Environment(
        executable=executable,
        python=str(data["python"]),
        packages=_compared(data["packages"], project),
        key=[(str(path), int(mtime)) for path, mtime in data["key"]],
        paths=[str(path) for path in data["paths"]],
    )


def _compared(packages: Mapping[str, object], project: str | None) -> dict[str, str]:
    """The installed packages that count: all but Impacta and the project itself."""
    skipped = {"impacta"} | ({canonical_name(project)} if project else set())
    found = {canonical_name(str(name)): str(version) for name, version in packages.items()}
    return {name: found[name] for name in sorted(found.keys() - skipped)}


def _same_path(a: str, b: str) -> bool:
    """Whether two paths name the same interpreter file, in the same environment."""
    if a == b:
        return True
    try:
        return Path(a).samefile(b) and _environment_of(a) == _environment_of(b)
    except OSError:
        return False


def _same_interpreter(executable: str) -> bool:
    """Whether ``executable`` is this interpreter, with these packages.

    A virtual environment's ``python`` is usually a link to an interpreter
    that other environments link to as well: the packages differ all the same,
    so the environment it belongs to has to be this one too.
    """
    try:
        if not Path(executable).samefile(sys.executable):
            return False
    except OSError:
        return False
    return _environment_of(executable) == _environment_of(sys.executable)


def _environment_of(executable: str) -> Path | None:
    """The virtual environment ``executable`` runs in (the folder with pyvenv.cfg), if any."""
    path = Path(executable).absolute()
    for folder in (path.parent, path.parent.parent):
        if (folder / "pyvenv.cfg").is_file():
            return folder.resolve()
    return None


def key_unchanged(recorded: Environment) -> bool:
    """Whether the interpreter and its package directories look untouched."""
    return bool(recorded.key) and all(_stamp(path) == stamp for path, stamp in recorded.key)


def _stamp(path: str) -> int | None:
    """When ``path`` last changed, as the probe reads it; None when it is gone."""
    try:
        st = Path(path).stat()
    except (OSError, ValueError):
        return None
    return st.st_mtime_ns if os.name == "nt" else st.st_ctime_ns


def changes_since(recorded: Environment, project: str | None = None) -> list[str]:
    """How the tests' environment differs from the recorded one, one line per difference."""
    return check(recorded, project)[0]


def check(
    recorded: Environment, project: str | None = None, executable: str | None = None
) -> tuple[list[str], Environment | None]:
    """The differences, as ``changes_since``, and a fresher record when there are none.

    ``executable`` is the interpreter that will run the tests. When it is not
    the recorded one, but another virtual environment or another Python, its
    own environment is read and compared with the record. When it is None the
    recorded one is assumed, and looked at without running it: see
    ``_without_running``.

    The second is the recorded environment with the key read just now, when
    the key changed but nothing it stands for did (a file written next to the
    packages): kept in place of the old one, it spares the next selections
    reading every package again.
    """
    target = executable or recorded.executable
    moved = not _same_path(target, recorded.executable)
    if not moved and key_unchanged(recorded):
        return [], None
    if executable is None and not _same_interpreter(target):
        return _without_running(recorded, project)
    try:
        now = probe(target, project)
    except ProbeError as exc:
        return [f"cannot read the test environment ({exc})"], None
    differences = describe_differences(recorded, now)
    if moved:
        # Another interpreter runs the tests now: what it has is what counts,
        # and the record stays the one the map was made with.
        return differences, None
    if differences or not now.key:
        return differences, None
    return [], replace(recorded, key=now.key)


def _without_running(
    recorded: Environment, project: str | None
) -> tuple[list[str], Environment | None]:
    """``check`` for an interpreter known only from the map, which is not to be run.

    ``.impacta`` can come with a project (committed, in an archive), so the
    path in it may name any program. The packages are read from their folders;
    what only the interpreter could tell, its version, counts as changed when
    its file did.
    """
    interpreter, *folders = recorded.key or [("", 0)]
    if _stamp(interpreter[0]) != interpreter[1]:
        return [
            f"{recorded.executable} is not as it was when the map was recorded "
            "(name it with --python to have it checked)"
        ], None
    found: dict[str, object] = {}
    paths = recorded.paths or [folder for folder, _ in folders]
    for distribution in metadata.distributions(path=paths):
        name = distribution.metadata["Name"]
        if name:
            found[name] = distribution.version
    now = replace(
        recorded,
        packages=_compared(found, project),
        key=[(path, stamp) for path, _ in recorded.key if (stamp := _stamp(path)) is not None],
    )
    differences = describe_differences(recorded, now)
    return (differences, None) if differences else ([], now)


def describe_differences(old: Environment, new: Environment) -> list[str]:
    """What changed between two environments, one short line each."""
    lines: list[str] = []
    if old.python != new.python:
        lines.append(f"Python changed: {old.python} -> {new.python}")
    for name in sorted(old.packages.keys() | new.packages.keys()):
        before, after = old.packages.get(name), new.packages.get(name)
        if before == after:
            continue
        if before is None:
            lines.append(f"{name} {after} installed")
        elif after is None:
            lines.append(f"{name} {before} removed")
        else:
            lines.append(f"{name} {before} -> {after}")
    return lines


def project_name(root: Path) -> str | None:
    """The distribution name in the project's pyproject.toml, if it has one."""
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    name = data.get("project", {}).get("name")
    return name if isinstance(name, str) else None
