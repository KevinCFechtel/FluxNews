#!/usr/bin/env python3
"""Fast, offline contract tests for selective CI and required gate behavior."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from ci_gate import JOBS, changed_paths, evaluate_needs, pull_request_base, select_jobs


def selectors(*paths: str) -> dict[str, bool]:
    return select_jobs(list(paths))


def selected(*paths: str) -> set[str]:
    return {key for key, run in selectors(*paths).items() if run and key in JOBS}


def needs(selected_jobs: set[str]) -> dict:
    data = {
        "changes": {
            "result": "success",
            "outputs": {job: "true" if job in selected_jobs else "false" for job in JOBS},
        }
    }
    for job in JOBS:
        data[job] = {"result": "success" if job in selected_jobs else "skipped"}
    return data


class CISelectionTests(unittest.TestCase):
    def test_docs_only_has_no_expensive_jobs(self):
        self.assertEqual(selected("README.md", "docs/MOBILE_PRODUCT_SEMANTICS.md"), set())

    def test_rust_source_checks_all_consumers_and_armv7_without_full_fdroid(self):
        paths = selectors("core/crates/flux-core/src/lib.rs")
        self.assertEqual(
            {key for key, run in paths.items() if run and key in JOBS},
            {"rust", "android", "apple"},
        )
        self.assertTrue(paths["armv7"])

    def test_rust_dependencies_include_fdroid_without_duplicate_armv7(self):
        paths = selectors("core/Cargo.lock")
        self.assertEqual(
            {key for key, run in paths.items() if run and key in JOBS},
            {"rust", "android", "apple", "fdroid", "security"},
        )
        self.assertFalse(paths["armv7"])

    def test_rust_toolchain_checks_all_consumers_without_duplicate_armv7(self):
        self.assertEqual(selected("rust-toolchain.toml"), set(JOBS))
        self.assertFalse(selectors("rust-toolchain.toml")["armv7"])

    def test_android_ui_only(self):
        self.assertEqual(selected("android/app/src/main/example.kt"), {"android"})

    def test_apple_client_only(self):
        self.assertEqual(selected("apple/ios/FluxNews/App.swift"), {"apple"})

    def test_android_gradle_modification(self):
        self.assertEqual(
            selected("android/app/build.gradle.kts"), {"android", "fdroid"}
        )

    def test_android_release_tooling(self):
        self.assertEqual(
            selected("android/Build/build-app.sh"), {"android", "fdroid", "contracts"}
        )

    def test_apple_build_script(self):
        self.assertEqual(
            selected("apple/ios/Build/build-app.sh"), {"apple", "contracts"}
        )

    def test_fdroid_recipe_python(self):
        self.assertEqual(
            selected("fdroid/prepare_native_recipe.py"), {"fdroid", "contracts"}
        )

    def test_fdroid_submission_only_needs_contracts(self):
        for path in ("fdroid/submit_native.py", "fdroid/submission_metadata.py",
                     "fdroid/submission_release.py", ".github/workflows/fdroid-submit.yml"):
            self.assertEqual(selected(path), {"contracts"})

    def test_fdroid_recipe_yaml(self):
        self.assertEqual(
            selected("fdroid/metadata/de.circle_dev.flux_news.yml"), {"fdroid"}
        )

    def test_shared_submodule(self):
        self.assertEqual(
            selected(".gitmodules", "vendor/rustls-platform-verifier"),
            {"android", "fdroid"},
        )

    def test_android_version_bumps(self):
        self.assertEqual(
            selected("Build/versions/android.properties"),
            {"android", "fdroid", "contracts"},
        )

    def test_markdown_never_selects_technical_jobs(self):
        markdown_paths = (
            "README.md",
            "docs/ANDROID_WEBLATE_LOCALIZATION.md",
            "android/app/src/androidTest/README.md",
            "apple/macos/FluxNews/Assets/AppIconSource/README.md",
            "core/README.md",
            "fdroid/README.md",
            "Build/README.md",
            ".github/DEPENDENCY_AUTOMATION.md",
        )
        self.assertEqual(selected(*markdown_paths), set())
        self.assertFalse(any(selectors(*markdown_paths).values()))

    def test_markdown_does_not_mask_real_technical_changes(self):
        self.assertEqual(
            selected(
                "android/app/src/androidTest/README.md",
                "android/app/src/main/example.kt",
            ),
            {"android"},
        )

    def test_ci_control_always_exercises_all_jobs(self):
        self.assertEqual(selected(".github/workflows/ci.yml"), set(JOBS))
        self.assertEqual(selected("Build/ci_gate.py"), set(JOBS))
        self.assertTrue(selectors(".github/workflows/ci.yml")["armv7"])

    def test_leaf_workflow_change_checks_itself_and_cheap_contracts(self):
        self.assertEqual(selected(".github/workflows/rust.yml"), {"rust", "contracts"})

    def test_every_workflow_change_checks_toolchain_contracts(self):
        for path in ("android-signing-diagnostic.yml", "new-workflow.yml"):
            self.assertEqual(selected(f".github/workflows/{path}"), {"contracts"})

    def test_dependabot_group_changes_require_cheap_contracts(self):
        self.assertEqual(selected(".github/dependabot.yml"), {"contracts"})

    def test_security_tooling_selects_audit_and_cheap_contracts_only(self):
        for path in ("Build/rustsec_gate.py", "Build/test_rustsec_gate.py",
                     ".github/workflows/dependency-security.yml"):
            self.assertEqual(selected(path), {"security", "contracts"})

    def test_core_manifests_and_audit_config_require_security_gate(self):
        for path in ("core/Cargo.toml", "core/crates/flux-core/Cargo.toml",
                     ".cargo/audit.toml", "core/.cargo/audit.toml"):
            self.assertIn("security", selected(path))

    def test_archived_flutter_does_not_build_native(self):
        self.assertEqual(
            selected("Archived/Flutter/docs/OLD.md"), set()
        )


class GitComparisonTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name)
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.name", "CI Test")
        self.git("config", "user.email", "ci@example.invalid")
        self.event_base = self.commit("README.md", "Initial state")

    def git(self, *args):
        return subprocess.check_output(
            ["git", *args], cwd=self.repo, text=True, stderr=subprocess.PIPE,
        ).strip()

    def commit(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.git("add", path)
        self.git("commit", "--quiet", "-m", path)
        return self.git("rev-parse", "HEAD")

    def merge_pr_after_main_advances(self):
        self.git("checkout", "--quiet", "-b", "pr")
        pr_head = self.commit("android/app/build.gradle.kts", "Android SDK change")
        self.git("checkout", "--quiet", "main")
        self.commit("apple/ios/FluxNews/App.swift", "Unrelated Apple change")
        actual_base = self.commit("core/Cargo.lock", "Unrelated dependency change")
        self.git("merge", "--quiet", "--no-ff", "-m", "Proposed PR merge", "pr")
        return pr_head, actual_base

    def test_intervening_main_changes_are_not_attributed_to_android_pr(self):
        pr_head, actual_base = self.merge_pr_after_main_advances()
        base = pull_request_base(pr_head, self.repo)
        self.assertEqual(base, actual_base)
        self.assertNotEqual(base, self.event_base)
        self.assertEqual(changed_paths(base, self.repo), ["android/app/build.gradle.kts"])
        self.assertEqual(
            {job for job, run in select_jobs(changed_paths(base, self.repo)).items() if run},
            {"android", "fdroid"},
        )
        self.assertIn("core/Cargo.lock", changed_paths(self.event_base, self.repo))
        self.assertIn("apple/ios/FluxNews/App.swift", changed_paths(self.event_base, self.repo))

    def test_merge_checkout_must_match_expected_pr_head(self):
        self.merge_pr_after_main_advances()
        with self.assertRaises(ValueError):
            pull_request_base(self.event_base, self.repo)

    def test_plain_head_checkout_is_rejected(self):
        with self.assertRaises(ValueError):
            pull_request_base(self.event_base, self.repo)

    def test_invalid_or_abbreviated_pr_head_is_rejected(self):
        for value in ("", "HEAD", self.event_base[:8], "--all"):
            with self.assertRaises(ValueError):
                pull_request_base(value, self.repo)

    def test_deleted_and_added_paths_are_both_checked(self):
        self.commit("apple/ios/old.swift", "Same content")
        base = self.git("rev-parse", "HEAD")
        self.git("mv", "apple/ios/old.swift", "apple/ios/new.swift")
        self.git("commit", "--quiet", "-m", "Rename")
        self.assertEqual(
            changed_paths(base, self.repo),
            ["apple/ios/new.swift", "apple/ios/old.swift"],
        )


class CIGateTests(unittest.TestCase):
    def test_all_selected_success(self):
        self.assertEqual(evaluate_needs(needs(set(JOBS))), [])

    def test_docs_only_requires_skipped_jobs(self):
        self.assertEqual(evaluate_needs(needs(set())), [])

    def test_selected_failure_blocks(self):
        data = needs({"rust", "android"})
        data["android"]["result"] = "failure"
        self.assertTrue(evaluate_needs(data))

    def test_selected_skipped_blocks(self):
        data = needs({"rust"})
        data["rust"]["result"] = "skipped"
        self.assertTrue(evaluate_needs(data))

    def test_selected_cancelled_blocks(self):
        data = needs({"apple"})
        data["apple"]["result"] = "cancelled"
        self.assertTrue(evaluate_needs(data))

    def test_security_regressions_or_missing_audit_block_required_ci_gate(self):
        for result in ("failure", "skipped", "cancelled", None):
            data = needs({"security"})
            data["security"]["result"] = result
            self.assertTrue(evaluate_needs(data))

    def test_unexpected_job_execution_blocks(self):
        data = needs(set())
        data["fdroid"]["result"] = "success"
        self.assertTrue(evaluate_needs(data))

    def test_detection_error_blocks(self):
        data = needs(set())
        data["changes"]["result"] = "failure"
        self.assertTrue(evaluate_needs(data))

    def test_missing_output_blocks(self):
        data = needs({"rust"})
        del data["changes"]["outputs"]["rust"]
        self.assertTrue(evaluate_needs(data))


if __name__ == "__main__":
    unittest.main()
