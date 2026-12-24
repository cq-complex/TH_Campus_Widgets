"""Check the handoff without writing, building, fetching or loading a user profile."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from project_status import ROOT, assignment, data, read, sha, snapshot, version

PEER = "CampusWidgets_Pets"
VERSION_KEY = "app_version"
REQUIRED = (
    "README.md", "CHANGELOG.md", "AGENTS.md", "HANDOFF.md",
    "tools/project_status.py", "tools/verify_handoff.py", "tools/test_handoff.py",
    "ROADMAP.md", "docs/ARCHITECTURE.md", "docs/DATA_MODEL.md", "docs/DESIGN_DECISIONS.md",
    "docs/THEME_GUIDE.md", "docs/PET_SYSTEM.md", "docs/TESTING.md", "docs/RELEASE.md",
    "docs/KNOWN_ISSUES.md", "docs/archive/DEV_PROGRESS_0.23.5.md",
)


def check_changelog(markdown, current):
    headings = list(re.finditer(r"^## (\d+\.\d+\.\d+)\b.*$", markdown, re.M))
    errors = []
    if not headings or headings[0][1] != current:
        errors.append(f"CHANGELOG.md: expected {current} first")
    label = "**参与开发的 Agent**"
    for i, heading in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(markdown)
        body = markdown[heading.end():end].strip()
        first = body.partition("\n")[0]
        names = first.removeprefix(label + "：").split("、")
        if (not first.startswith(label + "：") or body.count(label) != 1
                or any(not name.strip() or name != name.strip() for name in names)
                or len(set(names)) != len(names)):
            errors.append(f"CHANGELOG.md: {heading[1]} missing or invalid Agent credit")
    return errors


def check_documents(root, result):
    errors = []
    for name in REQUIRED:
        path = root / name
        if not path.is_file() or not read(path).strip():
            errors.append(f"missing/empty: {name}")
            continue
        if path.suffix != ".md":
            continue
        for link in re.findall(r"\]\(([^)\s]+)\)", read(path)):
            dest = link.split("#")[0]
            if dest and not re.match(r"^[a-zA-Z]+:", dest) and not (path.parent / dest).exists():
                errors.append(f"{name}: broken link {dest}")
    if errors:
        return errors
    blocks = re.findall(r"^~~~json\n(.*?)^~~~$", read(root / "HANDOFF.md"), re.M | re.S)
    if len(blocks) != 1:
        return ["HANDOFF.md: expected one ~~~json baseline"]
    saved = json.loads(blocks[0])
    if not isinstance(saved, dict):
        return ["HANDOFF.md: baseline must be an object"]
    expected = result["baseline"]
    for field in sorted(saved.keys() | expected.keys()):
        if field not in saved or field not in expected or saved[field] != expected[field]:
            errors.append(f"HANDOFF.md: stale {field} (expected {expected.get(field)})")
    if result["git"]["unstaged_inputs"]:
        errors.append("unstaged source inputs: review the working tree before updating the baseline")
    current = expected[VERSION_KEY]
    errors.extend(check_changelog(read(root / "CHANGELOG.md"), current))
    path = f"dist/{current}/CampusWidgets.exe"
    if path not in read(root / "README.md"):
        errors.append("README.md: update EXE path")
    artifact = result["artifacts"][path]
    if artifact and not re.search(rf"SHA-256 为 `{artifact['sha256']}`", read(root / "HANDOFF.md"), re.I):
        errors.append("EXE differs from the handoff build; check provenance before updating its SHA-256")
    return errors


def check_pair(app, pets):
    errors = []
    app_version = assignment(app / "campuswidgets/__init__.py", "__version__")
    releases = assignment(app / "campuswidgets/pet_package.py", "RELEASES")
    catalog = data(pets / "catalog.json")
    package = catalog["package_version"]
    version(package)
    if max(releases.values(), key=version) != package:
        errors.append("Pets checkout does not match latest app media release")
    if version(app_version) < version(catalog["min_app_version"]):
        errors.append("app is below Pets min_app_version")
    package_name = f"CampusWidgets-Pets-{package}.thcwpet"
    match = re.search(rf"^- {re.escape(package_name)}  ([a-f0-9]{{64}})$", read(pets / "README.md"), re.M)
    if not match or releases.get(match[1]) != package:
        errors.append("Pets release or documented SHA-256 missing from app RELEASES")
    if data(app / "campuswidgets/pet_birthdays.json") != data(pets / "birthdays.json"):
        errors.append("birthday text mismatch")
    return errors


def verify(result, peer, strict):
    errors = check_documents(ROOT, result)
    warnings = []
    for path, info in result["artifacts"].items():
        if not info:
            warnings.append(f"missing local artifact: {path}")
    if peer is not None and peer.is_dir():
        errors.extend(check_pair(ROOT, peer))
        package = result["baseline"]["latest_pets"]
        bundle = peer / "dist" / package / f"CampusWidgets-Pets-{package}.thcwpet"
        if not bundle.is_file():
            warnings.append(f"no matching media bundle: {bundle.name}")
        elif sha(bundle) != result["baseline"]["pets_sha256"]:
            errors.append("sibling media bundle differs from RELEASES")
    else:
        warnings.append("sibling repository unavailable: compatibility not checked")
    for line in warnings:
        print(("ERROR" if strict else "WARN") + ": " + line)
    for line in errors:
        print("ERROR: " + line)
    if errors or (strict and warnings):
        return 1
    print(f"OK: {result['baseline'][VERSION_KEY]}, {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--peer", type=Path, default=ROOT.parent / PEER, help="Other repository root")
    parser.add_argument("--strict", action="store_true", help="Require local artifacts and sibling checkout")
    args = parser.parse_args()
    try:
        sys.exit(verify(snapshot(), args.peer, args.strict))
    except (ValueError, KeyError, TypeError, OSError, SyntaxError, subprocess.CalledProcessError) as exc:
        sys.exit(f"ERROR: {exc}")
