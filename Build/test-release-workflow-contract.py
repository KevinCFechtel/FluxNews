#!/usr/bin/env python3
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
RELEASE = (ROOT / ".github/workflows/release.yml").read_text()
FDROID = (ROOT / ".github/workflows/fdroid-native.yml").read_text()
SUBMIT = (ROOT / ".github/workflows/fdroid-submit.yml").read_text()
CANDIDATE = (ROOT / "Build/check-release-candidate.sh").read_text()
SIGN = (ROOT / "Build/sign-release-apk.sh").read_text()
CONTRACT_CI = (ROOT / ".github/workflows/release-scripts.yml").read_text()
GRADLE_WRAPPER = (ROOT / "android/gradle/wrapper/gradle-wrapper.properties").read_text()
SECURITY = (ROOT / ".github/workflows/dependency-security.yml").read_text()
CI = (ROOT / ".github/workflows/ci.yml").read_text()
DEPENDABOT = (ROOT / ".github/dependabot.yml").read_text()
DIAGNOSTIC = (ROOT / ".github/workflows/android-signing-diagnostic.yml").read_text()

def fail(message: str) -> None:
    print(f"release workflow contract: FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)

def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)

# Dependabot's breaking 0.x updates must use the same compatibility group as
# routine SVG updates; the catch-all routine group must never claim either crate.
cargo_updates = DEPENDABOT.split('package-ecosystem: "cargo"', 1)[-1].split(
    '  - package-ecosystem:', 1
)[0]
svg_group = re.search(r"^      svg-rendering:\n((?:        .*\n)+)", cargo_updates, re.MULTILINE)
routine_group = re.search(r"^      cargo-routine:\n((?:        .*\n)+)", cargo_updates, re.MULTILINE)
require(svg_group is not None and routine_group is not None, "Cargo SVG/routine update groups are required")
require("patterns:" in svg_group.group(1) and "update-types:" not in svg_group.group(1),
        "SVG compatibility group must include every update type, including breaking 0.x changes")
exclusions = re.search(
    r"^        exclude-patterns:\n((?:          .*\n)+)", routine_group.group(1), re.MULTILINE
)
require(exclusions is not None, "Routine Cargo updates must exclude the coupled SVG crates")
for package in ("resvg", "usvg"):
    require(f'- "{package}"' in svg_group.group(1),
            f"{package} must belong to the SVG compatibility group")
    require(f'- "{package}"' in exclusions.group(1),
            f"{package} must not be claimed by the routine group")

def job_blocks(source: str) -> dict[str, str]:
    marker = "\njobs:\n"
    require(marker in source, "workflow has no jobs section")
    body = source.split(marker, 1)[1]
    matches = list(re.finditer(r"^  ([A-Za-z0-9_-]+):\n", body, re.MULTILINE))
    blocks: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        blocks[match.group(1)] = body[match.start():end]
    return blocks

def step_blocks(job: str) -> list[str]:
    require("    steps:\n" in job, "job must have explicit steps")
    return [
        block for block in re.split(r"(?m)(?=^      - )", job.split("    steps:\n", 1)[1])
        if block.strip()
    ]

def require_isolated_signer(job: str, label: str, expected_ref: str) -> None:
    require("environment: release-testing" in job, f"{label} must use the protected environment")
    require("    env:\n" not in job.split("    steps:\n", 1)[0],
            f"{label} must not expose secrets at job scope")
    steps = step_blocks(job)
    signing_steps = [step for step in steps if "bash Build/sign-release-apk.sh" in step]
    require(len(signing_steps) == 1, f"{label} must call the canonical signer exactly once")
    signing = signing_steps[0]
    require("        env:\n" in signing, f"{label} secrets must be scoped to the signing step")
    for secret in ("KEYSTORE_BASE64", "KEYSTORE_PASSWORD", "KEY_PASSWORD", "KEY_ALIAS"):
        require(signing.count(f"secrets.{secret}") == 1, f"{label} is missing step secret {secret}")
    require(job.count("secrets.") == signing.count("secrets."),
            f"{label} must not expose secrets to any other step")
    require('"$VERSION_NAME" "$VERSION_CODE"' in signing,
            f"{label} must pass metadata as quoted environment variables")
    require("${{" not in signing.split("        run:", 1)[1],
            f"{label} must not interpolate metadata into shell source")
    require("sparse-checkout: Build/sign-release-apk.sh" in job and
            "sparse-checkout-cone-mode: false" in job,
            f"{label} must check out only the canonical signer")
    require(f"ref: {expected_ref}" in job, f"{label} must use the exact checked source SHA")
    for forbidden in ("cache:", "gradle", "rust-toolchain", "submodules:", "build-app.sh",
                      "run-id:", "github-token:", "secrets: inherit"):
        require(forbidden not in job, f"{label} must not use {forbidden}")

