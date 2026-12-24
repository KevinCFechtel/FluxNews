#!/usr/bin/env python3
"""Offline fixtures for the native F-Droid submission (no GitLab writes)."""

import base64
from copy import deepcopy
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from submission_metadata import LEGACY_UPDATE_DATA, NATIVE_UPDATE_POLICY, Metadata, approved_recipe, extend_metadata
from submission_release import (
    ABIS, APP, DEVELOPER_KEY, FDROID_KEY, Release, inputs, resolve_release,
    verify_badging, verify_checksums, verify_reproducibility, verify_signed_candidate, verify_signer,
)
from submit_native import (
    DataRepo, GitLab, GitLabReadError, METADATA, TARGET, TEMPLATE, UPSTREAM, UpstreamAdvanced,
    publish, publish_snapshot, snapshot, source_library_names,
)

SHA = "a" * 40
HEAD = "b" * 40
BASE = "c" * 40
VERSION = "3.2.1"
CODE = 2026120301
BRANCH = f"fluxnews-native-v{VERSION}-{CODE}"
RELEASE = Release(VERSION, CODE, SHA, f"android/v{VERSION}", 42, "f" * 64, "e" * 64)
PATH = f"metadata/{APP}/signatures/{CODE}/APKSigningBlock"
SIGNATURES = {PATH: b"signature fixture"}
FORK = "https://gitlab.com/example/fdroiddata.git"
HISTORIC_SIGNATURE = f"metadata/{APP}/signatures/2026090504/APKSigningBlock"
OTHER_APP = "metadata/org.example.other.yml"
OTHER_SIGNATURE = "metadata/org.example.other/signatures/4/APKSigningBlock"
OTHER_SRCLIB = "srclibs/iperf3.yml"
USED_SRCLIB = "srclibs/reproducible-apk-tools.yml"
METADATA_SOURCE = f"""SourceCode: https://example.org/maintainer-source
RepoType: git
Repo: https://github.com/KevinCFechtel/FluxNews.git

Builds:
  # Retain this historical comment and exact spacing.
  - versionName: 2.3.2
    versionCode: 2026090504
    commit: legacy
    srclibs:
      - iperf3@legacy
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
        for tag in (RELEASE.tag, f"v{VERSION}", f"{RELEASE.tag}-build.{CODE}"):
            self.assertEqual(inputs(tag, "update", "42"), VERSION)
        for values in (
            ("", "validate", ""), ("macos/v3.0.0", "submit", ""),
            (f"v{VERSION}-build.{CODE}", "validate", ""),
            (f"{RELEASE.tag}-build.0{CODE}", "validate", ""),
            (f"{RELEASE.tag}-build.2100000001", "validate", ""),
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

    def test_android_revision_binds_tag_and_version_code(self):
        tag = f"{RELEASE.tag}-build.{CODE}"
        self.assertEqual(self.resolve(tag), replace(RELEASE, tag=tag, android_revision=True))
        with self.assertRaisesRegex(ValueError, "source versionCode"):
            self.resolve(f"{RELEASE.tag}-build.{CODE + 1}")
        with self.assertRaisesRegex(ValueError, "release SHA"):
            self.resolve(tag, wrong_ref=tag)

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

    def test_candidate_replay_checks_exact_signed_artifact(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            signed = root / RELEASE.apk_name
            signed.write_bytes(b"signed candidate")
            apk_hash = hashlib.sha256(signed.read_bytes()).hexdigest()
            (root / "SHA256SUMS").write_text(f"{apk_hash}  {RELEASE.apk_name}\n")
            unsigned = root / "unsigned.apk"
            with patch("submission_release.extract_signatures") as extract, \
                    patch("submission_release.replay_digest", return_value="0" * 64) as replay:
                with self.assertRaisesRegex(ValueError, "differs from the APK to be published"):
                    verify_signed_candidate(RELEASE, root, unsigned, root)
                extract.assert_called_once_with(RELEASE, signed, root)
                self.assertEqual(replay.call_args.args[1], unsigned)
                replay.return_value = apk_hash
                self.assertEqual(verify_signed_candidate(RELEASE, root, unsigned, root), apk_hash)
                signed.write_bytes(b"modified candidate")
                with self.assertRaisesRegex(ValueError, "APK SHA-256 mismatch"):
                    verify_signed_candidate(RELEASE, root, unsigned, root)
                self.assertEqual(replay.call_count, 2)


class SignerTests(unittest.TestCase):
    def setUp(self):
        self.certificate = b"DER fixture"
        self.fingerprint = hashlib.sha256(self.certificate).hexdigest()
        self.pem = self.encode_pem(self.certificate)
        self.v3 = f"V3.0 Signer: certificate SHA-256 digest: {self.fingerprint}\n"
        self.legacy = f"Signer #1 certificate SHA-256 digest: {self.fingerprint}\n"
        self.enterContext(patch("submission_release.DEVELOPER_KEY", self.fingerprint))

    @staticmethod
    def encode_pem(certificate):
        encoded = base64.b64encode(certificate).decode()
        return f"-----BEGIN CERTIFICATE-----\n{encoded}\n-----END CERTIFICATE-----\n"

    def test_single_developer_signer_in_current_and_legacy_formats(self):
        for signer in (self.v3, self.legacy):
            with self.subTest(signer=signer):
                self.assertEqual(verify_signer(signer + self.pem), self.certificate)

    def test_rejects_missing_wrong_or_ambiguous_signer(self):
        for signer in (
            "",
            self.v3.replace(self.fingerprint, FDROID_KEY),
            self.v3 + self.v3,
            self.legacy + self.legacy.replace("#1", "#2"),
            self.v3 + self.legacy.replace(self.fingerprint, FDROID_KEY),
            self.v3 + self.v3.replace("V3.0", "V3.1").replace(self.fingerprint, FDROID_KEY),
            self.v3 + self.legacy.replace(self.fingerprint, "invalid"),
        ):
            with self.subTest(signer=signer), self.assertRaisesRegex(ValueError, "Wrong or ambiguous APK signer"):
                verify_signer(signer + self.pem)

    def test_source_stamp_and_public_key_digests_are_not_apk_signers(self):
        other_digests = (
            f"V3.0 Signer: public key SHA-256 digest: {self.fingerprint}\n"
            f"Source Stamp Signer: certificate SHA-256 digest: {self.fingerprint}\n"
        )
        self.assertEqual(verify_signer(self.v3 + other_digests + self.pem), self.certificate)
        with self.assertRaisesRegex(ValueError, "Wrong or ambiguous APK signer"):
            verify_signer(other_digests + self.pem)

    def test_requires_exactly_one_pem_with_the_expected_fingerprint(self):
        other_pem = self.encode_pem(b"Different DER fixture")
        self.assertEqual(verify_signer(self.v3 + other_pem + self.pem), self.certificate)
        for certificates in ("", other_pem, self.pem + self.pem):
            with self.subTest(certificates=certificates), self.assertRaisesRegex(
                ValueError, "Unable to extract the verified developer certificate",
            ):
                verify_signer(self.v3 + certificates)


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.base = Metadata(METADATA_SOURCE)
        self.recipe, self.desired = approved_recipe(TEMPLATE.read_text(), RELEASE)
        self.initial = extend_metadata(self.base, self.recipe, self.desired, RELEASE)

    def test_append_retains_history_and_uses_native_update_checks(self):
        result = Metadata(self.initial)
        self.assertIn(METADATA_SOURCE.split("Builds:\n")[1].split("\n\n")[0], self.initial)
        self.assertEqual(result.data["AllowedAPKSigningKeys"], self.base.data["AllowedAPKSigningKeys"])
        self.assertEqual(result.data["CurrentVersionCode"], CODE)
        self.assertEqual(result.data["CurrentVersion"], VERSION)
        self.assertEqual(result.data["AutoUpdateMode"], "None")
        for key, value in NATIVE_UPDATE_POLICY.items():
            self.assertEqual(result.data[key], value)
            self.assertEqual(Metadata(TEMPLATE.read_text()).data[key], value)
        self.assertNotIn("VercodeOperation", result.data)
        self.assertNotIn("Binaries", result.data)
        self.assertNotIn("FLUX_NATIVE_COMMIT", self.initial)

    def test_native_update_check_reads_android_tags_and_committed_versions(self):
        pattern = NATIVE_UPDATE_POLICY["UpdateCheckMode"].removeprefix("Tags ")
        for tag in ("android/v3.0.0", "android/v3.0.0-build.2026121801"):
            self.assertIsNotNone(re.match(pattern, tag))
        for tag in ("v2.3.2", "ios/v3.0.0", "macos/v3.0.0", "android/v3.0.0-beta", "android/v3.0.0-build.01"):
            self.assertIsNone(re.match(pattern, tag))
        path, code_pattern, version_path, version_pattern = NATIVE_UPDATE_POLICY["UpdateCheckData"].split("|")
        self.assertEqual(path, "Build/versions/android.properties")
        self.assertEqual(version_path, ".")
        props = f"VERSION_NAME={VERSION}\nBUILD_NUMBER={CODE}\n"
        self.assertEqual(re.search(code_pattern, props)[1], str(CODE))
        self.assertEqual(re.search(version_pattern, props)[1], VERSION)

    def test_native_update_check_accepts_a_version_already_detected_by_fdroid(self):
        revision = replace(RELEASE, code=CODE + 1, sha=HEAD, android_revision=True)
        upstream = Metadata(self.initial.replace(
            f"CurrentVersionCode: {CODE}", f"CurrentVersionCode: {revision.code}",
        ))
        recipe, desired = approved_recipe(TEMPLATE.read_text(), revision)
        self.assertEqual(Metadata(extend_metadata(upstream, recipe, desired, revision)).build(revision.code), desired)
        wrong_name = Metadata(upstream.text.replace(f"CurrentVersion: {VERSION}", "CurrentVersion: 3.2.2"))
        with self.assertRaisesRegex(ValueError, "versionCode is not newer"):
            extend_metadata(wrong_name, recipe, desired, revision)

    def test_review_can_migrate_the_previous_disabled_update_check(self):
        disabled_policy = {"UpdateCheckMode": "UpdateCheckMode: None\n", "UpdateCheckData": ""}
        old_upstream = Metadata(self.base.edit(disabled_policy | {"VercodeOperation": ""}))
        self.assertEqual(extend_metadata(old_upstream, self.recipe, self.desired, RELEASE), self.initial)
        disabled = Metadata(Metadata(self.initial).edit(disabled_policy))
        review = (self.base, disabled, disabled)
        self.assertEqual(extend_metadata(self.base, self.recipe, self.desired, RELEASE, review=review), self.initial)
        with self.assertRaisesRegex(ValueError, "update-check policy changed"):
            extend_metadata(self.base, self.recipe, self.desired, RELEASE,
                            review=(self.base, disabled, Metadata(self.initial)))

    def test_reject_duplicate_nonmonotonic_and_scanner_exceptions(self):
        for candidate in (Metadata(self.initial), Metadata(METADATA_SOURCE.replace("2026090504", str(CODE + 1)))):
            with self.assertRaisesRegex(ValueError, "already exists"):
                extend_metadata(candidate, self.recipe, self.desired, RELEASE)
        with self.assertRaisesRegex(ValueError, "scanner"):
            template = TEMPLATE.read_text().replace("    subdir: android/app\n",
                                                    "    subdir: android/app\n    scanignore: [android]\n")
            approved_recipe(template, RELEASE)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            Metadata(METADATA_SOURCE + "CurrentVersionCode: 5\n")

    def test_revision_appends_new_code_without_changing_original_recipe(self):
        revision = replace(RELEASE, code=CODE + 1, sha=HEAD, android_revision=True)
        recipe, desired = approved_recipe(TEMPLATE.read_text(), revision)
        for subdir in ("android", "android/app"):
            with self.subTest(subdir=subdir):
                upstream = Metadata(self.initial.replace("subdir: android/app", f"subdir: {subdir}"))
                updated = Metadata(extend_metadata(upstream, recipe, desired, revision))
                self.assertEqual(updated.build(CODE), upstream.build(CODE))
                self.assertEqual(updated.build(revision.code), desired)
                self.assertTrue(updated.field_text("Builds").startswith(upstream.field_text("Builds")))
                self.assertEqual(updated.data["CurrentVersion"], VERSION)
                self.assertEqual(updated.data["CurrentVersionCode"], revision.code)
                with self.assertRaisesRegex(ValueError, "already exists"):
                    extend_metadata(upstream, recipe, desired, replace(revision, android_revision=False))

    def test_review_recipe_correction_and_new_upstream_edits(self):
        installed_tools = self.desired["sudo"][1]
        reviewed_tools = installed_tools + " cmake"
        recipe = self.recipe.replace(installed_tools, reviewed_tools)
        desired = deepcopy(self.desired)
        desired["sudo"][1] = reviewed_tools
        branch_text = self.initial.replace(installed_tools, reviewed_tools)
        branch_text += "Summary: Maintainer correction\n"
        upstream = Metadata(METADATA_SOURCE.replace("maintainer-source", "updated-upstream-source").replace("commit: legacy", "commit: newer-history"))
        review = (self.base, Metadata(branch_text), Metadata(self.initial))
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
            extend_metadata(self.base, self.recipe, self.desired, RELEASE,
                            review=(self.base, altered, Metadata(self.initial)))

    def test_review_accepts_the_adopted_packages_and_comment_removals(self):
        reviewed_tools = "apt-get install -y rustup gcc libc-dev"
        self.assertIn(reviewed_tools, self.desired["sudo"])
        old_recipe = self.recipe.replace(reviewed_tools, "apt-get install -y rustup")
        old_recipe = old_recipe.replace("\n  - versionName:", "\n  # Build comment\n  - versionName:")
        old_recipe = old_recipe.replace("    postbuild:", "    # Alignment comment\n    postbuild:")
        old_build = deepcopy(self.desired)
        old_build["sudo"][1] = "apt-get install -y rustup"
        previous = Metadata(extend_metadata(self.base, old_recipe, old_build, RELEASE))
        branch_text = previous.text.replace("  # Build comment\n", "").replace("    # Alignment comment\n", "")
        branch = Metadata(branch_text.replace("apt-get install -y rustup\n", reviewed_tools + "\n"))
        review = (self.base, branch, previous)
        self.assertEqual(extend_metadata(self.base, self.recipe, self.desired, RELEASE, review=review), self.initial)

    def test_review_updates_existing_android_layout_for_the_same_release(self):
        previous = Metadata(self.initial.replace("    subdir: android/app", "    subdir: android").replace(
            "    srclibs:\n      - reproducible-apk-tools@",
            "    output: app/build/outputs/apk/production/release/app-production-release-unsigned.apk\n"
            "    srclibs:\n      - reproducible-apk-tools@",
        ))
        review = (self.base, previous, previous)
        result = extend_metadata(self.base, self.recipe, self.desired, RELEASE, review=review)
        self.assertEqual(result, self.initial)
        self.assertNotIn("output", Metadata(result).build(CODE))

    def test_review_rejects_unadopted_text_edits(self):
        previous = Metadata(self.initial)
        for old, new, error in (
            ("    postbuild:", "    # Maintainer note\n    postbuild:", "changed recipe text"),
            ("    subdir: android/app", "    subdir: 'android/app'", "changed recipe text"),
            ("  # Retain this historical comment", "  # Changed historical comment", "historical build metadata"),
            ("RepoType: git", "RepoType: git  # External note", "unexpected application metadata"),
        ):
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, error):
                branch = Metadata(self.initial.replace(old, new))
                extend_metadata(self.base, self.recipe, self.desired, RELEASE, review=(self.base, branch, previous))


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
        repo.remote_sha.return_value = repo.commit.return_value
        lab.verify_mr.return_value = repo.commit.return_value
        plan = dict(branch=BRANCH, upstream=BASE, first_native=True,
                    files={METADATA: "hash", PATH: "hash"})
        files = {METADATA: b"metadata", **SIGNATURES}
        publish_snapshot(repo, lab, plan | dict(mode="submit", mr=None, head=None), files, RELEASE, "fake")
        repo.push.assert_called_once_with(BRANCH, repo.commit.return_value, None, "fake",
                                          options=lab.creation_options.return_value)
        lab.creation_options.assert_called_once()
        self.assertIn("!11", summary.call_args.args[0])

        repo.reset_mock()
        lab.reset_mock()
        lab.verify_mr.side_effect = [HEAD, repo.commit.return_value]
        update = plan | dict(mode="update", mr=11, head=HEAD)
        repo.changes.return_value = {METADATA, "metadata/other.yml"}
        publish_snapshot(repo, lab, update, files, RELEASE, "fake")
        lab.creation_options.assert_not_called()
        repo.push.assert_called_once_with(BRANCH, repo.commit.return_value, HEAD, "fake", options=())
        self.assertIn(METADATA, summary.call_args.args[0])
        self.assertNotIn("metadata/other.yml", summary.call_args.args[0])

        repo.push.reset_mock()
        lab.verify_mr.side_effect = None
        lab.verify_mr.return_value = HEAD
        repo.changes.return_value = set()
        repo.git.return_value = BASE.encode()
        publish_snapshot(repo, lab, update, files, RELEASE, "fake")
        repo.push.assert_not_called()
        self.assertIn("unchanged", summary.call_args.args[0])

        repo.check_upstream.side_effect = UpstreamAdvanced("Official upstream advanced before the push")
        with self.assertRaisesRegex(ValueError, "upstream advanced"):
            publish_snapshot(repo, lab, update, files, RELEASE, "fake")
        repo.push.assert_not_called()

        repo.check_upstream.side_effect = None
        publish_snapshot(repo, lab, plan | dict(mode="submit", mr=11, head=HEAD), files, RELEASE, "fake")
        repo.push.assert_not_called()
        lab.creation_options.assert_not_called()

        lab.find_duplicate.side_effect = None
        lab.find_duplicate.return_value = None
        with self.assertRaisesRegex(ValueError, "requires a new fork branch"):
            publish_snapshot(repo, lab, plan | dict(mode="submit", mr=None, head=HEAD), files, RELEASE, "fake")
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
            repo.upstream_url = local.as_uri()
            repo.upstream = repo.git("mktree", input=b"").decode().strip()
            base_tree = repo.build_tree({METADATA: METADATA_SOURCE.encode(), HISTORIC_SIGNATURE: b"old bytes"})
            repo.upstream = repo.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.org",
                                     "commit-tree", base_tree, "-m", "upstream").decode().strip()
            repo.git("update-ref", f"refs/heads/{TARGET}", repo.upstream)

            lab = Mock()
            lab.find_duplicate.return_value = None
            _, files = snapshot(repo, lab, RELEASE, "submit", None, SIGNATURES)
            tree = repo.build_tree(files)
            initial = repo.commit(tree, None, RELEASE)
            repo.push(BRANCH, initial, None, "fake")
            self.assertEqual(repo.blob(initial, HISTORIC_SIGNATURE), b"old bytes")
            self.assertEqual(repo.blob(initial, PATH), SIGNATURES[PATH])
            self.assertEqual(repo.review(initial, RELEASE, SIGNATURES)[2].build(CODE)["commit"], SHA)

            later = repo.commit(tree, initial, RELEASE)
            repo.push(BRANCH, later, initial, "fake")
            racing_update = repo.commit(tree, later, RELEASE)
            # later is an ancestor of racing_update, so git would accept this
            # without the exact-head check in the push hook.
            with self.assertRaises(subprocess.CalledProcessError):
                repo.push(BRANCH, racing_update, initial, "fake")
            self.assertEqual(repo.remote_sha(repo.fork_url, BRANCH), later)


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        local, fork = root / "upstream.git", root / "fork.git"
        for path in (local, fork):
            subprocess.run(["git", "init", "--bare", path], check=True, capture_output=True)
        self.repo = DataRepo.__new__(DataRepo)
        self.repo.root, self.repo.fork_url, self.repo.upstream_url = local, fork.as_uri(), local.as_uri()
        self.repo.upstream = self.repo.git("mktree", input=b"").decode().strip()
        self.advance({METADATA: METADATA_SOURCE.encode(), HISTORIC_SIGNATURE: b"historical",
                      OTHER_APP: b"Original foreign metadata", "config.yml": b"Official config",
                      OTHER_SRCLIB: b"Original iperf3 recipe", USED_SRCLIB: b"Original alignment recipe"})
        self.repo.refresh_upstream = Mock(wraps=self.repo.refresh_upstream)
        self.enterContext(patch("submit_native.summary"))
        actual = GitLab.__new__(GitLab)
        actual.upstream, actual.fork = 1, 2
        self.lab = Mock(upstream=actual.upstream, fork=actual.fork)
        self.lab.verify_mr.side_effect = actual.verify_mr
        self.lab.creation_options.return_value = ()
        self.lab.get_mr.side_effect = self.current_mr
        self.lab.find_duplicate.side_effect = lambda *_: self.current_mr(11)

    def advance(self, files):
        repo = self.repo
        pinned = repo.upstream
        tip = repo.remote_sha(repo.upstream_url, TARGET)
        if tip:
            repo.upstream = tip
        tree = repo.build_tree(files)
        parents = ("-p", tip) if tip else ()
        new_tip = repo.git("-c", "user.name=fixture", "-c", "user.email=fixture@example.org",
                           "commit-tree", tree, *parents, "-m", "upstream edit").decode().strip()
        repo.git("update-ref", f"refs/heads/{TARGET}", new_tip)
        repo.upstream = pinned if tip else new_tip
        return new_tip

    def fork_head(self):
        return self.repo.remote_sha(self.repo.fork_url, BRANCH)

    def current_mr(self, iid):
        head = self.fork_head()
        if head:
            return {
                "iid": iid, "state": "opened", "source_project_id": 2, "target_project_id": 1,
                "source_branch": BRANCH, "target_branch": TARGET, "sha": head,
                "description": f"<!-- {RELEASE.marker} -->",
                "web_url": f"https://gitlab.com/{UPSTREAM}/-/merge_requests/{iid}",
            }
        return None

    def prepare(self, mode):
        iid = 11 if mode == "update" else None
        if iid and not self.fork_head():
            _, files = snapshot(self.repo, self.lab, RELEASE, "validate", None, SIGNATURES)
            head = self.repo.commit(self.repo.build_tree(files), None, RELEASE)
            self.repo.push(BRANCH, head, None, "fake")
        plan, files = snapshot(self.repo, self.lab, RELEASE, mode, iid, SIGNATURES)
        return plan, dict(mode=mode, iid=iid, signatures=SIGNATURES,
                          validated_metadata=files[METADATA], token="fake")

    def test_submit_with_unchanged_upstream(self):
        plan, args = self.prepare("submit")
        publish(self.repo, self.lab, plan, RELEASE, **args)
        self.assertEqual(self.repo.blob(self.fork_head(), METADATA), args["validated_metadata"])
        self.repo.refresh_upstream.assert_not_called()

    @patch("submit_native.sleep")
    def test_submit_timeout_recovers_when_merge_request_appears_later(self, sleep):
        plan, args = self.prepare("submit")
        real_push = self.repo.push
        observations = []

        def find_request(*_):
            mr = self.current_mr(11)
            if mr:
                observations.append(mr["sha"])
                if len(observations) == 1:
                    return None
                if len(observations) == 2:
                    raise GitLabReadError("Temporary GitLab error")
                return mr
            return None

        def push_then_timeout(*pos, **kwargs):
            real_push(*pos, **kwargs)
            raise subprocess.TimeoutExpired(["git", "push"], 300)

        self.lab.find_duplicate.side_effect = find_request
        with patch.object(self.repo, "push", side_effect=push_then_timeout) as push:
            publish(self.repo, self.lab, plan, RELEASE, **args)
            push.assert_called_once()
        self.assertEqual(observations, [self.fork_head()] * 3)
        self.assertEqual(sleep.call_count, 2)

    def test_update_transport_error_recovers_only_after_verifying_branch_and_mr(self):
        plan, args = self.prepare("update")
        previous = self.fork_head()
        self.advance({OTHER_APP: b"Unrelated edit during validation"})
        self.repo.refresh_upstream()
        real_push = self.repo.push

        def push_then_disconnect(*pos, **kwargs):
            real_push(*pos, **kwargs)
            raise subprocess.CalledProcessError(1, ["git", "push"])

        with patch.object(self.repo, "push", side_effect=push_then_disconnect) as push:
            publish(self.repo, self.lab, plan, RELEASE, **args)
            push.assert_called_once()
        head = self.fork_head()
        self.assertNotEqual(head, previous)
        self.assertEqual(self.lab.verify_mr.call_args.args[0]["sha"], head)

    @patch("submit_native.sleep")
    def test_unconfirmed_submit_does_not_retry_the_push(self, sleep):
        plan, args = self.prepare("submit")
        real_push = self.repo.push
        # A visible branch without an approved matching MR is never taken over.
        self.lab.find_duplicate.side_effect = None
        self.lab.find_duplicate.return_value = None

        def push_then_timeout(*pos, **kwargs):
            real_push(*pos, **kwargs)
            raise subprocess.TimeoutExpired(["git", "push"], 300)

        with patch.object(self.repo, "push", side_effect=push_then_timeout) as push:
            with self.assertRaisesRegex(ValueError, "did not confirm"):
                publish(self.repo, self.lab, plan, RELEASE, **args)
            push.assert_called_once()
        self.assertIsNotNone(self.fork_head())
        self.assertEqual(sleep.call_count, 6)

    @patch("submit_native.sleep")
    def test_timeout_does_not_accept_a_different_remote_commit(self, sleep):
        plan, args = self.prepare("submit")
        real_push = self.repo.push

        def push_different_commit(branch, commit, expected_head, token, *, options):
            other = self.repo.commit(self.repo.build_tree({OTHER_APP: b"Unrelated commit"}), None, RELEASE)
            self.assertNotEqual(other, commit)
            real_push(branch, other, expected_head, token, options=options)
            raise subprocess.TimeoutExpired(["git", "push"], 300)

        with patch.object(self.repo, "push", side_effect=push_different_commit) as push:
            with self.assertRaisesRegex(ValueError, "moved unexpectedly"):
                publish(self.repo, self.lab, plan, RELEASE, **args)
            push.assert_called_once()
        sleep.assert_not_called()

    def test_submit_on_newer_upstream_keeps_other_app_changes_and_unused_srclib(self):
        plan, args = self.prepare("submit")
        self.advance({OTHER_APP: b"Other app updated"})
        newer = self.advance({OTHER_SIGNATURE: b"Other signer", OTHER_SRCLIB: b"Updated iperf3 recipe"})
        self.repo.refresh_upstream()
        publish(self.repo, self.lab, plan, RELEASE, **args)
        head = self.fork_head()
        self.assertEqual(self.repo.git("rev-parse", f"{head}^").decode().strip(), newer)
        self.assertEqual(self.repo.blob(head, OTHER_APP), b"Other app updated")
        self.assertEqual(self.repo.blob(head, OTHER_SIGNATURE), b"Other signer")
        self.assertEqual(self.repo.blob(head, OTHER_SRCLIB), b"Updated iperf3 recipe")
        self.assertEqual(self.repo.blob(head, METADATA), args["validated_metadata"])
        self.assertEqual(self.repo.blob(head, PATH), SIGNATURES[PATH])

    def test_update_refreshes_once_when_upstream_moves_during_push_and_remains_idempotent(self):
        plan, args = self.prepare("update")
        initial = self.fork_head()
        tip = self.advance({OTHER_APP: b"Another edit"})
        self.repo.refresh_upstream()
        self.repo.refresh_upstream.reset_mock()
        real_push = self.repo.push
        locale = "metadata/org.example.other/en-US/summary.txt"

        def push_after_upstream_move(*pos, **kwargs):
            if self.repo.upstream == tip:
                self.advance({OTHER_SIGNATURE: b"New foreign signature", OTHER_SRCLIB: b"Updated iperf3 recipe"})
                self.advance({locale: b"New summary"})
            real_push(*pos, **kwargs)

        with patch.object(self.repo, "push", side_effect=push_after_upstream_move) as push:
            publish(self.repo, self.lab, plan, RELEASE, **args)
            self.assertEqual(push.call_count, 2)
        self.repo.refresh_upstream.assert_called_once()
        head = self.fork_head()
        self.assertEqual(self.repo.git("rev-parse", f"{head}^1", f"{head}^2").decode().splitlines(),
                         [initial, self.repo.upstream])
        self.assertEqual(self.repo.blob(head, OTHER_APP), b"Another edit")
        self.assertEqual(self.repo.blob(head, OTHER_SIGNATURE), b"New foreign signature")
        self.assertEqual(self.repo.blob(head, OTHER_SRCLIB), b"Updated iperf3 recipe")
        self.assertEqual(self.repo.blob(head, locale), b"New summary")
        self.assertEqual(self.repo.blob(head, HISTORIC_SIGNATURE), b"historical")
        new_plan, new_args = self.prepare("update")
        with patch.object(self.repo, "push") as push:
            publish(self.repo, self.lab, new_plan, RELEASE, **new_args)
            push.assert_not_called()
        self.assertEqual(self.fork_head(), head)

    def test_relevant_upstream_changes_block_submit_and_update(self):
        for mode, changes in (
            ("submit", {METADATA: METADATA_SOURCE.encode() + b"# New official comment\n"}),
            ("submit", {OTHER_APP: b"Unrelated edit", PATH: b"Upstream already has this signature"}),
            ("update", {OTHER_APP: b"Unrelated edit", HISTORIC_SIGNATURE: b"Changed history"}),
            ("submit", {OTHER_SRCLIB: b"Unrelated edit", USED_SRCLIB: b"Changed alignment recipe"}),
            ("update", {USED_SRCLIB: b"Changed alignment recipe"}),
            ("update", {"srclibs/REPRODUCIBLE-APK-TOOLS.yml": b"Ambiguous case"}),
            ("submit", {"srclibs/nested/iperf3.yml": b"Unknown nested file"}),
            ("submit", {"srclibs/iperf3.yaml": b"Unknown extension"}),
            ("update", {"config.yml": b"Changed policy"}),
            ("update", {"tools/unknown": b"Unknown global file"}),
        ):
            with self.subTest(mode=mode, paths=changes):
                plan, args = self.prepare(mode)
                base, head = self.repo.upstream, self.fork_head()
                self.advance(changes)
                self.repo.refresh_upstream()
                with patch.object(self.repo, "push") as push:
                    with self.assertRaisesRegex(ValueError, "Relevant or unclassified"):
                        publish(self.repo, self.lab, plan, RELEASE, **args)
                    push.assert_not_called()
                self.assertEqual(self.fork_head(), head)
                self.repo.git("update-ref", f"refs/heads/{TARGET}", base)
                self.repo.upstream = base

    def test_unused_srclib_with_nonregular_mode_blocks_publish(self):
        repo = DataRepo.__new__(DataRepo)
        repo.upstream = HEAD
        repo.require_upstream_ancestor = Mock()
        repo.git = Mock(return_value=f":100644 120000 {SHA} {BASE} T\0{OTHER_SRCLIB}\0".encode())
        with self.assertRaisesRegex(ValueError, "Relevant or unclassified"):
            repo.verify_upstream_changes(BASE, {b"reproducible-apk-tools"})

    def test_source_library_names_include_numbered_and_nested_specs(self):
        self.assertEqual(source_library_names({}), set())
        self.assertEqual(
            source_library_names({"srclibs": ["reproducible-apk-tools@v1", "2:More-Tools/path/to@refs/tags/v2"]}),
            {b"reproducible-apk-tools", b"more-tools"},
        )
        for specs in (
            None, "tool@v1", [False], ["tool"], ["tool@"], ["tool/../other@v1"], ["tool//other@v1"],
        ):
            with self.subTest(specs=specs), self.assertRaisesRegex(ValueError, "Cannot identify source libraries"):
                source_library_names({"srclibs": specs})

    def test_fork_head_or_assignment_changes_block_update(self):
        plan, args = self.prepare("update")
        with patch.object(self.lab, "get_mr", return_value=self.current_mr(11) | {"target_project_id": 3}):
            with self.assertRaisesRegex(ValueError, "expected fork"):
                publish(self.repo, self.lab, plan, RELEASE, **args)
        head = self.fork_head()
        tree = self.repo.build_tree({METADATA: args["validated_metadata"], **SIGNATURES})
        moved = self.repo.commit(tree, head, RELEASE)
        self.repo.push(BRANCH, moved, head, "fake")
        with patch.object(self.repo, "push") as push:
            with self.assertRaisesRegex(ValueError, "changed since validation"):
                publish(self.repo, self.lab, plan, RELEASE, **args)
            push.assert_not_called()

    def test_changed_release_or_validated_file_digests_block_submit(self):
        plan, args = self.prepare("submit")
        with patch.object(self.repo, "push") as push:
            with self.assertRaisesRegex(ValueError, "changed since validation"):
                publish(self.repo, self.lab, plan, replace(RELEASE, apk_sha256="b" * 64), **args)
            for edits in (
                {"validated_metadata": args["validated_metadata"] + b"\n"},
                {"signatures": {PATH: b"Different signature"}},
            ):
                with self.assertRaisesRegex(ValueError, "validated file digests"):
                    publish(self.repo, self.lab, plan, RELEASE, **(args | edits))
            push.assert_not_called()

    def test_continuously_advancing_upstream_is_bounded(self):
        plan, args = self.prepare("submit")
        repo = self.repo
        real_push = repo.push
        self.advance({OTHER_APP: b"First edit before the remote check"})

        def advance_during_push(*pos, **kwargs):
            self.advance({OTHER_APP: b"Second edit during the handshake"})
            real_push(*pos, **kwargs)

        with patch.object(repo, "push", side_effect=advance_during_push):
            with self.assertRaisesRegex(ValueError, "advanced again"):
                publish(repo, self.lab, plan, RELEASE, **args)
        repo.refresh_upstream.assert_called_once()
        self.assertIsNone(self.fork_head())


if __name__ == "__main__":
    unittest.main()
