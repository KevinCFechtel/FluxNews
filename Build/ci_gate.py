#!/usr/bin/env python3
"""Select impacted native CI jobs and verify the single required status gate.

PR selection compares the exact checkout tree (GitHub's pull-request merge ref)
with that merge commit's first parent, after verifying the PR head is its second
parent. No external action, token, or API is required.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
JOBS = ("rust", "android", "apple", "fdroid", "contracts", "security")
SELECTORS = JOBS + ("armv7",)
CONTROL_FILES = {
    ".github/workflows/ci.yml",
    "Build/ci_gate.py",
    "Build/test_ci_gate.py",
}
FDROID_BUILD_FILES = {
    "Build/versions/android.properties",
    "Build/release.sh",
    ".gitmodules",
    "android/build.gradle.kts",
    "android/settings.gradle.kts",
    "android/gradle.properties",
    "android/app/build.gradle.kts",
    "android/app/src/main/AndroidManifest.xml",
    "core/Cargo.lock",
    "core/Cargo.toml",
    ".github/workflows/fdroid-native.yml",
    "fdroid/prepare_native_recipe.py",
}


def select_jobs(paths: list[str]) -> dict[str, bool]:
    result = {name: False for name in SELECTORS}
    technical_paths = [path for path in paths if not path.lower().endswith(".md")]
    if any(path in CONTROL_FILES for path in technical_paths):
        return {name: True for name in SELECTORS}
    if "rust-toolchain.toml" in technical_paths:
        # Every consumer uses the pinned compiler; F-Droid already covers ARMv7.
        return {name: name in JOBS for name in SELECTORS}

    for path in technical_paths:
        core = path.startswith("core/")
        android = path.startswith("android/")
        apple = path.startswith("apple/")
        scripts = path.startswith("Build/")
        verifier = path == "vendor/rustls-platform-verifier"
        gitmodules = path == ".gitmodules"

        result["rust"] |= core or path == ".github/workflows/rust.yml"
        result["security"] |= (
            path in {
                "core/Cargo.lock", "core/Cargo.toml",
                ".github/workflows/dependency-security.yml",
                "Build/rustsec_gate.py", "Build/test_rustsec_gate.py",
            }
            or (core and path.endswith("/Cargo.toml"))
            or path.startswith(".cargo/") or path.startswith("core/.cargo/")
        )
        result["armv7"] |= core
        result["android"] |= (
            android or core or verifier or gitmodules
            or path == ".github/workflows/android.yml"
            or path == "Build/versions/android.properties"
        )
        result["apple"] |= (
            apple or core or path == ".github/workflows/apple.yml"
            or path in {"Build/versions/ios.properties", "Build/versions/macos.properties"}
        )

        native_manifest = (
            path.startswith("core/crates/") and
            (path.endswith("/Cargo.toml") or path.endswith("/build.rs"))
        )
        result["fdroid"] |= (
            path.startswith("fdroid/metadata/")
            or path.startswith("android/Build/")
            or path.startswith("android/gradle/")
            or path.startswith("android/rustls-platform-verifier/")
            or path in FDROID_BUILD_FILES
            or native_manifest or verifier
        )
        result["contracts"] |= (
            scripts
            or path.startswith(".github/workflows/")
            or path.startswith("android/Build/")
            or path.startswith("apple/ios/Build/")
            or path.startswith("apple/macos/Build/")
            or path == ".github/dependabot.yml"
            or (path.startswith("fdroid/") and path.endswith(".py"))
        )

    # The full F-Droid job already builds armeabi-v7a. Avoid duplicating that
    # expensive architecture build in Android when F-Droid is selected.
    if result["fdroid"]:
        result["armv7"] = False
    return result


def pull_request_base(pr_head: str, repo: Path = ROOT) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", pr_head):
        raise ValueError("PR head must be a full lowercase Git commit SHA")
    parents = subprocess.check_output(
        ["git", "rev-list", "--parents", "-n", "1", "HEAD"], cwd=repo, text=True,
    ).strip().split()
    if len(parents) != 3 or parents[2] != pr_head:
        raise ValueError("Checkout must be the two-parent GitHub merge commit for the expected PR head")
    return parents[1]


def changed_paths(base: str, repo: Path = ROOT) -> list[str]:
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("PR base must be a full lowercase Git commit SHA")
    subprocess.run(
        ["git", "cat-file", "-e", f"{base}^{{commit}}"],
        cwd=repo, check=True, stdout=subprocess.DEVNULL,
    )
    # --no-renames includes BOTH the removed and added paths for a rename.
    # This is intentionally conservative: no job may disappear due to a move.
    output = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD"],
        cwd=repo,
    )
    return [
        name for name in output.decode("utf-8", errors="surrogateescape").split("\0")
        if name
    ]


def evaluate_needs(needs: dict) -> list[str]:
    failures: list[str] = []
    changed = needs.get("changes", {})
    if changed.get("result") != "success":
        return [f"Change detection did not succeed: {changed.get('result')}"]
    flags = changed.get("outputs", {})
    for job in JOBS:
        selected = flags.get(job)
        if selected not in ("true", "false"):
            failures.append(f"{job}: missing or invalid selector output {selected!r}")
            continue
        observed = needs.get(job, {}).get("result")
        expected = "success" if selected == "true" else "skipped"
        if observed != expected:
            failures.append(
                f"{job}: selected={selected}, expected={expected}, got={observed}"
            )
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    detect = commands.add_parser("detect")
    comparison = detect.add_mutually_exclusive_group(required=True)
    comparison.add_argument("--base", help="Explicit base SHA for local comparisons")
    comparison.add_argument("--pr-head", help="Expected PR head; derive base from the checked-out merge commit")
    commands.add_parser("verify")
    args = parser.parse_args()

    if args.command == "detect":
        try:
            base = pull_request_base(args.pr_head) if args.pr_head else args.base
            paths = changed_paths(base)
        except (ValueError, subprocess.CalledProcessError) as exc:
            print(f"::error::CI file detection failed: {exc}", file=sys.stderr)
            return 1
        chosen = select_jobs(paths)
        print(f"CI comparison base: {base}")
        if "GITHUB_OUTPUT" in os.environ:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                out.write(f"base_sha={base}\n")
        print(f"CI changed files: {len(paths)}")
        for name in SELECTORS:
            value = "true" if chosen[name] else "false"
            print(f"{name}={value}")
            if "GITHUB_OUTPUT" in os.environ:
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                    out.write(f"{name}={value}\n")
        return 0

    try:
        needs = json.loads(os.environ["NEEDS_JSON"])
    except (KeyError, ValueError) as exc:
        print(f"::error::Missing or malformed CI needs: {exc}", file=sys.stderr)
        return 1
    failures = evaluate_needs(needs)
    if failures:
        for message in failures:
            print(f"::error::{message}", file=sys.stderr)
        return 1
    print("CI Gate: all selected jobs succeeded; non-selected jobs were skipped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