# Cover every active workflow, including the reusable jobs invoked by releases.
# Same-repository reusable workflows intentionally stay relative to the caller's
# commit; only external Actions/workflows require a full upstream commit SHA.
allowed_third_party_actions = {
    "android-actions/setup-android",
    "dtolnay/rust-toolchain",
    "gradle/actions/setup-gradle",
    "Swatinem/rust-cache",
}
for workflow in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
    label, source = workflow.name, workflow.read_text()
    for action in re.findall(r"(?m)^ +(?:- )?uses:\s+([^\s#]+)", source):
        if not action.startswith("./"):
            require(re.fullmatch(r"[^@]+@[0-9a-f]{40}", action) is not None,
                    f"{label} action must use a full SHA: {action}")
            action_name = action.split("@", 1)[0]
            owner = action_name.split("/", 1)[0]
            require(owner in {"actions", "github"} or action_name in allowed_third_party_actions,
                    f"{label} action requires an explicit repository allowlist update: {action_name}")
    require("secrets: inherit" not in source, f"{label} must not inherit secrets")
    for block in job_blocks(source).values():
        if "    steps:\n" not in block:
            continue
        for step in step_blocks(block):
            if "uses: actions/checkout@" in step:
                require("persist-credentials: false" in step,
                        f"{label} checkout must not persist credentials")

jobs = job_blocks(RELEASE)
required_jobs = {
    "preflight", "rust", "ios", "macos", "android-tests", "prepare-fdroid", "fdroid",
    "fdroid-repeat", "compare", "sign-android", "replay-android", "publish", "security",
}
require(required_jobs <= jobs.keys(), f"missing jobs: {sorted(required_jobs - jobs.keys())}")

require(re.search(r"options:\s*\[android,\s*ios,\s*macos,\s*all\]", RELEASE) is not None,
        "scope choices must be android/ios/macos/all")
require(re.search(r"options:\s*\[validate,\s*release\]", RELEASE) is not None,
        "mode choices must be validate/release")
require("bash Build/check-release-candidate.sh" in jobs["preflight"],
         "preflight must call the candidate checker")
require("ANDROID_REVISION: ${{ inputs.android_revision }}" in jobs["preflight"]
        and '"$MODE" "$ANDROID_REVISION"' in jobs["preflight"]
        and "tag: ${{ steps.check.outputs.tag }}" in jobs["preflight"]
        and "group: flux-release-${{ inputs.version_name }}" in RELEASE,
        "revision preflight must choose the tag, with releases of the same version serialized")
require("refs/heads/main" in jobs["preflight"],
        "release dispatch must be guarded to main")
require('"$GITHUB_REPOSITORY" != KevinCFechtel/FluxNews' in jobs["preflight"],
        "release orchestration must be restricted to the FluxNews repository")

require("needs: preflight" in jobs["rust"], "Rust gate must depend only on preflight")
require("inputs.scope" not in jobs["rust"], "Rust gate must run once for every candidate scope")
require(jobs["rust"].count("cargo test --locked") == 1, "Rust tests must appear exactly once")
require("needs: preflight" in jobs["security"], "Security audit must follow release preflight")
require("uses: ./.github/workflows/dependency-security.yml" in jobs["security"],
        "Release must reuse the full RustSec audit")
require("source_sha: ${{ needs.preflight.outputs.sha }}" in jobs["security"],
        "Release security audit must inspect the exact candidate SHA")
require("base_sha:" not in jobs["security"], "Release audit must not grandfather existing findings")
require("if:" not in jobs["security"], "Release security audit must run for every platform/mode")

