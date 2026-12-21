"""Deterministic repository secret and forbidden-env scanner."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "dist",
        "build",
        "node_modules",
        ".next",
    }
)

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "hardcoded_credential_assignment",
        re.compile(r"(?i)(api_key|secret|password|token)\s*=\s*['\"][a-zA-Z0-9_\-\.]{8,}['\"]"),
    ),
    (
        "private_key_header",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ),
    ("gcp_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{35}")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("groq_api_key", re.compile(r"gsk_[0-9A-Za-z]{16,}")),
    ("postgres_uri_with_password", re.compile(r"postgres(?:ql)?://[^:\s]+:[^@\s]+@")),
)

TEXT_EXTENSIONS = frozenset(
    {
        ".py",
        ".md",
        ".yml",
        ".yaml",
        ".json",
        ".jsonl",
        ".toml",
        ".txt",
        ".sh",
        ".env",
        ".example",
        ".ts",
        ".tsx",
        ".js",
        ".sql",
        "",
    }
)


def _tracked_files(root: Path) -> list[Path]:
    try:
        output = subprocess.check_output(
            ["git", "ls-files"],  # noqa: S607
            cwd=root,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return [root / line.strip() for line in output.splitlines() if line.strip()]
    except (subprocess.CalledProcessError, OSError):
        return []


def scan_workspace(root: Path = REPO_ROOT) -> list[str]:
    """Scan workspace and tracked git files for secret patterns and forbidden .env files."""
    violations: list[str] = []

    for tracked in _tracked_files(root):
        name = tracked.name
        if (name == ".env" or name.startswith(".env.")) and name != ".env.example":
            violations.append(f"{tracked}: Forbidden tracked env file")

    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_EXTENSIONS and path.name not in {
            "Dockerfile",
            "Makefile",
        }:
            continue

        rel = path.relative_to(root)
        is_test_file = rel.parts[0] == "tests"
        content = path.read_text(encoding="utf-8", errors="ignore")

        for line_no, line in enumerate(content.splitlines(), start=1):
            if is_test_file and "# nosecret-test-fixture" in line:
                continue
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    violations.append(f"{rel.as_posix()}:{line_no}: [{label}]")

    return violations


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for secret scanning."""
    _ = argv
    violations = scan_workspace(REPO_ROOT)
    if violations:
        print("Secret scan FAILED:", file=sys.stderr)
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("Secret scan PASSED: 0 violations found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
