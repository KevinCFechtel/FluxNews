#!/usr/bin/env python3
"""Prepare and submit a native FluxNews update to official fdroiddata."""

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import sleep
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile

from prepare_native_recipe import SHA_PATTERN, parse_versions
from submission_metadata import NATIVE_SUBDIRS, Metadata, approved_recipe, build_identity, extend_metadata
from submission_release import (
    APP, REPOSITORY, Candidate, Release, command, extract_release, inputs, require, resolve_release,
    signature_dir, signature_files, verify_reproducibility, verify_signed_candidate,
)

UPSTREAM = "fdroid/fdroiddata"
TARGET = "master"
GITLAB = "https://gitlab.com"
UPSTREAM_URL = f"{GITLAB}/{UPSTREAM}.git"
METADATA = f"metadata/{APP}.yml"
ZERO_SHA = "0" * 40
TEMPLATE = Path(__file__).with_name("metadata") / f"{APP}.yml"
APP_ID = rb"(?:[A-Za-z_][A-Za-z0-9_]*\.)+[A-Za-z_][A-Za-z0-9_]*"
FOREIGN_METADATA = re.compile(
    rb"metadata/(" + APP_ID + rb""")(?:
        \.yml
        | /signatures/[1-9][0-9]*/(?:APKSigningBlock(?:Offset)?|signer-certificate\.der|
                                   differences\.json|MANIFEST\.MF|[A-Za-z0-9_-]+\.(?:RSA|EC|DSA|SF))
        | /[a-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*/(?:
            (?:full_description|short_description|description|summary|name|title|video)\.txt
            | changelogs/(?:default|[1-9][0-9]*)\.txt
            | (?:images/)?(?: (?:featureGraphic|icon|promoGraphic|tvBanner)
                | (?:phone|sevenInch|tenInch|tv|wear)Screenshots/[A-Za-z0-9_.-]+
              )\.(?:png|jpg|jpeg)
        )
    )""",
    re.VERBOSE,
)
SRCLIB_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
SRCLIB_METADATA = re.compile(rb"srclibs/(" + SRCLIB_NAME.encode() + rb")\.yml")
SRCLIB_SPEC = re.compile(rf"(?:[0-9]+:)?({SRCLIB_NAME})(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*@[^\s@]+")


class UpstreamAdvanced(ValueError):
    """The upstream ref moved before any fork update could take place."""