for platform, job_id in (("ios", "ios"), ("macos", "macos"), ("android", "android-tests"),
                         ("android", "prepare-fdroid")):
    block = jobs[job_id]
    require(f"inputs.scope == '{platform}'" in block and "inputs.scope == 'all'" in block,
            f"{job_id} must be selected only by its scope or all")

require("fdroid/submit_native.py prepare-candidate" in jobs["prepare-fdroid"]
        and "name: fdroid-submission-plan" in jobs["prepare-fdroid"],
        "release must prepare the submission metadata before building")
for job_id in ("fdroid", "fdroid-repeat"):
    block = jobs[job_id]
    require("needs: [preflight, prepare-fdroid]" in block and "submission_plan: true" in block,
            f"{job_id} must build the prepared submission metadata")
    require("uses: ./.github/workflows/fdroid-native.yml" in block,
            f"{job_id} must reuse fdroid-native.yml")
    require("needs.preflight.outputs.sha" in block,
            f"{job_id} must build the preflight SHA")
require("inputs.mode" not in jobs["fdroid-repeat"] + jobs["compare"],
        "both modes must compare two F-Droid builds")
require("artifact_name: fdroid-native-repeat" in jobs["fdroid-repeat"],
         "repeat F-Droid build needs a distinct artifact")
require("independent_workdir: true" in jobs["fdroid-repeat"],
        "the repeat F-Droid build must use a different absolute path")
require("needs: [fdroid, fdroid-repeat]" in jobs["compare"],
        "reproducibility comparison must depend on both F-Droid builds")
require("cmp --" in jobs["compare"], "reproducibility gate must compare APK bytes")

sign = jobs["sign-android"]
for gate in ("needs.security.result == 'success'", "needs.rust.result == 'success'", "needs.fdroid.result == 'success'",
             "needs.android-tests.result == 'success'", "needs.compare.result == 'success'"):
    require(gate in sign, f"Android signing is missing gate: {gate}")
require("environment: release-testing" in sign, "signer must use release-testing environment")
for secret in ("KEYSTORE_BASE64", "KEYSTORE_PASSWORD", "KEY_PASSWORD", "KEY_ALIAS"):
    require(f"secrets.{secret}" in sign, f"signer is missing secret {secret}")
require("Build/sign-release-apk.sh" in sign, "signer must call the canonical signing script")
require("needs: [preflight, security," in sign, "Signer must depend on strict security result")
require_isolated_signer(sign, "release signer", "${{ needs.preflight.outputs.sha }}")
require(RELEASE.count("secrets.") == sign.count("secrets."),
         "release signing secrets must not be referenced by build or publishing jobs")

replay = jobs["replay-android"]
require("needs: [preflight, fdroid-repeat, sign-android]" in replay
        and "name: flux-android-signed" in replay and "name: fdroid-native-repeat" in replay
        and "fdroid/submit_native.py compare-candidate" in replay and "apk_sha256:" in replay,
        "release replay must verify the signed candidate against the independent F-Droid APK")
require("environment:" not in replay and "secrets." not in replay,
        "release replay requires no private signing or publication credentials")

diagnostic_jobs = job_blocks(DIAGNOSTIC)
require(set(diagnostic_jobs) == {"build", "sign"},
        "diagnostic workflow must have separate build and signing jobs")
diagnostic_build = diagnostic_jobs["build"]
diagnostic_sign = diagnostic_jobs["sign"]
require("github.repository == 'KevinCFechtel/FluxNews'" in diagnostic_build and
        "github.ref == 'refs/heads/main'" in diagnostic_build,
        "diagnostic build must be restricted to this repository's main branch")
require("secrets." not in diagnostic_build and "environment:" not in diagnostic_build,
        "diagnostic build must not access signing secrets or the protected environment")
require("ref: ${{ github.sha }}" in diagnostic_build,
        "diagnostic build must use the immutable dispatch SHA")
require("needs: build" in diagnostic_sign, "diagnostic signer must depend on the unsigned build")
require_isolated_signer(diagnostic_sign, "diagnostic signer", "${{ github.sha }}")
require(DIAGNOSTIC.count("secrets.") == diagnostic_sign.count("secrets."),
        "diagnostic signing secrets must only occur in the isolated signer")
