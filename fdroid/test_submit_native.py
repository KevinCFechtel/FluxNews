#!/usr/bin/env python3
"""Offline fixtures for the native F-Droid submission (no GitLab writes)."""

import base64
from copy import deepcopy
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from submission_metadata import LEGACY_UPDATE_DATA, Metadata, approved_recipe, extend_metadata
from submission_release import (
    ABIS, APP, DEVELOPER_KEY, FDROID_KEY, Release, inputs, resolve_release,
    verify_badging, verify_checksums, verify_reproducibility, verify_signer,
)
from submit_native import DataRepo, GitLab, METADATA, TEMPLATE, UPSTREAM, publish, snapshot

SHA = "a" * 40
HEAD = "b" * 40
BASE = "c" * 40
VERSION = "3.2.1"
CODE = 2026120301
BRANCH = f"fluxnews-native-v{VERSION}-{CODE}"
RELEASE = Release(f"android/v{VERSION}", VERSION, CODE, SHA, 42, "f" * 64, "e" * 64)
PATH = f"metadata/{APP}/signatures/{CODE}/APKSigningBlock"
SIGNATURES = {PATH: b"signature fixture"}
FORK = "https://gitlab.com/example/fdroiddata.git"
METADATA_SOURCE = f"""SourceCode: https://example.org/maintainer-source
RepoType: git
Repo: https://github.com/KevinCFechtel/FluxNews.git

Builds:
  # Retain this historical comment and exact spacing.
  - versionName: 2.3.2
    versionCode: 2026090504
    commit: legacy
    scanignore:
      - vendor/flutter/bin/cache

AllowedAPKSigningKeys:
  - {DEVELOPER_KEY}
  - {FDROID_KEY}

AutoUpdateMode: None
UpdateCheckMode: Tags
VercodeOperation:
  - '%c + 1'
  - '%c + 2'
  - '%c + 3'
UpdateCheckData: {LEGACY_UPDATE_DATA}
CurrentVersion: 2.3.2
CurrentVersionCode: 2026090504
"""