class GitLabReadError(ValueError):
    """GitLab did not return a readable API response."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def gitlab(path, *, query=None):
    url = f"{GITLAB}/api/v4/{path}"
    if query:
        url += "?" + urlencode(query)
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        raise GitLabReadError(f"GitLab API GET failed (HTTP {error.code})") from None


class GitLab:
    def __init__(self, path):
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/fdroiddata", path) and path != UPSTREAM,
                "FDROID_GITLAB_FORK must name the configured developer fork")
        upstream = gitlab(f"projects/{quote(UPSTREAM, safe='')}")
        fork = gitlab(f"projects/{quote(path, safe='')}")
        self.upstream = upstream["id"]
        self.fork = fork["id"]
        self.fork_url = f"{GITLAB}/{path}.git"
        require(
            upstream["path_with_namespace"] == UPSTREAM and upstream["default_branch"] == TARGET
            and fork["path_with_namespace"] == path and fork["visibility"] == "public"
            and fork["forked_from_project"]["id"] == self.upstream and self.fork != self.upstream,
            "GitLab projects do not match the official repository and expected public fork",
        )

    def get_mr(self, iid):
        return gitlab(f"projects/{self.upstream}/merge_requests/{iid}")

    def merge_requests(self, project=None, **filters):
        page = 1
        while True:
            rows = gitlab(f"projects/{project or self.upstream}/merge_requests", query={
                "state": "opened", "scope": "all", "per_page": 100, "page": page, **filters,
            })
            require(isinstance(rows, list), "Invalid GitLab merge request list")
            yield from rows
            if len(rows) < 100:
                return
            page += 1

    def find_duplicate(self, branch, release):
        exact = list(self.merge_requests(source_branch=branch))
        require(len(exact) <= 1, "Multiple open merge requests use the release branch name")
        for mr in self.merge_requests(search="Flux", **{"in": "title,description"}):
            text = f'{mr.get("title") or ""}\n{mr.get("description") or ""}'
            if (mr["source_branch"] != branch
                    and re.search(r"flux\s*news|de\.circle_dev\.flux_news", text, re.I)
                    and re.search(rf"(?<![\d.])(?:{re.escape(release.version)}|{release.code})(?![\d.])", text)):
                raise ValueError(f"Possible duplicate FluxNews merge request !{int(mr['iid'])}; review manually")
        return self.get_mr(exact[0]["iid"]) if exact else None

    def verify_unused_branch(self, branch):
        require(
            not any(self.merge_requests(source_branch=branch, state="all"))
            and not any(self.merge_requests(self.fork, source_branch=branch, state="all")),
            "A past or other merge request already uses this branch; inspect it on GitLab",
        )

    def creation_options(self, release, first_native):
        checks = (
            f"GitHub Actions [validation run](https://github.com/{REPOSITORY}/actions/runs/"
            f"{int(os.environ['GITHUB_RUN_ID'])}) passed F-Droid lint, the blocking source scan, "
            "and the source build. Applying the submitted public signatures to that build "
            "reproduced the exact published developer-signed APK."
        )
        description = (
            f"Updates FluxNews to [{release.version}]({release.url}) "
            f"(versionCode `{release.code}`, source `{release.sha}`).\n\n"
        )
        if first_native:
            description += (
                "This is the first native Android update. Kotlin and Jetpack Compose replace "
                "Flutter, with the shared Rust core exposed to Android via UniFFI. Gradle drives "
                "the Android release build, Cargo cross-compilation and UniFFI generation. "
                "The native Rust libraries and the Android rustls-platform-verifier component "
                "are built from source; the latter comes from the pinned Git submodule.\n\n"
                f"The application ID remains `{APP}`. One APK now contains `arm64-v8a`, "
                "`x86_64` and `armeabi-v7a` in place of separate Flutter APKs. The recipe "
                "preserves F-Droid signing and supplies the public developer signatures for "
                "dual publication. Historical recipes and signatures are retained.\n\n"
                "The native app implements [copy/import-only migration of supported Flutter data]"
                f"(https://github.com/{REPOSITORY}/blob/{release.sha}/docs/platforms/android/ANDROID.md"
                "#29-retained-e9-production-migration-invariants-completed) "
                "and leaves the original data intact. Device acceptance for updates from both "
                "historical F-Droid signing variants is tracked separately (FD-04); this CI run "
                "does not establish that device acceptance or official F-Droid build acceptance.\n\n"
            )
        description += f"{checks}\n\n<!-- {release.marker} -->"
        return (
            "merge_request.create", f"merge_request.target={TARGET}", f"merge_request.target_project={UPSTREAM}",
            "merge_request.remove_source_branch",
            f"merge_request.title=FluxNews {release.version} ({release.code}): native update and developer signatures",
            "merge_request.description=" + description.replace("\n", r"\n"),
        )

    def verify_mr(self, mr, iid, branch, release):
        require(
            mr["iid"] == iid and type(iid) is int and iid > 0 and mr["state"] == "opened"
            and mr["target_project_id"] == self.upstream and mr["source_project_id"] == self.fork
            and mr["target_branch"] == TARGET and mr["source_branch"] == branch
            and f"<!-- {release.marker} -->" in (mr["description"] or "")
            and mr["web_url"] == f"{GITLAB}/{UPSTREAM}/-/merge_requests/{iid}"
            and re.fullmatch(SHA_PATTERN, mr["sha"]),
            "Merge request is not an open submission from the expected fork for this exact release",
        )
        return mr["sha"]


class DataRepo:
    """Operate on Git objects only. Never check out a GitLab branch."""

    upstream_url = UPSTREAM_URL

    def __init__(self, root, fork_url):
        self.root = root
        self.fork_url = fork_url
        self.git("clone", "--bare", "--filter=blob:none", "--single-branch", "--branch", TARGET,
                 self.upstream_url, ".")
        self.upstream = self.git("rev-parse", f"refs/heads/{TARGET}").decode().strip()

    def git(self, *args, **kwargs):
        return command("git", "-c", "core.hooksPath=/dev/null", "-c", "http.followRedirects=false",
                       *args, cwd=self.root, **kwargs)

    def remote_sha(self, url, branch):
        ref = f"refs/heads/{branch}"
        result = self.git("ls-remote", "--refs", url, ref).decode().splitlines()
        if not result:
            return None
        match = re.fullmatch(rf"({SHA_PATTERN})\t{re.escape(ref)}", "\n".join(result))
        require(match, "Ambiguous remote branch")
        return match[1]

    def fetch_branch(self, branch, head):
        self.git("fetch", "--no-tags", "--filter=blob:none", self.fork_url, f"refs/heads/{branch}")
        require(self.git("rev-parse", "FETCH_HEAD").decode().strip() == head,
                 "Fork branch changed while it was fetched")

    def refresh_upstream(self):
        self.git("fetch", "--no-tags", "--filter=blob:none", self.upstream_url, f"refs/heads/{TARGET}")
        observed = self.git("rev-parse", "FETCH_HEAD").decode().strip()
        self.require_upstream_ancestor(self.upstream, observed)
        self.upstream = observed

    def check_upstream(self):
        observed = self.remote_sha(self.upstream_url, TARGET)
        require(observed, "Official upstream branch is missing")
        if observed != self.upstream:
            raise UpstreamAdvanced("Official upstream advanced before the push")

    def require_upstream_ancestor(self, base, tip):
        require(re.fullmatch(SHA_PATTERN, base) and re.fullmatch(SHA_PATTERN, tip),
                "Invalid upstream commit")
        # A rewrite (or an unreachable original snapshot) is never safe to reuse.
        require(base == tip or self.git("merge-base", base, tip).decode().strip() == base,
                "Official upstream is no longer a descendant of the validated commit")

    def verify_upstream_changes(self, validated, used_srclibs):
        self.require_upstream_ancestor(validated, self.upstream)
        if validated == self.upstream:
            return
        # Compare modes and object identities, not just file contents or names.
        # Keep deletions/additions separate so a rename out of FluxNews cannot pass.
        fields = self.git("diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff",
                          "--ignore-submodules=none", "-z", validated, self.upstream, "--").split(b"\0")
        require(fields[-1] == b"" and len(fields) % 2 == 1, "Invalid upstream Git diff")
        for header, path in zip(fields[0:-1:2], fields[1:-1:2]):
            entry = re.fullmatch(rb":(000000|100644) (000000|100644) [0-9a-f]{40} [0-9a-f]{40} [ADM]", header)
            foreign = FOREIGN_METADATA.fullmatch(path)
            srclib = SRCLIB_METADATA.fullmatch(path)
            other_app = foreign and foreign[1].lower() != APP.encode().lower()
            unused_srclib = srclib and srclib[1].lower() not in used_srclibs
            require(
                entry and (other_app or unused_srclib),
                f"Relevant or unclassified upstream change: {os.fsdecode(path)!r}; run validation again",
            )

    def blob(self, ref, path):
        entry = self.git("ls-tree", "-z", ref, "--", path)
        require(entry.startswith(b"100644 blob "), f"Expected a regular Git file: {path}")
        return self.git("show", f"{ref}:{path}")

    def changes(self, base, head):
        paths = self.git("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, head)
        return set(paths.decode().split("\0")) - {""}

    def review(self, head, release, files):
        base = self.git("merge-base", "--all", self.upstream, head).decode().splitlines()
        require(len(base) == 1, "Merge request has no unique upstream base")
        base = base[0]
        changed = self.changes(base, head)
        require(changed == set(files) | {METADATA}, "Merge request touches unexpected files or is incomplete")
        require(all(self.blob(head, path) == content for path, content in files.items()),
                "Merge request signature files differ from the published APK")
        history = self.git("log", "--first-parent", "-1", "--format=%H", "--fixed-strings",
                           f"--grep={release.marker}", f"{base}..{head}").decode().strip()
        require(re.fullmatch(SHA_PATTERN, history), "Merge request has no prior verified submission commit")
        return (
            Metadata(self.blob(base, METADATA).decode()),
            Metadata(self.blob(head, METADATA).decode()),
            Metadata(self.blob(history, METADATA).decode()),
        )

    def build_tree(self, files):
        self.git("read-tree", self.upstream)
        for path, contents in sorted(files.items()):
            sha = self.git("hash-object", "-w", "--stdin", input=contents).decode().strip()
            self.git("update-index", "--add", "--cacheinfo", f"100644,{sha},{path}")
        return self.git("write-tree").decode().strip()

    def commit(self, tree, head, release):
        parents = ["-p", head or self.upstream]
        if head and self.git("merge-base", head, self.upstream).decode().strip() != self.upstream:
            parents += ["-p", self.upstream]
        return self.git(
            "-c", "user.name=FluxNews release automation",
            "-c", "user.email=actions@users.noreply.github.com",
            "commit-tree", tree, *parents, "-m", f"FluxNews {release.version} ({release.code})",
            "-m", release.marker,
        ).decode().strip()

    def push(self, branch, commit, expected_head, token, *, options=()):
        # A normal push also requires the exact remote SHA approved in this run.
        # pre-push checks the ref advertised during the push handshake itself.
        with TemporaryDirectory() as directory:
            hooks = Path(directory)
            upstream_moved = hooks / "upstream-moved"
            hook = hooks / "pre-push"
            hook.write_text(
                '#!/bin/sh\nset -eu\n'
                'read -r local_ref local_sha remote_ref remote_sha\n'
                '[ "$remote_ref" = "$EXPECTED_REF" ]\n'
                '[ "$remote_sha" = "$EXPECTED_HEAD" ]\n'
                'if read -r extra; then exit 1; fi\n'
                'upstream="$(unset PUSH_TOKEN GIT_ASKPASS; '
                '  git -c http.followRedirects=false ls-remote --refs "$UPSTREAM_URL" "$UPSTREAM_REF")"\n'
                '[ -n "$upstream" ]\n'
                'if [ "$upstream" != "$(printf \'%s\\t%s\' "$EXPECTED_UPSTREAM" "$UPSTREAM_REF")" ]; then\n'
                '  : > "$UPSTREAM_MOVED"\n'
                '  exit 1\n'
                'fi\n'
            )
            askpass = hooks / "askpass"
            askpass.write_text('#!/bin/sh\nprintf "%s\\n" "$PUSH_TOKEN"\n')
            for script in (hook, askpass):
                script.chmod(0o700)
            ref = f"refs/heads/{branch}"
            push_options = [f"--push-option={option}" for option in options]
            try:
                self.git("-c", f"core.hooksPath={hooks}", "-c", "credential.helper=",
                         "push", "--porcelain", *push_options, self.fork_url.replace("https://", "https://oauth2@", 1),
                         f"{commit}:{ref}", env={
                             **os.environ, "GIT_ASKPASS": str(askpass), "GIT_TERMINAL_PROMPT": "0",
                             "PUSH_TOKEN": token, "EXPECTED_REF": ref, "EXPECTED_HEAD": expected_head or ZERO_SHA,
                             "UPSTREAM_URL": self.upstream_url, "UPSTREAM_REF": f"refs/heads/{TARGET}",
                             "EXPECTED_UPSTREAM": self.upstream, "UPSTREAM_MOVED": str(upstream_moved),
                         })
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                if upstream_moved.is_file():
                    raise UpstreamAdvanced("Official upstream advanced during the push handshake") from None
                raise


def file_digests(files):
    return {path: hashlib.sha256(content).hexdigest() for path, content in files.items()}


def proposal_metadata(upstream, release, *, review=None):
    recipe, desired = approved_recipe(TEMPLATE.read_text(), release)
    return extend_metadata(upstream, recipe, desired, release, review=review).encode()


def snapshot(repo, lab, release, mode, iid, signatures):
    branch = f"fluxnews-native-v{release.version}-{release.code}"
    head = repo.remote_sha(repo.fork_url, branch) if mode != "validate" else None
    mr = lab.get_mr(iid) if mode == "update" else None
    require(mode != "update" or isinstance(mr, dict) and mr, "Missing GitLab merge request")
    if mode == "submit":
        mr = lab.find_duplicate(branch, release)
        if not mr:
            require(not head, "Fork branch already exists without the matching open request; inspect it on GitLab")
            lab.verify_unused_branch(branch)
    if mr:
        require(lab.verify_mr(mr, iid or mr["iid"], branch, release) == head,
                "Merge request head is stale or no longer matches the fork branch")
    if head:
        repo.fetch_branch(branch, head)
    require(not repo.git("ls-tree", repo.upstream, "--", str(signature_dir(release))),
            "Upstream already contains this version's signature directory")
    upstream = Metadata(repo.blob(repo.upstream, METADATA).decode())
    review = repo.review(head, release, signatures) if mr else None
    metadata = proposal_metadata(upstream, release, review=review)
    files = {METADATA: metadata, **signatures}
    plan = {
        "release": asdict(release), "mode": mode, "iid": iid,
        "upstream": repo.upstream, "head": head,
        "branch": branch, "mr": mr["iid"] if mr else None,
        "fork_project": lab.fork if lab else None, "target_project": lab.upstream if lab else None,
        "first_native": not any(build.get("subdir") in NATIVE_SUBDIRS for build in upstream.data["Builds"]),
        "files": file_digests(files),
    }
    return plan, files


def summary(text):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
        stream.write(text + "\n")


def source_library_names(build):
    specs = build.get("srclibs", [])
    require(isinstance(specs, list), "Cannot identify source libraries in the validated build")
    names = set()
    for spec in specs:
        match = SRCLIB_SPEC.fullmatch(spec) if isinstance(spec, str) else None
        require(match, "Cannot identify source libraries in the validated build")
        # fdroidserver resolves [number:]name[/subdir]@ref to srclibs/name.yml.
        names.add(match[1].lower().encode("ascii"))
    return names


def publish(repo, lab, prepared, release, *, mode, iid, signatures, validated_metadata, token):
    require(prepared["files"] == file_digests({METADATA: validated_metadata, **signatures}),
            "Submission artifact does not match the validated file digests")
    build = Metadata(validated_metadata.decode()).build(release.code)
    build_identity(build, release)
    used_srclibs = source_library_names(build)
    for attempt in range(2):
        repo.verify_upstream_changes(prepared["upstream"], used_srclibs)
        current, files = snapshot(repo, lab, release, mode, iid, signatures)
        require(current == (prepared | {"upstream": repo.upstream}) and files[METADATA] == validated_metadata,
                "Release, merge request or submission files changed since validation; run again")
        try:
            publish_snapshot(repo, lab, current, files, release, token)
            return
        except UpstreamAdvanced:
            if attempt:
                raise ValueError("Official upstream advanced again before the push; run again") from None
            repo.refresh_upstream()


def push_and_confirm(repo, lab, branch, commit, expected_head, release, token, *, iid, options=()):
    try:
        repo.push(branch, commit, expected_head, token, options=options)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        # GitLab may already have the commit, even if the client lost the response.
        print("GitLab push returned an uncertain result; checking the branch and merge request.", flush=True)

    # GitLab can publish the merge request after the ref has already moved.
    # Only read during this window, and accept exactly the commit we validated.
    read_error = None
    for attempt in range(7):
        try:
            head = repo.remote_sha(repo.fork_url, branch)
            mr = lab.get_mr(iid) if iid else lab.find_duplicate(branch, release)
        except (GitLabReadError, OSError, subprocess.SubprocessError) as error:
            read_error = error
        else:
            read_error = None
            mr_head = lab.verify_mr(mr, iid or mr["iid"], branch, release) if mr else None
            if head == commit and mr_head == commit:
                return mr["iid"]
            require(
                head in (expected_head, commit) and mr_head in (None, expected_head, commit),
                "GitLab branch or merge request moved unexpectedly after the push; inspect GitLab before retrying",
            )
        if attempt < 6:
            sleep(15)
    raise ValueError("GitLab did not confirm the pushed commit on both the branch and merge request; "
                     "inspect GitLab before retrying") from read_error


def publish_snapshot(repo, lab, plan, files, release, token):
    mode, branch, head, iid = (plan[key] for key in ("mode", "branch", "head", "mr"))
    require(mode in {"submit", "update"} and (mode != "update" or (iid and head)),
            "Update requires an existing open merge request and branch")
    changed = set()
    if iid:
        mr = lab.get_mr(iid)
        require(lab.verify_mr(mr, iid, branch, release) == head, "Merge request changed before submission")
    else:
        require(lab.find_duplicate(branch, release) is None, "A merge request was opened during validation")
    if not iid:
        require(not head, "Creating a merge request requires a new fork branch")
        lab.verify_unused_branch(branch)
        commit = repo.commit(repo.build_tree(files), None, release)
        repo.check_upstream()
        iid = push_and_confirm(repo, lab, branch, commit, None, release, token, iid=None,
                               options=lab.creation_options(release, plan["first_native"]))
        changed = set(plan["files"])
        message = "Created merge request"
    else:
        message = "Merge request unchanged"
        if mode == "update":
            commit = repo.commit(repo.build_tree(files), head, release)
            all_changes = repo.changes(head, commit)
            repo.check_upstream()
            if all_changes or repo.git("merge-base", head, plan["upstream"]).decode().strip() != plan["upstream"]:
                push_and_confirm(repo, lab, branch, commit, head, release, token, iid=iid)
                changed = all_changes & plan["files"].keys()
                message = "Updated merge request"
    summary(f"{message}: [!{iid}]({GITLAB}/{UPSTREAM}/-/merge_requests/{iid})\n\n"
             + ("\n".join(f"- `{path}`" for path in sorted(changed)) or "No FluxNews files changed by this run."))


def check_candidate(args):
    version, code = parse_versions(f"VERSION_NAME={args.version}\nBUILD_NUMBER={args.version_code}\n")
    require(args.source_sha and re.fullmatch(SHA_PATTERN, args.source_sha), "Expected a full candidate source SHA")
    candidate = Candidate(version, code, args.source_sha, android_revision=args.android_revision)
    if args.step == "prepare-candidate":
        with TemporaryDirectory() as directory:
            repo = DataRepo(Path(directory), None)
            require(not repo.git("ls-tree", repo.upstream, "--", str(signature_dir(candidate))),
                    "Upstream already contains this version's signature directory")
            upstream = Metadata(repo.blob(repo.upstream, METADATA).decode())
            metadata = proposal_metadata(upstream, candidate)
            path = args.directory / METADATA
            path.parent.mkdir(parents=True)
            path.write_bytes(metadata)
            summary(f"Prepared candidate `{candidate.version}` / `{candidate.sha}` at fdroiddata `{repo.upstream}`.")
    else:
        require(args.unsigned, "An independent F-Droid build APK is required")
        with TemporaryDirectory() as directory:
            digest = verify_signed_candidate(candidate, args.directory, args.unsigned, Path(directory))
        with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
            stream.write(f"apk_sha256={digest}\n")
        summary(f"F-Droid signature replay matched the signed release candidate: `{digest}`.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("prepare", "compare", "publish", "prepare-candidate", "compare-candidate"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--unsigned", type=Path)
    parser.add_argument("--version")
    parser.add_argument("--version-code")
    parser.add_argument("--source-sha")
    parser.add_argument("--android-revision", action="store_true")
    args = parser.parse_args()
    if args.step in ("prepare-candidate", "compare-candidate"):
        check_candidate(args)
        return
    plan_path = args.directory / "plan.json"
    if args.step == "compare":
        plan = json.loads(plan_path.read_text())
        release = Release(**plan["release"])
        with TemporaryDirectory() as directory:
            verify_reproducibility(release, args.directory, args.unsigned, Path(directory) / "replayed.apk")
        summary(f"Verified F-Droid signature replay against `{release.tag}` / `{release.sha}`.")
        return

    tag, mode, iid = (os.environ[key] for key in ("RELEASE_TAG", "SUBMISSION_MODE", "MR_IID"))
    inputs(tag, mode, iid)
    require(os.environ["GITHUB_REPOSITORY"] == REPOSITORY and os.environ["GITHUB_REF"] == "refs/heads/main",
            "Submission must run on main in KevinCFechtel/FluxNews")
    token = os.environ.pop("FDROID_GITLAB_TOKEN", "")
    require(args.step != "publish" or (mode in {"submit", "update"} and token),
            "GitLab writes require the protected environment and submit or update mode")
    release = resolve_release(tag)
    if args.step == "prepare":
        command("git", "merge-base", "--is-ancestor", release.sha, "HEAD")
        signatures = extract_release(release, args.directory)
    else:
        signatures = signature_files(release, args.directory)
    with TemporaryDirectory() as directory:
        lab = GitLab(os.environ["FDROID_GITLAB_FORK"]) if mode != "validate" else None
        repo = DataRepo(Path(directory), lab.fork_url if lab else None)
        iid = int(iid) if iid else None
        if args.step == "publish":
            publish(repo, lab, json.loads(plan_path.read_text()), release, mode=mode, iid=iid,
                    signatures=signatures, validated_metadata=(args.directory / METADATA).read_bytes(), token=token)
        else:
            plan, files = snapshot(repo, lab, release, mode, iid, signatures)
            # Validate that the exact file set can be added to the upstream tree
            # before building; publication makes its own tree on the latest base.
            repo.build_tree(files)
            (args.directory / METADATA).write_bytes(files[METADATA])
            plan_path.write_text(json.dumps(plan, indent=2) + "\n")
            with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
                stream.write(f"sha={release.sha}\ncode={release.code}\n")
            summary(f"Prepared `{release.tag}` / `{release.sha}` at fdroiddata `{repo.upstream}`.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, BadZipFile) as error:
        sys.exit(f"F-Droid submission blocked: {error}")