require("actions/upload-artifact@" in diagnostic_build and
        "actions/download-artifact@" in diagnostic_sign and
        "name: android-signing-diagnostic-unsigned" in diagnostic_build and
        "name: android-signing-diagnostic-unsigned" in diagnostic_sign,
        "diagnostic jobs must hand off only the unsigned APK from this run")
require("path: android/app/build/outputs/apk/production/release/app-production-release-unsigned.apk" in diagnostic_build,
        "diagnostic build artifact must contain only the APK, not executable signing scripts")

publish = jobs["publish"]
require("environment: release-testing" in publish,
        "publication must require protected environment approval")
require("    env:\n" not in publish.split("    steps:\n", 1)[0],
        "publisher must not set GH_TOKEN as a job-scoped environment variable")
publish_steps = step_blocks(publish)
promotion_steps = [step for step in publish_steps if "gh release create" in step]
require(len(promotion_steps) == 1 and "GH_TOKEN: ${{ github.token }}" in promotion_steps[0],
        "publisher must explicitly inject GH_TOKEN only into the promotion step")
require(publish.count("GH_TOKEN:") == 1, "publisher must inject its token exactly once")
require("always() && !cancelled()" in publish,
        "publisher must evaluate explicit results even when unselected jobs are skipped")
require("permissions: {contents: write}" in publish,
        "only publisher should request contents:write")
require(RELEASE.count("contents: write") == 1,
        "contents:write must be restricted to exactly one job")
for gate in ("needs.preflight.result == 'success'", "needs.security.result == 'success'", "needs.rust.result == 'success'",
             "needs.android-tests.result == 'success'", "needs.sign-android.result == 'success'",
             "needs.replay-android.result == 'success'",
             "needs.ios.result == 'success'", "needs.macos.result == 'success'"):
    require(gate in publish, f"publisher is missing selective gate: {gate}")
require("needs: [preflight, security," in publish, "Publisher must depend on strict security result")
require("needs.replay-android.outputs.apk_sha256" in publish and "sha256sum --check -" in publish,
        "publisher must upload the exact APK verified by the signature replay")

ci_jobs = job_blocks(CI)
require("security" in ci_jobs and "security]" in ci_jobs["gate"],
        "Required CI Gate must depend on the security regression gate")
require("uses: ./.github/workflows/dependency-security.yml" in ci_jobs["security"],
        "PR security job must reuse the audited workflow")
require("ref: ${{ github.sha }}" in ci_jobs["changes"],
        "PR selection must check out the immutable proposed merge commit")
require('detect --pr-head "$PR_HEAD_SHA"' in ci_jobs["changes"] and
        "PR_HEAD_SHA: ${{ github.event.pull_request.head.sha }}" in ci_jobs["changes"],
        "PR selection must verify the merge checkout against the event head")
require("base_sha: ${{ steps.select.outputs.base_sha }}" in ci_jobs["changes"],
        "PR selection must expose the actual merge parent as the comparison base")
for consumer in ("security", "android"):
    require("base_sha: ${{ needs.changes.outputs.base_sha }}" in ci_jobs[consumer],
            f"PR {consumer} checks must use the same verified merge-parent base")
require("github.event.pull_request.base.sha" not in CI,
        "PR selection and auditing must not use a potentially stale event base")
require("source_sha: ${{ github.sha }}" in ci_jobs["security"],
        "PR audit must inspect GitHub's proposed merge commit")
require("pull_request:" not in SECURITY, "PR audits must be owned by the required CI workflow")
require("schedule:" in SECURITY and "workflow_dispatch:" in SECURITY and "workflow_call:" in SECURITY,
        "Full security audit must support daily, manual and release runs")
require("cargo install cargo-audit --version 0.23.0 --locked" in SECURITY,
        "Audit parser must use the pinned cargo-audit JSON format")
require('args+=(--base "$BASE_SHA")' in SECURITY,
        "Only an explicit PR base may enable regression mode")
require("if: always()" in SECURITY and "actions/upload-artifact@" in SECURITY,
        "Failed full/regression audits must preserve evidence")
for forbidden in ("continue-on-error", "pull_request_target", "--ignore", "|| true"):
    require(forbidden not in SECURITY, f"Security workflow must not use {forbidden}")

