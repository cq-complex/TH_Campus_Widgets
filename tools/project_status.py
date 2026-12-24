"""Offline handoff snapshot. Python 3.11+, no imports from the product."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ("campuswidgets", "themes", "tests", "main.py", "requirements.txt", "windows.manifest",
          "build_windows.py", "tools/build_pet_cache.py", ".github/workflows")


def read(path):
    return path.read_text(encoding="utf-8-sig")


def data(path):
    return json.loads(read(path))


def assignment(path, name):
    for node in ast.parse(read(path)).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"{path}: missing {name}")


def version(text):
    if not re.fullmatch(r"\d+\.\d+\.\d+", text):
        raise ValueError(f"Invalid version {text!r}")
    return tuple(map(int, text.split(".")))


def git(*args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args], cwd=ROOT
    )


def git_info():
    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("Expected an independent repository root")
    status = git("status", "--porcelain=v1", "--branch", "--untracked-files=normal").decode("utf8", "replace")
    return {
        "branch_and_upstream": status.splitlines()[0],
        "head": git("rev-parse", "HEAD").decode().strip(),
        "latest_version_tag": next(iter(git("tag", "--merged", "HEAD", "--sort=-version:refname",
                                            "--list", "v[0-9]*").decode().splitlines()), None),
        "latest_source_commit": git("log", "-1", "--format=%h", "--", *INPUTS).decode().strip(),
        "status": status.splitlines()[1:],
        "unstaged_inputs": bool(git("diff-files", "--name-only", "--", *INPUTS)
                                or git("ls-files", "--others", "--exclude-standard", "--", *INPUTS)),
    }


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def details():
    app = assignment(ROOT / "campuswidgets/__init__.py", "__version__")
    version(app)
    releases = assignment(ROOT / "campuswidgets/pet_package.py", "RELEASES")
    current = max(releases, key=lambda key: version(releases[key]))
    catalog = data(ROOT / "themes/catalog.json")
    themes = [data(ROOT / "themes" / group["id"] / key / "manifest.json")
              for group in catalog["games"] for key in group["themes"]]
    return {
        "app_version": app,
        "registered_themes": len(themes),
        "dialect_themes": sum(bool(item.get("dialect")) for item in themes),
        "latest_pets": releases[current],
        "pets_sha256": current,
        "birthday_text_version": data(ROOT / "campuswidgets/pet_birthdays.json")["text_version"],
    }, [f"dist/{app}/CampusWidgets.exe"]


def snapshot():
    info = git_info()
    fields, files = details()
    # Git object IDs are stable across checkout line endings and documentation-only commits.
    fields["index_sha256"] = hashlib.sha256(git("ls-files", "--stage", "-z", "--", *INPUTS)).hexdigest()
    artifacts = {}
    for path in files:
        file = ROOT / path
        artifacts[path] = ({"bytes": file.stat().st_size, "sha256": sha(file)} if file.is_file() else None)
    return {"git": info, "baseline": fields, "artifacts": artifacts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit the complete snapshot as JSON")
    args = parser.parse_args()
    result = snapshot()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    for name, value in result["git"].items():
        print(name, value)
    print("HANDOFF baseline (inspect staged changes before copying)")
    print(json.dumps(result["baseline"], indent=2))
    for name, artifact in result["artifacts"].items():
        print(name, artifact or "missing")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, subprocess.CalledProcessError) as exc:
        sys.exit(f"ERROR: {exc}")