class ReleaseTests(unittest.TestCase):
    def test_inputs(self):
        for tag in (RELEASE.tag, f"v{VERSION}"):
            self.assertEqual(inputs(tag, "update", "42"), VERSION)
        for values in (
            ("", "validate", ""), ("macos/v3.0.0", "submit", ""),
            ("v3.0.0\n", "submit", ""), (RELEASE.tag, "other", ""),
            (RELEASE.tag, "update", ""), (RELEASE.tag, "update", "1;false"),
            (RELEASE.tag, "update", "0"), (RELEASE.tag, "submit", "42"),
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                inputs(*values)

    def resolve(self, tag, *, release_edits=None, wrong_ref=None, source_version=VERSION):
        data = {
            "tag_name": tag, "draft": False, "prerelease": False, "immutable": True,
            "published_at": "2026-12-03T10:00:00Z", "id": 42, "target_commitish": SHA,
            "body": (f"# FluxNews {VERSION} ({'android' if tag.startswith('android/') else 'all'})"
                     f"\n\nSource: {SHA}\n\n## Android\n"),
            "assets": [
                {"name": name, "state": "uploaded", "size": 20, "digest": f"sha256:{digest}"}
                for name, digest in ((RELEASE.apk_name, RELEASE.apk_sha256), ("SHA256SUMS", RELEASE.sums_sha256))
            ],
        }
        data.update(release_edits or {})

        def gh(path, *, raw=False):
            if path.startswith("releases/tags/"):
                return data
            if path.startswith("git/ref/tags/"):
                ref = path.removeprefix("git/ref/tags/")
                return {"ref": f"refs/tags/{ref}", "object": {"type": "commit", "sha": HEAD if ref == wrong_ref else SHA}}
            self.assertTrue(raw)
            self.assertEqual(path, f"contents/Build/versions/android.properties?ref={SHA}")
            return f"VERSION_NAME={source_version}\nBUILD_NUMBER={CODE}\n"

        with patch("submission_release.github", side_effect=gh):
            return resolve_release(tag)

    def test_android_and_combined_release(self):
        for tag in (RELEASE.tag, f"v{VERSION}"):
            self.assertEqual(self.resolve(tag), replace(RELEASE, tag=tag))

    def test_reject_contradictory_release_provenance(self):
        for edits in (
            {"draft": True}, {"prerelease": True}, {"immutable": False}, {"published_at": None},
            {"target_commitish": HEAD}, {"assets": []}, {"body": f"Source: {SHA}\nSource: {HEAD}"},
        ):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.resolve(RELEASE.tag, release_edits=edits)
        with self.assertRaises(ValueError):
            self.resolve(f"v{VERSION}", wrong_ref=f"android/v{VERSION}")
        with self.assertRaises(ValueError):
            self.resolve(RELEASE.tag, source_version="3.9.9")
        with patch("submission_release.github", side_effect=subprocess.CalledProcessError(1, ["gh"])):
            with self.assertRaises(subprocess.CalledProcessError):
                resolve_release(RELEASE.tag)

    def test_checksums_and_apk_identity(self):
        with TemporaryDirectory() as directory:
            apk = Path(directory) / "asset.apk"
            sums = Path(directory) / "SHA256SUMS"
            with ZipFile(apk, "w") as archive:
                for abi in ABIS:
                    archive.writestr(f"lib/{abi}/libflux_uniffi.so", b"fixture")
            apk_hash = hashlib.sha256(apk.read_bytes()).hexdigest()
            sums.write_text(f"{apk_hash}  {RELEASE.apk_name}\n")
            release = replace(RELEASE, apk_sha256=apk_hash, sums_sha256=hashlib.sha256(sums.read_bytes()).hexdigest())
            verify_checksums(release, apk, sums)
            badging = f"package: name='{APP}' versionCode='{CODE}' versionName='{VERSION}'"
            verify_badging(release, apk, badging)
            for value in (APP, str(CODE), VERSION):
                with self.assertRaises(ValueError):
                    verify_badging(release, apk, badging.replace(value, "wrong"))
            sums.write_text(f"{apk_hash}  wrong.apk\n")
            with self.assertRaises(ValueError):
                verify_checksums(replace(release, sums_sha256=hashlib.sha256(sums.read_bytes()).hexdigest()), apk, sums)
            sums.write_text(f"{apk_hash}  {RELEASE.apk_name}\n")
            apk.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                verify_checksums(release, apk, sums)
            with ZipFile(apk, "w") as archive:
                archive.writestr("lib/arm64-v8a/libflux_uniffi.so", b"fixture")
            with self.assertRaisesRegex(ValueError, "library"):
                verify_badging(release, apk, badging)

    def test_developer_signer_and_no_second_signer(self):
        certificate = b"DER fixture"
        fingerprint = hashlib.sha256(certificate).hexdigest()
        pem = base64.b64encode(certificate).decode()
        signer = f"Signer #1 certificate SHA-256 digest: {fingerprint}\n"
        with patch("submission_release.DEVELOPER_KEY", fingerprint):
            info = signer + f"-----BEGIN CERTIFICATE-----\n{pem}\n-----END CERTIFICATE-----"
            self.assertEqual(verify_signer(info), certificate)
            with self.assertRaises(ValueError):
                verify_signer(info.replace(fingerprint, FDROID_KEY))
            with self.assertRaises(ValueError):
                verify_signer(signer.replace("#1", "#2") + info)
            with self.assertRaises(ValueError):
                verify_signer(signer)

    def test_reproduction_rejects_mismatch_and_missing_build(self):
        with TemporaryDirectory() as directory, patch("apksigcopier.do_patch") as replay:
            root = Path(directory)
            unsigned, output = root / "unsigned.apk", root / "replayed.apk"
            with self.assertRaises(ValueError):
                verify_reproducibility(RELEASE, root, unsigned, output)
            replay.assert_not_called()
            unsigned.write_bytes(b"source build")
            output.write_bytes(b"copied signature result")
            with self.assertRaisesRegex(ValueError, "differs"):
                verify_reproducibility(RELEASE, root, unsigned, output)
            release = replace(RELEASE, apk_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
            verify_reproducibility(release, root, unsigned, output)
            self.assertIn(f"/signatures/{CODE}", replay.call_args.args[0])


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.base = Metadata(METADATA_SOURCE)
        self.recipe, self.desired = approved_recipe(TEMPLATE.read_text(), RELEASE)
        self.initial = extend_metadata(self.base, self.recipe, self.desired, RELEASE)

    def test_append_retains_history_and_disables_flutter_auto_checks(self):
        result = Metadata(self.initial)
        self.assertIn(METADATA_SOURCE.split("Builds:\n")[1].split("\n\n")[0], self.initial)
        self.assertEqual(result.data["AllowedAPKSigningKeys"], self.base.data["AllowedAPKSigningKeys"])
        self.assertEqual(result.data["CurrentVersionCode"], CODE)
        self.assertEqual(result.data["CurrentVersion"], VERSION)
        self.assertEqual(result.data["UpdateCheckMode"], "None")
        self.assertNotIn("VercodeOperation", result.data)
        self.assertNotIn("UpdateCheckData", result.data)
        self.assertNotIn("Binaries", result.data)
        self.assertNotIn("FLUX_NATIVE_COMMIT", self.initial)

    def test_reject_duplicate_nonmonotonic_and_scanner_exceptions(self):
        for candidate in (Metadata(self.initial), Metadata(METADATA_SOURCE.replace("2026090504", str(CODE + 1)))):
            with self.assertRaisesRegex(ValueError, "already exists"):
                extend_metadata(candidate, self.recipe, self.desired, RELEASE)
        with self.assertRaisesRegex(ValueError, "scanner"):
            approved_recipe(TEMPLATE.read_text().replace("    subdir: android", "    subdir: android\n    scanignore: [android]"), RELEASE)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            Metadata(METADATA_SOURCE + "CurrentVersionCode: 5\n")

    def test_review_recipe_correction_and_new_upstream_edits(self):
        recipe = self.recipe.replace("apt-get install -y rustup", "apt-get install -y --no-install-recommends rustup")
        desired = deepcopy(self.desired)
        desired["sudo"][1] = "apt-get install -y --no-install-recommends rustup"
        branch_text = self.initial.replace("apt-get install -y rustup", desired["sudo"][1])
        branch_text += "Summary: Maintainer correction\n"
        upstream = Metadata(METADATA_SOURCE.replace("maintainer-source", "updated-upstream-source").replace("commit: legacy", "commit: newer-history"))
        review = (self.base, Metadata(branch_text), self.desired)
        result = extend_metadata(upstream, recipe, desired, RELEASE, review=review)
        self.assertIn("Summary: Maintainer correction", result)
        self.assertIn("commit: newer-history", result)
        self.assertIn("updated-upstream-source", result)
        self.assertEqual(Metadata(result).build(CODE), desired)
        with self.assertRaisesRegex(ValueError, "incorporate the review edit"):
            extend_metadata(upstream, self.recipe, self.desired, RELEASE, review=review)
        with self.assertRaisesRegex(ValueError, "conflict"):
            upstream = Metadata(upstream.text + "Summary: Other summary\n")
            extend_metadata(upstream, recipe, desired, RELEASE, review=review)

    def test_release_sha_cannot_be_substituted_in_review(self):
        altered = Metadata(self.initial.replace(SHA, HEAD))
        with self.assertRaisesRegex(ValueError, "immutable release"):
            extend_metadata(self.base, self.recipe, self.desired, RELEASE, review=(self.base, altered, self.desired))


class GitLabTests(unittest.TestCase):
    def setUp(self):
        self.lab = GitLab.__new__(GitLab)
        self.lab.upstream, self.lab.fork = 1, 2
        self.mr = {
            "iid": 11, "state": "opened", "source_project_id": 2, "target_project_id": 1,
            "source_branch": BRANCH, "target_branch": "master", "sha": HEAD,
            "description": f"<!-- {RELEASE.marker} -->",
            "web_url": f"https://gitlab.com/{UPSTREAM}/-/merge_requests/11",
        }

    def test_reject_wrong_iid_closed_foreign_or_unrelated_merge_request(self):
        for edits in (
            {"iid": 12}, {"state": "closed"}, {"state": "merged"}, {"target_project_id": 3},
            {"source_project_id": 3}, {"source_branch": "master"}, {"description": "Unrelated"},
            {"description": f"<!-- {RELEASE.marker.replace(SHA, HEAD)} -->"},
        ):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.lab.verify_mr(self.mr | edits, 11, BRANCH, RELEASE)

    def test_duplicate_detection(self):
        with patch.object(self.lab, "merge_requests", side_effect=([self.mr], [])), \
                patch.object(self.lab, "get_mr", return_value=self.mr):
            self.assertEqual(self.lab.find_duplicate(BRANCH, RELEASE), self.mr)
        alternative = {"source_branch": "manual-review", "iid": 12, "title": f"Flux News {VERSION}"}
        with patch.object(self.lab, "merge_requests", side_effect=([], [alternative])):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                self.lab.find_duplicate(BRANCH, RELEASE)
        with patch.object(self.lab, "merge_requests", side_effect=([], [self.mr])):
            with self.assertRaisesRegex(ValueError, "already uses this branch"):
                self.lab.verify_unused_branch(BRANCH)

    def test_gitlab_creation_targets_official_repository_and_includes_evidence(self):
        with patch.dict(os.environ, GITHUB_RUN_ID="42"):
            options = self.lab.creation_options(RELEASE, True)
        self.assertIn("merge_request.create", options)
        self.assertIn(f"merge_request.target_project={UPSTREAM}", options)
        description = next(option for option in options if option.startswith("merge_request.description="))
        self.assertIn("Jetpack Compose", description)
        self.assertIn(RELEASE.marker, description)
        self.assertIn("does not establish", description)
        self.assertIn(r"\n\n", description)
        self.assertNotIn("\n", description)

    @patch("submit_native.summary")
    def test_publish_submit_update_and_noop(self, summary):
        lab = Mock()
        lab.get_mr.return_value = self.mr
        lab.find_duplicate.side_effect = [None, self.mr]
        lab.creation_options.return_value = ("merge_request.create",)
        repo = Mock()
        repo.commit.return_value = "d" * 40
        lab.verify_mr.return_value = repo.commit.return_value
        repo.remote_sha.return_value = BASE
        plan = dict(branch=BRANCH, upstream=BASE, tree="e" * 40, first_native=True,
                    files={METADATA: "hash", PATH: "hash"})
        publish(repo, lab, plan | dict(mode="submit", mr=None, head=None), RELEASE, "fake")
        repo.push.assert_called_once_with(BRANCH, repo.commit.return_value, None, "fake",
                                          options=lab.creation_options.return_value)
        lab.creation_options.assert_called_once()
        self.assertIn("!11", summary.call_args.args[0])

        repo.reset_mock()
        lab.reset_mock()
        lab.verify_mr.return_value = HEAD
        update = plan | dict(mode="update", mr=11, head=HEAD)
        repo.changes.return_value = {METADATA, "metadata/other.yml"}
        publish(repo, lab, update, RELEASE, "fake")
        lab.creation_options.assert_not_called()
        repo.push.assert_called_once_with(BRANCH, repo.commit.return_value, HEAD, "fake")
        self.assertIn(METADATA, summary.call_args.args[0])
        self.assertNotIn("metadata/other.yml", summary.call_args.args[0])

        repo.push.reset_mock()
        repo.changes.return_value = set()
        repo.git.return_value = BASE.encode()
        publish(repo, lab, update, RELEASE, "fake")
        repo.push.assert_not_called()
        self.assertIn("unchanged", summary.call_args.args[0])

        repo.remote_sha.return_value = SHA
        with self.assertRaisesRegex(ValueError, "upstream advanced"):
            publish(repo, lab, update, RELEASE, "fake")
        repo.push.assert_not_called()

        repo.remote_sha.return_value = HEAD
        publish(repo, lab, plan | dict(mode="submit", mr=11, head=HEAD), RELEASE, "fake")
        repo.push.assert_not_called()
        lab.creation_options.assert_not_called()

        repo.remote_sha.return_value = BASE
        lab.find_duplicate.side_effect = None
        lab.find_duplicate.return_value = None
        with self.assertRaisesRegex(ValueError, "requires a new fork branch"):
            publish(repo, lab, plan | dict(mode="submit", mr=None, head=HEAD), RELEASE, "fake")
        repo.push.assert_not_called()

    def test_submit_refuses_existing_branch_without_matching_merge_request(self):
        repo = Mock()
        repo.remote_sha.return_value = HEAD
        lab = Mock()
        lab.find_duplicate.return_value = None
        with self.assertRaisesRegex(ValueError, "without the matching open request"):
            snapshot(repo, lab, RELEASE, "submit", None, SIGNATURES)
        repo.fetch_branch.assert_not_called()

    def test_plan_rejects_out_of_scope_paths_and_tampered_signature(self):
        repo = DataRepo.__new__(DataRepo)
        repo.upstream = BASE
        repo.git = Mock(return_value=BASE.encode())
        repo.changes = Mock(return_value={METADATA, PATH, ".gitlab-ci.yml"})
        with self.assertRaisesRegex(ValueError, "unexpected files"):
            repo.review(HEAD, RELEASE, SIGNATURES)
        repo.changes.return_value = {METADATA, PATH}
        repo.blob = Mock(return_value=b"changed")
        with self.assertRaisesRegex(ValueError, "signature files differ"):
            repo.review(HEAD, RELEASE, SIGNATURES)

    def test_validate_does_not_consult_the_fork_or_merge_requests(self):
        repo = Mock(upstream=BASE, fork_url=None)
        repo.git.return_value = b""
        repo.blob.return_value = METADATA_SOURCE.encode()
        plan, files = snapshot(repo, None, RELEASE, "validate", None, SIGNATURES)
        repo.remote_sha.assert_not_called()
        self.assertEqual(files[PATH], SIGNATURES[PATH])
        self.assertEqual(plan["release"]["sha"], SHA)
        self.assertIsNone(plan["mr"])

    def test_git_objects_keep_history_and_reject_a_racing_branch(self):
        with TemporaryDirectory() as directory:
            local = Path(directory) / "local.git"
            remote = Path(directory) / "remote.git"
            for path in (local, remote):
                subprocess.run(["git", "init", "--bare", path], check=True, capture_output=True)
            repo = DataRepo.__new__(DataRepo)
            repo.root, repo.fork_url = local, remote.as_uri()
            historic = f"metadata/{APP}/signatures/2026090504/APKSigningBlock"
            repo.upstream = repo.git("mktree", input=b"").decode().strip()
            base_tree = repo.build_tree({METADATA: METADATA_SOURCE.encode(), historic: b"old bytes"})
            repo.upstream = repo.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.org",
                                     "commit-tree", base_tree, "-m", "upstream").decode().strip()

            lab = Mock()
            lab.find_duplicate.return_value = None
            plan, _ = snapshot(repo, lab, RELEASE, "submit", None, SIGNATURES)
            initial = repo.commit(plan["tree"], None, RELEASE)
            repo.push(BRANCH, initial, None, "fake")
            self.assertEqual(repo.blob(initial, historic), b"old bytes")
            self.assertEqual(repo.blob(initial, PATH), SIGNATURES[PATH])
            self.assertEqual(repo.review(initial, RELEASE, SIGNATURES)[2]["commit"], SHA)

            later = repo.commit(plan["tree"], initial, RELEASE)
            repo.push(BRANCH, later, initial, "fake")
            racing_update = repo.commit(plan["tree"], later, RELEASE)
            # later is an ancestor of racing_update, so git would accept this
            # without the exact-head check in the push hook.
            with self.assertRaises(subprocess.CalledProcessError):
                repo.push(BRANCH, racing_update, initial, "fake")
            self.assertEqual(repo.remote_sha(repo.fork_url, BRANCH), later)


if __name__ == "__main__":
    unittest.main()