exact_all_tags = 'tags=("android/v$VERSION" "ios/v$VERSION" "macos/v$VERSION" "v$VERSION")'
require(exact_all_tags in publish, "all scope must create exactly the four documented tags")
require("RELEASE_TAG: ${{ needs.preflight.outputs.tag }}" in publish and 'tags=("$tag")' in publish,
        "the publisher must use the tag selected by candidate preflight for single-platform releases")
require(publish.count("gh release create") == 1 and RELEASE.count("gh release create") == 1,
        "there must be exactly one GitHub Release creation path")
for marker in ('git/refs', "gh release create"):
    require(RELEASE.count(marker) == publish.count(marker),
            f"{marker} must exist only in the publisher")
require("promotion_started=1" in publish and "report_partial_promotion" in publish,
        "publisher must diagnose a failure after tag creation begins")
require("automation will not rewrite or delete tags" in publish,
        "partial promotion diagnostic must preserve tag immutability")

require("workflow_call:" in FDROID, "F-Droid workflow must be reusable")
gradle_distribution = re.search(
    r"^distributionUrl=https\\://services\.gradle\.org/distributions/gradle-(\d+\.\d+\.\d+)-bin\.zip$",
    GRADLE_WRAPPER, re.MULTILINE,
)
require(gradle_distribution is not None, "Android wrapper must pin an official stable Gradle distribution")
require("android/gradle/wrapper/gradle-wrapper.properties" in FDROID and
        "runuser -u vagrant -- gradlew-fdroid --version" in FDROID and
        'grep -Fx "Gradle $version"' in FDROID,
        "F-Droid Gradle pin must come from the source checkout's Android wrapper")
require(re.search(r"image: registry\.gitlab\.com/fdroid/fdroidserver@sha256:[0-9a-f]{64}", FDROID)
        and re.search(r"FDROIDSERVER_SHA: [0-9a-f]{40}\b", FDROID)
        and "--on-server --no-tarball" in FDROID and "fetchsrclibs --verbose" in FDROID,
        "F-Droid CI must run the full recipe in a pinned official buildserver")
require('"$FDROIDSERVER/fdroid" rewritemeta de.circle_dev.flux_news' in FDROID
        and 'diff -u "${diff_options[@]}" "$original" "$metadata"' in FDROID
        and 'if [[ "$SUBMISSION_PLAN" != true ]]; then' in FDROID
        and "scanner --verbose --exit-code" in FDROID,
        "F-Droid CI must reject noncanonical metadata and scanner findings")
require("git clone --no-checkout https://github.com/KevinCFechtel/FluxNews.git" in FDROID,
        "F-Droid must check out sources from FluxNews")
require('builds[0]["rm"] == ["Archived/Flutter"]' in FDROID,
        "native F-Droid validation must exclude the archived Flutter source")
require(re.search(r"source_sha:\n\s+required: true", FDROID) is not None,
        "reusable F-Droid workflow must require source_sha")
require("ref: ${{ inputs.source_sha || github.event.pull_request.head.sha || github.sha }}" in FDROID,
        "F-Droid checkout must honor the candidate SHA")
require("name: ${{ inputs.artifact_name || 'fdroid-native-recipe-diagnostics' }}" in FDROID,
        "F-Droid artifact must support independent build names")

submission = job_blocks(SUBMIT)
require(set(submission) == {"prepare", "build", "reproduce", "publish"},
        "F-Droid submission must isolate preparation, build, comparison and GitLab writes")
require(re.findall(r"^  (\w+):", SUBMIT.split("permissions:", 1)[0], re.M) == ["workflow_dispatch"],
        "F-Droid submission must be manual only")
require("permissions:\n  contents: read" in SUBMIT and "contents: write" not in SUBMIT,
        "F-Droid submission cannot modify GitHub releases or tags")
for stage in ("prepare", "publish"):
    require("github.ref == 'refs/heads/main'" in submission[stage]
            and "github.repository == 'KevinCFechtel/FluxNews'" in submission[stage],
            f"{stage} must guard the repository and main")
for stage in ("prepare", "build", "reproduce"):
    require("environment:" not in submission[stage] and "secrets." not in submission[stage],
            f"{stage} must not use a privileged environment or secret")
