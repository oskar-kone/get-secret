#!/usr/bin/env python3
"""changelog: create and check the Debian changelog debian/changelog.

The changelog is the single source of the package version: the newest entry
holds it. It is a history file. The trailer of every entry names the maintainer
at the time of that release, so a new entry gets the name and e-mail address
from the AUTHOR file written out, and older entries are never changed.

Commands:
    new <version>   Add an entry for <version> on top. The bullets are filled
                    from the commit subjects since the last release tag.
    check           Validate the whole file. Fails on a leftover placeholder.
    version         Print the newest version.
    date            Print the month and year of the newest entry.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import datetime
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "debian" / "changelog"
AUTHOR_FILE = ROOT / "AUTHOR"
PACKAGE = "get-secret"
PLACEHOLDER = "<WRITE CHANGES HERE>"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
HEADER_RE = re.compile(
    rf"^{PACKAGE} \((?P<version>[^)]*)\) (?P<dist>\w+); urgency=(?P<urgency>\w+)$"
)
AUTHOR_PATTERN = r"(?P<name>[^<>]+?) <(?P<email>[^<>@\s]+@[^<>@\s]+)>"
AUTHOR_RE = re.compile(rf"^{AUTHOR_PATTERN}$")
TRAILER_RE = re.compile(rf"^ -- {AUTHOR_PATTERN}  (?P<date>.+)$")
BULLET_RE = re.compile(r"^  \* \S")


def parse_version(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def split_entries(text: str) -> list[list[str]]:
    """Split the file into entries. Each starts at a header line."""
    entries: list[list[str]] = []
    for line in text.splitlines():
        if HEADER_RE.match(line):
            entries.append([])
        if entries:
            entries[-1].append(line)
    return entries


def validate(text: str) -> list[str]:
    """Return the problems found in the changelog text, or an empty list."""
    problems: list[str] = []
    entries = split_entries(text)
    if not entries:
        return ["no entry found"]
    if text.splitlines()[0] != entries[0][0]:
        problems.append("the file must start with an entry header")
    previous: tuple[int, ...] | None = None
    for entry in entries:
        header = HEADER_RE.match(entry[0])
        assert header is not None
        version = header["version"]
        label = f"{PACKAGE} ({version})"
        if not VERSION_RE.match(version):
            problems.append(f"{label}: version must be <major>.<minor>.<patch>")
            continue
        if previous is not None and parse_version(version) >= previous:
            problems.append(f"{label}: versions must decrease from the top")
        previous = parse_version(version)
        body = [line for line in entry if line.strip()]
        trailer = TRAILER_RE.match(body[-1])
        if trailer is None or sum(1 for line in body if TRAILER_RE.match(line)) != 1:
            problems.append(
                f"{label}: needs one trailer ' -- Name <email>  <RFC 2822 date>' at the end"
            )
        else:
            try:
                parsedate_to_datetime(trailer["date"])
            except (TypeError, ValueError):
                problems.append(f"{label}: the trailer date is not a valid RFC 2822 date")
        bullets = [line for line in entry if BULLET_RE.match(line)]
        if not bullets:
            problems.append(f"{label}: needs at least one bullet '  * text'")
        if any(PLACEHOLDER in line for line in entry):
            problems.append(f"{label}: replace {PLACEHOLDER} with the real changes")
    return problems


def latest(text: str) -> tuple[str, datetime]:
    """Return the newest version and the date of its trailer."""
    entry = split_entries(text)[0]
    header = HEADER_RE.match(entry[0])
    trailer = TRAILER_RE.match([line for line in entry if line.strip()][-1])
    assert header is not None and trailer is not None
    return header["version"], parsedate_to_datetime(trailer["date"])


def commit_subjects(since_version: str) -> list[str]:
    """Return the commit subjects since the tag of *since_version*, newest first.

    Release commits are left out. Without that tag, all commits are used.
    """
    tag = f"v{since_version}"
    known = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
        cwd=ROOT,
        capture_output=True,
    )
    rev_range = [f"{tag}..HEAD"] if known.returncode == 0 else ["HEAD"]
    out = subprocess.run(
        ["git", "log", "--no-merges", "--format=%s", *rev_range],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [s for s in out.splitlines() if s and not s.startswith("Release ")]


def new_entry(text: str, version: str, subjects: list[str], author: str, date: str) -> str:
    """Return *text* with a new entry for *version* on top."""
    if not VERSION_RE.match(version):
        raise ValueError(f"version must be <major>.<minor>.<patch>, got {version!r}")
    if not AUTHOR_RE.match(author):
        raise ValueError(f"author must be 'Name <email>', got {author!r}")
    current = latest(text)[0] if split_entries(text) else None
    if current and parse_version(version) <= parse_version(current):
        raise ValueError(f"version {version} must be newer than {current}")
    bullets = [f"  * {s}" for s in reversed(subjects)] or [f"  * {PLACEHOLDER}"]
    entry = [
        f"{PACKAGE} ({version}) unstable; urgency=medium",
        "",
        *bullets,
        "",
        f" -- {author}  {date}",
        "",
    ]
    return "\n".join(entry) + "\n" + text


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="changelog.py",
        description="Create and check debian/changelog.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser(
        "new", help="Add an entry for a new version on top, with the maintainer from AUTHOR."
    )
    add.add_argument("version", help="The new version, <major>.<minor>.<patch>.")
    add.add_argument("--date", help="RFC 2822 date for the trailer (default: now).")
    sub.add_parser("check", help="Validate the changelog.")
    sub.add_parser("version", help="Print the newest version.")
    sub.add_parser("date", help="Print the month and year of the newest entry.")
    return parser


def main(
    argv: list[str] | None = None, path: Path = CHANGELOG, author_file: Path = AUTHOR_FILE
) -> int:
    args = create_parser().parse_args(argv)
    text = path.read_text(encoding="utf-8")
    if args.command == "check":
        problems = validate(text)
        for problem in problems:
            print(f"changelog: {problem}", file=sys.stderr)
        return 1 if problems else 0
    problems = validate(text) if args.command != "new" else []
    if problems:
        for problem in problems:
            print(f"changelog: {problem}", file=sys.stderr)
        return 1
    if args.command == "version":
        print(latest(text)[0])
    elif args.command == "date":
        print(latest(text)[1].strftime("%B %Y"))
    else:
        try:
            subjects = commit_subjects(latest(text)[0]) if split_entries(text) else []
            author = author_file.read_text(encoding="utf-8").strip()
            updated = new_entry(
                text, args.version, subjects, author, args.date or formatdate(localtime=True)
            )
        except ValueError as exc:
            print(f"changelog: {exc}", file=sys.stderr)
            return 1
        path.write_text(updated, encoding="utf-8")
        print(f"changelog: added {args.version}; edit {path} and run 'check'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