writer = submission["publish"]
require("needs: reproduce" in writer and "environment: fdroid-submit" in writer,
        "GitLab writes require successful reproduction and environment approval")
require("inputs.mode == 'submit' || inputs.mode == 'update'" in writer,
        "validate must not enter the protected environment")
require("cancel-in-progress: false" in writer and "group: fdroiddata-fluxnews-write" in writer,
        "GitLab write operations must share a concurrency group")
writer_steps = step_blocks(writer)
require("FDROID_GITLAB_TOKEN: ${{ secrets.FDROID_GITLAB_TOKEN }}" in writer_steps[-1]
        and "fdroid/submit_native.py publish" in writer_steps[-1]
        and SUBMIT.count("secrets.") == 1,
        "the GitLab secret must be injected only into the GitLab write step")
require("ref: \"${{ github.sha }}\"" in writer and "fdroid-submission-build" not in writer,
        "the privileged job must use dispatch-time main tools and only the validated submission plan")
require("uses: ./.github/workflows/fdroid-native.yml" in submission["build"]
        and "source_sha: ${{ needs.prepare.outputs.sha }}" in submission["build"]
        and "submission_plan: true" in submission["build"],
        "submission must reuse the source build with the release SHA and reviewed recipe")
require("needs: [prepare, build]" in submission["reproduce"]
        and "fdroid/submit_native.py compare" in submission["reproduce"]
        and "fdroid-submission-plan" in submission["reproduce"]
        and "fdroid-submission-build" in submission["reproduce"],
        "compare must gate publication using the original plan and the source-built APK")
require("fdroid-submit.yml" in CONTRACT_CI and "test_submit_native.py" in CONTRACT_CI,
        "contract CI must lint and exercise the submission")

require("[0-9a-f]{40}" in CANDIDATE, "candidate checker must require a full SHA")
require("git merge-base --is-ancestor" in CANDIDATE, "candidate SHA must be reachable from main")
for tag in ('"android/v$version"', '"ios/v$version"', '"macos/v$version"', '"v$version"',
            '"$base_tag-build.$android_code"'):
    require(tag in CANDIDATE, f"candidate checker is missing tag {tag}")
require("Partial combined release state detected" in CANDIDATE,
        "candidate checker must identify partial combined promotion state")

expected_fingerprint = "fee5401bc9d59cf5a8a461ba9698c482e87ed8ffb9258786a3d01d0356ea2ebb"
require(expected_fingerprint in SIGN, "developer signing fingerprint changed or is missing")
require(expected_fingerprint in (ROOT / "fdroid/submission_release.py").read_text(),
        "F-Droid must verify the same developer certificate as the canonical signer")
require("apksigner" in SIGN and "aapt" in SIGN,
        "signing script must verify certificate and APK identity")
require('[0-9]+\\.[0-9]+\\.[0-9]+' in SIGN,
        "signer must validate version names before constructing output paths")
require(SIGN.index('verify_apk_identity "$src"') < SIGN.index('base64 --decode'),
        "unsigned APK identity must be verified before materializing the key")
require('verify_apk_identity "$apk"' in SIGN, "signed APK identity must also be verified")
require("trap 'rm -f --" in SIGN and 'chmod 600 "$ks"' in SIGN,
        "temporary keystore must remain private and be cleaned up on exit")

require('".github/workflows/**"' in CONTRACT_CI,
        "all workflow changes must trigger cheap toolchain/release contract CI")
require("test_rust_toolchain_contract.py" in CONTRACT_CI,
        "cheap CI must verify independent Action and Rust compiler pins")
require("actionlint" in CONTRACT_CI and "test-release-workflow-contract.py" in CONTRACT_CI,
        "cheap CI must run actionlint and the project release contract")
require(".github/workflows/android-signing-diagnostic.yml" in CONTRACT_CI,
        "cheap CI must lint the protected diagnostic workflow")
for forbidden in ("git push --force", "git tag -f", "update-ref -f"):
    require(forbidden not in RELEASE + CANDIDATE + SIGN,
            f"forbidden tag rewrite primitive present: {forbidden}")

print("Scoped release workflow contract: PASS")
