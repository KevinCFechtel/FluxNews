# Unified Release and Distribution

> **Status: RELEASE ORCHESTRATION IMPLEMENTED / CHANNEL-SPECIFIC RELEASE ACCEPTANCE STILL OPEN**
>
> The native macOS, iOS/iPadOS and Android replacement is complete. The shared
> release CLI and scoped GitHub release orchestration are implemented in
> FluxNews; this document now owns the remaining channel-specific validation and
> distribution rules. It does not reopen product implementation, migration
> acceptance, or frozen architecture.

## 1. Goals

Create one coherent release-scripting model across Android, iOS and macOS.

The release layer should:

- expose consistent version/build-number inputs;
- separate local build/test concerns from signed distribution preparation;
- validate package/bundle identifiers, versions, embedded extensions and signing;
- put final artifacts in predictable `dist/` locations;
- fail early on missing signing configuration or identity mismatches;
- be callable locally and from GitHub Actions without duplicating release logic;
- keep secrets, keystores, provisioning material and App Store credentials out of Git;
- allow CI to build release artifacts when useful, without making CI artifact
  publication the primary Apple distribution mechanism.

Platform-specific store requirements remain explicit. "Unified" means a common
interface and ownership model, not one generic script that hides important
differences between Gradle, Xcode, Play, F-Droid and App Store Connect.

## R1 implementation — production-first defaults (17 October 2026)

The existing platform build scripts now default to production **release build configurations**, not debug configurations. Debug/development identities require explicit arguments. This does **not** mean that a normal build publishes to a store, nor that every release-configured artifact is store-signed.

- Android: `android/Build/build-app.sh` defaults to `productionRelease` (APK). Use `developmentDebug` explicitly for debug and `productionBundle <versionCode> <versionName>` for a signed Play AAB.
- iOS: `apple/ios/Build/build-app.sh` defaults to the production-identity `Upgrade Test` configuration; `developmentDebug` selects Debug. `apple/ios/Build/archive.sh` and `export-appstore.sh` default to the production identity; `developmentRelease` remains explicit.
- macOS: `apple/macos/Build/build-app.sh` defaults to the Release configuration; `CONFIGURATION=Debug` opts into debug. `--build-number N --version-name V` overrides the version for normal builds. Its existing `DEVELOPMENT_SIGNING` behavior is unchanged; store-signed distribution uses the separate archive/export scripts.

The shared entry point is now `bash Build/release.sh`. Examples:

```bash
bash Build/release.sh android
bash Build/release.sh android --debug
bash Build/release.sh android --target play --version-code 2026101701 --version-name 3.0.0
bash Build/release.sh ios
bash Build/release.sh ios --target appstore --version-code 3002 --version-name 3.0.0
bash Build/release.sh macos
bash Build/release.sh macos --debug
bash Build/release.sh macos --version-code 3002 --version-name 3.0.0
bash Build/release.sh macos --target appstore --version-code 3002 --version-name 3.0.0
```

The entry point delegates to the existing platform scripts. Apple App Store export creates an IPA for **manual** Transporter upload only. Play produces an AAB without uploading. Version inputs are mandatory for store targets. The shared CLI deliberately has no F-Droid target: native F-Droid candidate validation is owned by the dedicated F-Droid workflow and the gates in [FDROID_OPEN_GATES.md](FDROID_OPEN_GATES.md). macOS App Store archive/export is implemented provisionally and still requires real signing/export validation on a Mac.

**R1 implementation status:** output normalization for Play AAB and iOS IPA is implemented, the shared CLI is covered by `bash Build/test-release-cli.sh`, and scoped candidate orchestration is implemented in `.github/workflows/release.yml`. Remaining work is channel-specific acceptance: Apple store signing/export/Transporter validation, final Android/F-Droid release-candidate gates, and the explicitly authorized publication steps. Existing scripts' legacy invocation forms remain for compatibility.

## 2. Implemented release command interface

The supported entry point is `bash Build/release.sh`; the executable
argument contract and examples are recorded above under **R1 implementation**
and in `bash Build/release.sh --help`. It accepts a platform followed by
named options such as `--target`, `--version-code`, `--version-name`
and `--debug`; it does **not** accept the former positional
`android play N V` or `ios appstore N V` design.

The historical proposal for `Build/release.sh android fdroid N V` was
**not implemented**. Native F-Droid build validation and publication gates
belong to the dedicated workflow and
[FDROID_OPEN_GATES.md](FDROID_OPEN_GATES.md). No shared CLI F-Droid
`--target` is supported.

Release preparation delegates to platform-owned scripts. Commands do not
implicitly publish to stores. The optional macOS `--target developer-id`
channel produces a separate notarized outside-store artifact.

## 3. Common release contract

All production release paths should accept explicit versions.

### Android

- `versionCode`: positive integer accepted by Android/Play/F-Droid.
- `versionName`: user-visible release version.

### Apple

- `CFBundleVersion`: explicit monotonically increasing build number.
- `CFBundleShortVersionString`: user-visible release version.
- Host app and embedded extensions must use matching versions.

Release scripts must never silently invent a production version when invoked for
store distribution.

All final scripts should print a concise release summary containing:

- platform/distribution target;
- application/bundle ID;
- version;
- build/version code;
- artifact path;
- signing identity/certificate fingerprint where safe and useful;
- whether publication occurred.

### GitHub Actions signing and publication boundary

The Android signing workflows use the existing **`release-testing` environment**.
Its repository settings must allow only the `main` branch, require an explicit
owner/reviewer approval and disallow administrator bypass. A solo owner may
approve their own deployment; enabling self-review prevention requires another
trusted reviewer.

`KEYSTORE_BASE64`, `KEYSTORE_PASSWORD`, `KEY_PASSWORD` and `KEY_ALIAS` must exist
**only as environment secrets**, not as duplicate repository secrets. Moving
these values does not change the Android signing identity. Keep the original
keystore and passwords in a separate encrypted backup; GitHub cannot reveal
existing secret values for recovery.

- `.github/workflows/android-signing-diagnostic.yml` is a manual, main-only
  diagnostic: a secret-free build job uploads only its unsigned APK, then an
  isolated, environment-protected job downloads that APK from the same workflow
  run and signs it. Both jobs use the immutable dispatch SHA. The signed
  diagnostic remains an Actions artifact, not a GitHub Release.
- `.github/workflows/release.yml` retains its exact-candidate tests, RustSec and
  F-Droid/reproducibility gates. Only after those gates pass does its protected
  signing job receive the unsigned APK. Signing does not repeat the build.
  Before the publication approval, a separate read-only job extracts the
  developer signatures from that APK, applies them to the second F-Droid
  build and checks the SHA-256 of the entire result. The publisher checks
  that same digest before creating any tag.
- Both signing jobs check out only the canonical `Build/sign-release-apk.sh`,
  install Java/Android build tools without Gradle caches, Rust, NDK or application
  builds, and inject the four secrets only into the signing step. They validate
  APK identity before using the key and verify the final APK identity and the
  established certificate fingerprint afterward. The temporary keystore is
  private and removed on exit.
- The release publisher also uses `release-testing`, so publication is an
  explicitly approved deployment for every platform. Depending on which jobs
  are awaiting approval, GitHub may require another approval after Android
  signing and signature replay. Validation-only dispatches compare both
  unsigned F-Droid builds and neither sign nor publish.
- External Actions in all active workflows, including reusable release
  dependencies, are pinned to full commit SHAs, with their version tags retained
  as comments for reviewed Dependabot updates. Checkouts do not persist Git credentials;
  the publisher explicitly exposes `GH_TOKEN` only to its promotion step.

Before approving a deployment, review the workflow/source changes and the
requested candidate SHA, not just a green test result. Step-scoped secrets are
not a sandbox against malicious earlier steps in the same job, which is why
application builds and signing run on separate GitHub-hosted runners. The
protected environment remains a review boundary, not proof that approved code
or third-party tooling is free of malicious behavior.

The existing cheap release-contract CI checks the diagnostic workflow as well
as the release workflow: Action pins, non-persisted checkout credentials,
separate build/sign jobs, step-scoped secrets, environment-gated publication and
pre-sign APK identity validation. These checks do not themselves perform a
signing run or authorize publication.

Repository-wide Actions allowlisting, external-contributor approval,
Actions-only CodeQL scanning and the post-merge SHA-enforcement switch are owned
by [the dependency/security policy](DEPENDENCY_MAINTENANCE.md#github-actions-supply-chain-controls).

## Android release promotion policy (decision: 18 October 2026)

> **Binding release policy; orchestration implemented.** This policy applies to
> Android/FluxNews releases. The scoped release workflow now performs candidate
> checks, F-Droid source-build/reproducibility checks, Android signing and
> immutable-tag/GitHub-Release promotion when explicitly dispatched in release
> mode. It does **not** imply that the remaining F-Droid signature/upgrade gates
> or an official F-Droid publication have passed acceptance.

**Channel ownership and cadence**

- **GitHub Releases** and **F-Droid** follow the latest *approved* FluxNews
  release. New approved releases must not be held back by Google Play review.
  F-Droid's external build/review queue can introduce a delay after submission.
- **Google Play** is a separate, owner-operated distribution channel. The owner
  chooses when to prepare, upload and publish an AAB. Slow Google review must
  not block GitHub Releases, F-Droid submissions or continued development on
  `main`. Do not automate Play submission/publication.
- One source version and immutable release commit identify the approved release.
  It is acceptable for Play to remain on an older published version and skip
  intermediate GitHub/F-Droid releases. All Android version codes must stay
  compatible with Android's monotonic update rules.

**Required promotion sequence — fail closed**

1. Select an Android release candidate: explicit `versionName`,
   `versionCode`, full source commit SHA and candidate release notes. Treat
   the SHA as immutable for this attempt; do not create the *final* release tag
   or publish a GitHub Release yet.
2. Run the common Android/Rust release checks and **one actual F-Droid
   metadata/scanner/source-build gate against that exact SHA**. The gate must
   produce a nonempty unsigned APK and verify the application ID
   `de.circle_dev.flux_news`, versions, and required native architectures
   (`arm64-v8a`, `x86_64`, `armeabi-v7a`). Reject missing, failed, skipped or
   inconclusive mandatory checks. Reuse existing checks and avoid duplicate
   native builds.
   The reusable RustSec workflow also performs a **full security audit of this
   exact candidate SHA**, without a PR baseline. Existing vulnerabilities accepted
   by a PR regression comparison are not release waivers. Pure `unmaintained`
   findings remain visible maintenance warnings and do not block release;
   vulnerabilities, other blocking warning kinds and incomplete audits still do,
   as defined in `DEPENDENCY_MAINTENANCE.md`. The `security` result
   must be successful before Android signing or any platform's tag/publication
   step; missing, skipped, cancelled or failed results do not permit promotion.
   This security check also runs for iOS/macOS and validation-only dispatches.
3. Before any first native F-Droid publication, also close B2's dependency
   provenance, reproducibility, historical metadata/signature and
   Flutter-to-native signed-update acceptance criteria. CI success alone does
   **not** establish signing/update compatibility.
4. **Only after all required gates succeed for the same SHA**, create the
   immutable version tag on that tested SHA, publish the corresponding GitHub
   Release and its validated artifacts/release notes, and prepare/submit the
   matching F-Droid recipe referencing that exact tag/SHA. F-Droid submission
   must be explicit and separate from build verification.
5. Official F-Droid infrastructure has its own acceptance/build cycle. A
   successful local or GitHub Actions recipe build is required before GitHub
   publication but does **not** guarantee a successful official F-Droid build.
    Track an external failure explicitly. A recipe-only fix can update the
    existing Merge Request after reproducing the published APK again. A fix to
    the application or its dependencies requires a newly tested release candidate
    (normally the next patch release).

**When a candidate fails**

- **No GitHub Release, final tag or F-Droid submission** when any mandatory
  gate fails. Fix the cause on a development/release branch, create a new
  commit/SHA, and rerun *all mandatory gates for that new SHA* before promotion.
  Keep development on `main` independent of any pending store review.
- CI must check the exact commit, expected metadata and actual APK content; a
  workflow marked green with `1 build failed`, or without an APK, is a failure.
- Cost-control: build F-Droid on explicit release validation and focused
  F-Droid changes rather than every documentation-only update. Use path-aware
  triggers, reusable jobs, scoped concurrency/cancellation and **one** recipe
  build per candidate where possible. Do not tie Google Play or Apple jobs to
  the F-Droid gate merely for sequencing.

**Google Play release notes**

- The owner may submit a later approved release directly and omit intervening
  GitHub/F-Droid versions. Generate Play-specific release notes as the
  cumulative *user-relevant* changes since the version **last actually
  published on Google Play**, not since the last GitHub release or an
  unapproved Play submission. Review the combined notes manually before
  uploading the selected signed AAB.
- Review delays, replaced submissions and Managed Publishing do not change the
  identity or readiness of the GitHub/F-Droid source release.

**Implementation status (18 October 2026):** PR
[#66](https://github.com/KevinCFechtel/Flux/pull/66) has a successful
[experimental recipe-build run](https://github.com/KevinCFechtel/Flux/actions/runs/39140681750)
for Android 3.0.0 / `2026101801`, including APK identity/ABI validation.
This proves one CI test build, **not** repeatable official F-Droid eligibility,
historic-signing compatibility or implemented release promotion. PR #66
remains separate from this documentation decision.

### Platform-specific version files (decision: 18 October 2026)

The repository records release versions in **one committed file per platform**:

| File | Application | Keys |
| --- | --- | --- |
| `Build/versions/android.properties` | Android (GitHub, F-Droid, Play) | `VERSION_NAME`, `BUILD_NUMBER` |
| `Build/versions/ios.properties` | iOS/iPadOS | `VERSION_NAME`, `BUILD_NUMBER` |
| `Build/versions/macos.properties` | macOS (App Store, optional Developer ID) | `VERSION_NAME`, `BUILD_NUMBER` |

`VERSION_NAME` is the marketing version; `BUILD_NUMBER` maps to Android
`versionCode` or Apple `CFBundleVersion`. A platform-specific version
change must be reviewed and committed with the intended source changes.
The files start at the previously shared values, `3.0.0` and
`2026101801`, **without declaring any new release or bumping versions**.
They may diverge later as release cycles become independent.

`bash Build/release.sh <platform>` defaults to that platform's committed
file; explicit `--version-code` and `--version-name` together continue to
override it, preserving the existing CLI contract. A missing/incomplete
platform version file is an error, not permission to fall back silently to
another platform. Internal Gradle/Xcode development fallbacks are **not**
production release-version sources.

The eventual release orchestrator reads and validates the requested
platform file(s), their monotonically compatible build numbers and the exact
candidate SHA. It must **not** generate/auto-increment versions or push
version-bump commits during promotion. For `all` releases it additionally
checks that all three `VERSION_NAME` values match; differing numbers imply
separate platform releases. The F-Droid recipe/versionCode and versionName
must agree with the **Android** file, but historical F-Droid entries and
signing fingerprints remain immutable. Do not introduce multiple manually
maintained version authorities in Gradle, Xcode, F-Droid and Actions.

**Implementation state:** The per-platform version files, shared CLI selection,
candidate checks, scoped release workflow and native F-Droid recipe generation
are implemented in FluxNews. Historical PR #66 in the retired Flux repository
records part of that implementation history only. No documentation change
authorizes a tag, store upload or F-Droid submission; those remain explicit
owner-controlled release actions.

## 4. Android — Google Play

The current Android build already has a canonical production bundle path through
`android/Build/build-app.sh productionBundle <versionCode> <versionName>`.

Keep that path as the implementation basis, but normalize it behind the shared
release interface.

The Play preparation step must:

- produce the signed production AAB;
- retain application ID `de.circle_dev.flux_news`;
- require explicit versionCode/versionName;
- validate the configured Play upload signing identity;
- verify the resulting bundle/package metadata;
- write the final AAB to a stable `dist/` location;
- never commit signing properties or keystores.

Uploading to Play Console and releasing there are deliberately manual
owner-controlled actions. This repository must prepare/validate a selected
signed Play AAB without automatically submitting or publishing it. The owner
may skip intervening GitHub/F-Droid versions and use consolidated release notes
relative to the last version actually published on Play; see the Android
release promotion policy above.

## 5. Android — F-Droid

The native F-Droid **build/verify** path is implemented in FluxNews. It prepares
candidate metadata from an explicit source SHA, runs F-Droid lint/scanner/source
builds, verifies package/version/ABI contents and is reused by the scoped release
workflow. The exact remaining publication gates are authoritative in
[FDROID_OPEN_GATES.md](FDROID_OPEN_GATES.md).

What is still required is the **official publication/cutover acceptance**, not
another independent native build implementation. In particular, FD-01, FD-04,
FD-05 and FD-06 remain open as documented there, and FD-03 must be repeated for
the actual FluxNews release candidate SHA.

Requirements:

- preserve the existing F-Droid application/package identity;
- keep F-Droid signing independent from Google Play signing;
- support the architectures accepted for the native release;
- be reproducible and compatible with F-Droid's build constraints;
- avoid hidden network/bootstrap steps that make source builds non-reproducible;
- prepare/update native F-Droid metadata from the development `Flux` source
  for pre-cutover testing, then from the release source in `FluxNews` after migration;
- validate a signed in-place update over the existing Flutter F-Droid variant;
- retain old Flutter F-Droid metadata/releases until native update compatibility
  is proven;
- make secrets/signing inputs GitHub Actions secrets or local ignored files,
  never repository content.

### F-Droid GitHub Actions

Before an Android release, `.github/workflows/release.yml` prepares the
proposed YAML against the official `fdroiddata` metadata with the same
generator used for submission. Both independent builds use that proposal
and the pinned official buildserver via `.github/workflows/fdroid-native.yml`.
The second build uses a different absolute build directory. Each must pass
strict `rewritemeta`, lint, source scanning and APK identity
checks; the unsigned APKs must match byte for byte. In `release` mode the
developer signatures must also reproduce the exact signed APK on the second
build before GitHub publication. The release workflow alone builds, signs
and publishes the GitHub distribution APK.

After publication, dispatch `.github/workflows/fdroid-submit.yml` on **`main`**
in `KevinCFechtel/FluxNews`. Set `release_tag` to the immutable published
`android/vX.Y.Z`, `android/vX.Y.Z-build.<versionCode>` or combined `vX.Y.Z`
release with an Android APK. Check the
[open gates](FDROID_OPEN_GATES.md) before approving the first submission.

| Mode | Operation |
| --- | --- |
| `validate` | Reads the official `fdroiddata` metadata, verifies the published APK, and prepares the YAML and public signatures. Runs lint, the blocking source scan, source build and signature replay. All jobs are secret-free with respect to GitLab. |
| `submit` | Runs the same checks, then requests `fdroid-submit` approval. Pushes a release-specific branch to `FDROID_GITLAB_FORK` and opens a Merge Request to `fdroid/fdroiddata:master`. An existing matching open request is reported without a second request or a branch update. |
| `update` | Set `merge_request_iid` to the number from the **official** Merge Request URL. The workflow validates its release, fork, branch, open state and file changes; it adds a commit to the existing branch after the same checks and approval. The discussion and reviews stay on that request. |

F-Droid checks stable Android tags (`android/vX.Y.Z` and
`android/vX.Y.Z-build.<versionCode>`) using the tagged
`Build/versions/android.properties` file. `AutoUpdateMode: None` keeps build
recipe and developer-signature submission manual. If F-Droid has already
updated `CurrentVersion` and `CurrentVersionCode` for a release, the workflow
can still submit its exact recipe and signatures if the build is absent.
The source recipe also reads those values from the tagged checkout for
Gradle, checks them against the build entry, and reads the Rust compiler pin
from the tagged checkout's `rust-toolchain.toml`. Published recipes through
Android 3.0.1 retain their original Rust version lookup.

For an Android build revision, validate the revision tag after publication.
An open MR for another build of the same version still refers to its original
release and signatures; `update` cannot switch the release of an MR. To keep
the review in that MR, recheck its exact head and the upstream changes against
the validated proposal. Append a commit to the existing branch with the exact
validated YAML and public signatures for the revision. Remove only the
superseded build and signatures added by that MR. Confirm the new head in
both the fork and the MR, and check the GitLab pipeline for that commit.
See the [record for !62917](FDROID_OPEN_GATES.md#aktueller-kandidat-fluxnews-300-build-2026121801-19-dezember-2026).

Use the job summary for the Merge Request link, IID and changed FluxNews files.
The preparation artifact contains the proposed YAML, signatures and snapshot
identity. The version and source come from the release commit; recipe changes
come from the reviewed `fdroid/metadata/de.circle_dev.flux_news.yml` template on
the dispatch commit of `main`. The reusable build uses the pinned official
Debian Trixie buildserver image, fdroidserver revision, and buildserver Gradle
wrapper. `fdroid build --on-server` installs the recipe's system dependencies
in the disposable container. CI rejects any change that `fdroid rewritemeta`
would make to the exact proposed YAML. For a maintainer-requested recipe fix, merge it
to `main`, then dispatch `update` with the original tag and IID. Include any
build-field fixes or text edits already made on the MR branch in the reviewed
template. The update compares them with the last submission and blocks
unincorporated edits, including recipe comments and field order.
Compatible descriptive metadata edits are retained. The workflow applies the
exact validated FluxNews files to the latest official upstream snapshot.
Changes limited to recognized metadata or signatures of other apps, or regular
`srclibs/<name>.yml` files for libraries absent from the validated build
recipe, do not require a new source build. Changes to FluxNews files, source
libraries used by that build, shared F-Droid build or publishing configuration,
or unclassified paths require fresh validation.
The release, Merge Request assignment, fork branch head and submitted file
digests must still match the validated plan. If upstream moves again just
before the push, the workflow refreshes and rechecks once; continued movement
or a conflict stops the run. An identical update is a no-op. A timed-out or
failed push is followed by bounded read-only checks of the fork ref and the open
MR. Success requires both to report the exact intended commit. If GitLab does
not confirm that state, the workflow stops for manual review without sending
another push. A branch with no matching open request is never taken over.

The [F-Droid dual-publication method](https://f-droid.org/en/docs/Reproducible_Builds/#publish-both-upstream-developer-signed-and-f-droid-signed-apks)
uses `fdroid signatures` on the verified published APK, plus a public signer
certificate for the v2/v3-only form. The proposal keeps both historical signing
key fingerprints, recipes and signatures. The rebuilt APK is test evidence:
replaying those exact public signatures must reproduce the published bytes. If
the application or its dependencies need to change, prepare a new candidate via
the release workflow. The original source SHA, tag and APK stay immutable.

### F-Droid GitLab token location and protection

`FDROID_GITLAB_TOKEN` is stored **only as an environment secret** in the
`KevinCFechtel/FluxNews` GitHub repository:

**Settings → Environments → `fdroid-submit` → Environment secrets →
`FDROID_GITLAB_TOKEN`**

The owner rotated the token and removed its repository-secret copy. Do not
reintroduce a duplicate repository secret or place this token in
`release-testing`; Android signing and GitLab submission have separate credential
boundaries. Future rotations must update the `fdroid-submit` secret, not a
repository secret. Never put token values in documentation, Git or logs.

The `fdroid-submit` environment is configured to:

- allow deployments only from branch `main`;
- require approval from `KevinCFechtel`;
- allow self-review for the solo-owner release process;
- disallow administrator bypass.

The `publish` job uses `environment: fdroid-submit` for both write modes and
injects the token only into the GitLab write step. It uses tooling from the
immutable dispatch SHA, reads GitLab objects as data without checking out
or running MR code, reparses the proposal against fresh upstream and branch
snapshots, and serializes writes for the app. Updates use a normal fast-forward
push with an exact remote-head check. The pre-push hook checks both the fork
head and the official upstream tip before sending the update. The token must be able to push to the
configured public fork and create a Merge Request to upstream via GitLab push
options. Android signing
credentials remain in `release-testing`. Token operation and GitLab write
permissions are unverified until an authorized submission.

## 6. iOS — App Store Connect / Transporter

The primary iOS distribution remains the App Store.

Current building blocks already exist:

- `apple/ios/Build/build-app.sh`;
- `apple/ios/Build/archive.sh`;
- `apple/ios/Build/export-appstore.sh`.

These should be normalized into the common release model.

The final iOS App Store release path should:

- build the production configuration;
- archive the app;
- validate the production bundle identifier;
- validate the Widget extension identifier;
- validate App Group entitlements;
- validate host/extension version equality;
- export an App Store Connect-compatible IPA;
- place it in a predictable `dist/` directory;
- clearly report that the IPA is ready for Transporter/manual App Store Connect
  upload.

Rename `export-appstore.sh` to a more accurate App Store-oriented name if the
implementation confirms that it is a general `app-store-connect` export rather
than TestFlight-specific behavior. Preserve compatibility temporarily if other
automation already calls the old name.

### iOS CI artifact builds

GitHub Actions may optionally create unsigned or appropriately signed release
artifacts for verification/download when credentials are available.

That is supplementary. The primary production-distribution workflow should
remain:

```text
local/canonical release script
→ signed Xcode archive
→ validated App Store Connect IPA
→ Transporter/App Store Connect
→ TestFlight/App Store release
```

CI should never require storing broad Apple developer credentials merely to
replace a reliable Transporter-based release process.

## 7. macOS — App Store Connect / Transporter

**Implementation/acceptance distinction (updated 17 October 2026):** PR #38
implemented host Sandbox entitlements and sandbox-local media storage, and
PR #53 added signed-development-build verification and safe local installation.
C3.1–C3.8 and the separate B1 signed runtime gate are **owner-accepted and
closed**. [Apple CI #167](https://github.com/KevinCFechtel/Flux/actions/runs/38934397341)
remains source/CI evidence rather than proof of each individual runtime checklist
item. See [MACOS_SANDBOX_ACCEPTANCE.md](../acceptance/macos/MACOS_SANDBOX_ACCEPTANCE.md) for the
accepted scope and evidence limits. Mac App Store provisioning, archive/export,
Transporter validation and review remain separate release-track work. The
Mac App Store archive/export scripts were subsequently implemented as part of
release work R; their existence is not evidence of real-owner signing/export
acceptance and does not reopen the B1 runtime sign-off.

The primary macOS distribution should likewise be the Mac App Store.

**Mac release prerequisite and approved decision:** The macOS app has **never been released**. Its host App Sandbox and signed-development runtime acceptance (B1) are implemented and owner-accepted. The existing Developer ID/notarization path is not a Mac App Store export. Mac App Store archive/export scripts now exist. Real-owner production provisioning, archive/export validation and Transporter acceptance remain open release-track work; they do not reopen B1. The developer explicitly accepts losing existing unsandboxed local development data: no database/download/Keychain migration, `container-migration.plist`, legacy-location fallback or compatibility layer is required. See the accepted B1 evidence and its limits in [MACOS_SANDBOX_ACCEPTANCE.md](../acceptance/macos/MACOS_SANDBOX_ACCEPTANCE.md).

The existing `apple/macos/Build/build-app.sh` builds and verifies a local app;
actual Mac App Store archive/export scripts are separately implemented in
`apple/macos/Build/archive.sh` and `export-appstore.sh` and called through
`Build/release.sh macos --target appstore`. The implemented scripts prepare
an artifact but have **not** passed final real-owner distribution acceptance.

The following are final Mac App Store distribution acceptance requirements,
not missing scripts or a claim that the existing export was accepted:

- use the production Xcode configuration;
- build/archive the host app and Widget extension;
- validate the already-implemented Sandbox, outbound network/user-selected-file permissions and host/widget App Group provisioning **in the final Mac App Store-signed artifact**;
- use the correct Mac App Store distribution signing/provisioning;
- apply explicit app/extension build and marketing versions;
- validate bundle identifiers and embedded extension metadata;
- export an App Store Connect-compatible artifact accepted by Transporter;
- place the final artifact in a predictable `dist/` directory;
- perform no upload unless explicitly requested.

The desired primary flow is:

```text
local/canonical release script
→ signed macOS archive
→ validated App Store Connect export
→ Transporter/App Store Connect
→ Mac App Store
```

As on iOS, GitHub Actions may optionally build release artifacts, but the App
Store remains the primary distribution channel.

## 8. Apple script convergence

iOS and macOS should share conventions even when their Xcode export mechanics
differ.

Align at least:

- positional/flag version inputs;
- `--help` output;
- output directory conventions;
- archive naming;
- release summaries;
- validation style;
- fail-fast handling;
- no-publish-by-default behavior.

Prefer shared shell helpers only for genuinely identical logic such as version
validation or common output formatting. Do not create a large cross-platform
shell abstraction that obscures Xcode target-specific signing or entitlement
requirements.

## 9. GitHub Actions strategy

Keep CI and distribution separate.

Existing canonical Android/Apple regression workflows remain the merge gate.

Add release-oriented workflows only where they provide value:

- Android F-Droid build/publish: required;
- Android Play release artifact: optional;
- iOS App Store artifact: optional;
- macOS App Store artifact: optional.

For Android, the release candidate / GitHub promotion workflow must
depend on a verified F-Droid recipe APK from the **same commit**, and create
the final tag/GitHub Release only after this gate passes. Google Play
preparation/submission remains optional and owner-controlled; it cannot
delay an otherwise approved GitHub/F-Droid release.

### Repository migration and release ownership (decision: 18 October 2026)

**The release system moves to FluxNews at cutover; it is not permanently
split across two repositories.** Distinguish the temporary development
repository from the permanent product/release repository:

| Stage | Code / routine CI | Release orchestration and GitHub Releases |
| --- | --- | --- |
| Before cutover | [`Flux`](https://github.com/KevinCFechtel/Flux): native implementation, scripts, focused CI and B2 feasibility testing | New release workflow is **not active**; no native tags, F-Droid submission or GitHub publication |
| Cutover | Import native sources into existing [`FluxNews`](https://github.com/KevinCFechtel/FluxNews), archive prior Flutter tree in `legacy/`, replace legacy workflows with new workflows | **No release** as a side effect of import |
| After cutover | `FluxNews`: further code changes, PRs and routine CI | **Exclusively `FluxNews`**: release dispatch, candidate validation, platform/F-Droid gates, final tags and public GitHub Releases |

The `Flux` repository may remain online, but **must not be a permanent
release controller or publish releases into FluxNews**. The existing
`FluxNews` repository identity, stars, issues/comments, discussions,
historical Flutter releases/tags and their Git history remain intact. Do
not overwrite or force-replace the existing Git history.

**The import commit is not the release commit**

1. Import the native source tree and scripts from `Flux` into a reviewable
   branch/commit in `FluxNews`. Move the previous Flutter implementation
   into `legacy/`, preserving historical releases and Git tags. Record
   the `Flux` source SHA and `FluxNews` import SHA for traceability.
2. At the same cutover, **replace** the legacy GitHub Actions workflows in
   `FluxNews` with the new normal CI and release workflow definitions.
   Retire the Flutter `.github/workflows/build-and-release.yml`
   (`on.push.tags: v*`) and its `submit-fdroid-signatures.yml`
   chain before any native tag is pushed. Merely moving those files into
   `legacy/` does not make the old trigger safe. The replacements must
   not create a tag/release, run unnecessary duplicate jobs, or submit an
   official F-Droid update during migration.
3. After the import, **continue normal development in `FluxNews`**. Any
   number of subsequent commits are expected for bugs, tests, workflows,
   translations and release preparation. No release tag or full release
   gate is required for the initial import or every ordinary later commit.
4. Only when the owner requests a release, run the `workflow_dispatch`
   orchestrator **in FluxNews** with scope (`android`, `ios`, `macos`,
   `all`), its committed platform versions and the **final immutable
   FluxNews release-candidate SHA**. A preceding `Flux` or import SHA
   is *not* the release source. The native tree may have changed since
   import; do not require it to match the original Flux snapshot.
5. Run all mandatory selected gates against **that final FluxNews SHA**.
   For Android this includes the F-Droid recipe/source-APK verification.
   If the SHA changes during later fixes or merges, the final candidate
   requires new mandatory gate results. Only on success may `FluxNews`
   create its own immutable platform/common tags and **one** corresponding
   GitHub Release. The import step itself never authorizes publication.
6. The new release workflow in `FluxNews` needs only appropriately
   scoped permissions within **that repository** (for example,
   `contents: write` on the promotion job), not an external GitHub App
   token for cross-repository release publishing. Keep signing credentials
   restricted and never expose them to PR/test jobs.

**F-Droid and compatibility at cutover:** The current experimental B2
metadata still points its `Repo` field to `Flux.git`. Adapt the native
build recipe to the final `FluxNews` source and actual future release SHA
while keeping all historical Flutter recipes, release tag/commit
resolvability, historical APK signing fingerprints and signed-upgrade
requirements intact. `FluxNews` must remain the official update source
after cutover. No official F-Droid submission is authorized by migration
or by a passing F-Droid CI source-build gate.

**Distribution remains separately controlled:** Google Play publication
and iOS/macOS uploads through Transporter/App Store Connect are manual;
they need not align with the GitHub/F-Droid release cadence. The
architecture can be developed and validated in Flux before migration,
but **every active production release workflow and its execution belong
to FluxNews after migration**. This is a documented target, not a claim
that cutover, release automation or native publication has occurred.

### Hybrid platform tags and selective CI gates (decision: 18 October 2026)

> **Pre-cutover implementation under validation (19 October 2026).** PR #81
> implements this contract in **Flux** so the release workflow can be exercised
> before repository cutover. GitHub Releases created in Flux are explicitly
> allowed for this validation. This does not change eventual FluxNews release
> ownership and does not authorize Store publication or official F-Droid submission.

After the cutover, FluxNews owns development, CI, release orchestration
and all GitHub Releases; Flux is not a release controller. The release
cycles for Android, iOS/iPadOS and macOS remain independent.
A manual release-candidate workflow in FluxNews (proposed
`workflow_dispatch`) takes `scope` (`android`, `ios`, `macos`, or
`all`), `versionName`, the **full immutable Git commit SHA**, and the
applicable platform build/version codes. Resolve these inputs up front;
never silently test the current tip of `main` instead.

| Scope | Required checks before any final tag | Final tags | GitHub Release |
| --- | --- | --- | --- |
| `android` | Android + Rust + **mandatory F-Droid source build, scanner, APK verification** | `android/vX.Y.Z` | One Android entry |
| `ios` | iOS + Rust | `ios/vX.Y.Z` | One iOS entry |
| `macos` | macOS + Rust (including relevant Sandbox/signing checks) | `macos/vX.Y.Z` | One macOS entry |
| `all` | Android + F-Droid + iOS + macOS + **Rust once** | `android/vX.Y.Z`, `ios/vX.Y.Z`, `macos/vX.Y.Z`, `vX.Y.Z` | **One combined entry** |

An Android-only build revision reuses the visible `versionName`. Commit a
higher Android `BUILD_NUMBER` and dispatch **FluxNews scoped release** with
`scope: android`, the existing `version_name`, `android_revision: true` and
the full candidate `source_sha` from `main`. Preflight checks that the
candidate descends from the base Android tag and that its `versionCode`
exceeds the base and any previous revision of that version. It derives the
new immutable tag `android/vX.Y.Z-build.<versionCode>`. Run `mode: validate`
first; `mode: release` adds the protected signing and publication approvals
and requires signature replay against the independent F-Droid build. A
revision never reuses or deletes the existing release tag.

Each platform may have a different public version and release date. A
combined `vX.Y.Z` release is allowed **only if all three platforms have
exactly the same approved marketing version and tested commit SHA**. Its
three platform tags and the combined tag all point to that SHA. Only
`vX.Y.Z` gets a GitHub Release entry; the additional platform tags are
provenance markers, not three more release pages. If versions or source
commits differ, publish individually. Two-platform releases remain separate
unless grouping is explicitly designed later.

**Mandatory sequence:**

1. Select the scope/version/immutable source SHA and draft platform-specific
   notes. **No final release tag and no public GitHub Release exist yet.**
2. Reuse the existing Android/iOS/macOS build/test scripts via separate
   callable gates (`workflow_call` or equivalent). Run only selected
   platforms and the Rust workspace regression tests **once per candidate**;
   do not cascade full workflows or duplicate native compilation.
3. For an `android` or `all` candidate, the F-Droid recipe lint/scanner
   and real source-built APK identity/version/ABI checks are **blocking before
   any GitHub release**. The CI APK is unsigned test evidence, not an
   installable end-user release. Signing/update compatibility (B2) must be
   approved separately before any official F-Droid submission.
4. If any mandatory check is missing, skipped, inconclusive or failed, stop
   without final tags, GitHub release, store upload or F-Droid submission.
   Correct on a branch, then rerun all required gates for the **new** SHA.
5. After every mandatory gate passes at the **same SHA**, a dedicated,
   minimally permissioned promotion job verifies that tags and release names
   do not already conflict; only then create the intended immutable tag(s)
   and **exactly one** GitHub Release with the right notes and assets.
   Never silently move an existing public tag. Partial promotion must be
   detected and recovered explicitly.
6. Apple Store exports/uploads and Google Play uploads/publication remain
   owner-controlled, independent of GitHub release timing. F-Droid submission
   is a separate explicitly authorized action; no official F-Droid release
   or submission is permitted until B2 publication acceptance and owner
   approval.

**GitHub Release presentation and downloads:**

- Clearly name the covered platform(s). A combined release has separate
  Android, iOS/iPadOS and macOS sections of release notes.
- Android may attach only a correctly **signed and verified** distributable
  APK, never the unsigned F-Droid CI test output.
- iOS/iPadOS has release notes and an App Store link, not a generic IPA
  download. macOS has notes and a Mac App Store link; an optional ZIP
  must first pass Developer ID signing, notarization and update-path review.
- GitHub's `Latest` is repository-wide, not per platform. Maintain a
  separate per-platform latest-version overview (e.g. in README).

**CI invocation and cost controls:**

- Existing PR/path-filtered Android/Apple/Rust checks remain in place for
  development. The manual candidate orchestrator reuses them selectively;
  docs-only changes must not start expensive F-Droid or Apple builds.
- Tags are created *after* the gates. Tag-push events may trigger only
  post-promotion bookkeeping, **not** the blocking checks. Multiple tags
  on a common commit must not cause repeated CI or extra Releases; do not
  depend on separate push events being emitted for every tag.
- Use candidate-scoped concurrency and cancellation, with artifacts tied to
  commit SHA/scope/version. Do not launch duplicate Rust or F-Droid builds.
  Only the final publisher needs `contents: write`; ordinary checks
  remain read-only and hold no store publishing credentials.

**Implementation validation status (19 October 2026):** PR #81 provides the
manual scoped orchestrator, full-SHA/version preflight, selective platform gates,
the mandatory Android F-Droid source-build path, developer signing verification,
multi-tag/single-release promotion, and cheap workflow/contract validation.
It remains unaccepted until those checks are green and controlled `validate`
and `release` dispatches have been exercised from `main`. Official F-Droid
submission and the FluxNews cutover remain separate later steps.

Release workflows should generally be manual or release/tag-driven and should:

- call the same canonical scripts used locally;
- surface artifacts for inspection when appropriate;
- use environment/secret protection for signing credentials;
- never publish from arbitrary pull requests;
- never silently derive a production signing identity from development config.

## 10. Historical R implementation order (completed work and pending gates)

The numbered steps below preserve the original release-scripting plan as
**historical implementation sequence**, not a list of scripts or migration
features still missing. The shared CLI, Android build preparation, F-Droid
candidate workflow, iOS and macOS archive/export scripts, and release
orchestration are implemented. The remaining candidate-specific checks and
real-owner store signing/export/Transporter acceptance are tracked in the
respective current operational sections; no accepted platform migration or
sandbox phase is reopened.

The original plan listed:

1. **Define common version/CLI conventions.**
   Document exact argument names and artifact paths before changing platform
   scripts.

2. **Normalize Android Play preparation.**
   Wrap the existing production AAB flow without changing its signing model.

3. **Validate F-Droid build/scanner feasibility, then implement native preparation.**
   Complete the applicable FD-IDs in `FDROID_OPEN_GATES.md` first. Port only the still-
   required metadata/signing/reproducibility behavior from the old Flutter repository.

4. **Add Android F-Droid build/publish GitHub Action.**
   Make it call the canonical scripts and validate update compatibility before
   retiring old Flutter distribution automation.

5. **Normalize iOS archive/export.**
   Convert the existing archive + App Store Connect export path to the shared
   release interface and rename TestFlight-specific naming where appropriate.

6. **Enable and validate the macOS sandbox, then add macOS archive/export.**
   B1 is owner-accepted; use `../acceptance/macos/MACOS_SANDBOX_ACCEPTANCE.md` as the evidence record, with fresh developer
   data (no migration), and only then create the missing App Store Connect/
   Transporter path with proper Mac App Store signing and entitlement validation.

7. **Optionally add Apple release-artifact workflows.**
   Only after local scripts are authoritative and stable.

8. **Final release smoke/documentation pass.**
   Verify `--help`, versioning, paths, signing failure modes and produced
   artifacts for all four targets: Play, F-Droid, iOS App Store and macOS App
   Store.

## 11. Historical definition of done and remaining release acceptance

This checklist records the original scope and acceptance intent of the
release-scripting follow-up. Many implementation deliverables already exist;
remaining release candidate, F-Droid upgrade and real-owner store validation
must be evaluated separately in their owning sections. Do not interpret each
item below as an unimplemented feature or a reason to restart completed work.

The original success criteria were:

- one documented top-level interface can prepare each supported distribution
  target;
- Android Play AAB preparation is deterministic and versioned;
- the manual release entry point selects `android`, `ios`, `macos` or `all` gates by immutable candidate SHA, running shared Rust checks only once;
- platform tags produce their independent release pages, while all-platform releases create a common tag and exactly one combined GitHub Release;
- migration imports the native app into the existing `FluxNews` repository without publishing, replaces the old Flutter workflows, preserves historic tags/community history, and allows further development commits before selecting the final release SHA;
- after migration `FluxNews` alone hosts the CI, release orchestration and final GitHub Releases; `Flux` has no permanent release-publishing role;
- every Android GitHub Release is blocked until the F-Droid metadata/scanner/real-APK build and shared mandatory checks pass for the exact candidate SHA;
- a failed release candidate cannot create a final tag or GitHub Release, and fixes are retested at a new SHA;
- the F-Droid-style source build and scanner feasibility checks pass before publishing is automated;
- Android has a native F-Droid build/publish workflow in this repository;
- F-Droid update compatibility over the existing Flutter-distributed app is
  validated;
- iOS can produce a validated production App Store Connect IPA for Transporter;
- the previously unreleased macOS app passes a fresh-install sandbox acceptance without migrating local development data;
- macOS can produce a validated Mac App Store Connect artifact for Transporter;
- Apple host apps and extensions are version/signing/entitlement checked;
- optional CI artifact jobs delegate to the same local scripts;
- no production release path publishes implicitly;
- the primary Apple release path remains App Store Connect/Transporter;
- replacement/product implementation remains untouched.

## 12. Non-goals

This follow-up does not:

- change application functionality;
- reopen migration logic;
- change Core/UniFFI architecture;
- replace Play/App Store/F-Droid with GitHub Releases;
- require fully automatic store publication;
- move production secrets into the repository;
- make CI-produced artifacts the authoritative release source when the canonical
  local script produced and validated the final signed store artifact.

## R2 macOS App Store export implementation (17 October 2026)

`bash Build/release.sh macos --target appstore --version-code N --version-name V` invokes `apple/macos/Build/archive.sh` and `export-appstore.sh`. The archive uses the Release configuration, explicit host/widget version settings and automatic provisioning; `verify-sandbox.sh ... archive` validates the archived host/widget bundle IDs, version parity, Sandbox and App Group entitlements, signatures and archive team. The archive verification mode does **not** assert Apple Distribution signing authority. Export invokes Xcode's App Store Connect export method, first re-checks the archive in `archive` mode, then requires a non-empty `.pkg` in `dist/macos/appstore/`. Neither script uploads anything. Actual exported-artifact distribution signing/provisioning and Transporter compatibility remain subject to the owner's real-Mac release acceptance.

**Not yet accepted:** This flow has not been exercised with the owner's Apple Distribution certificates/profiles or Transporter. Xcode/macOS export compatibility, provisioning, App Group and embedded Rust library signing must be validated on the owner's Mac before calling R2 complete. Store signing credentials must remain outside Git.

## R1 version argument parity

The central `Build/release.sh` accepts `--version-code` and `--version-name` for normal and store builds on Android, iOS and macOS. For Apple, `--version-code` maps to `CFBundleVersion` / `CURRENT_PROJECT_VERSION` and `--version-name` to `CFBundleShortVersionString` / `MARKETING_VERSION`. Normal builds may omit both and use the project values; store release targets require both. The macOS direct build script accepts `--build-number N --version-name V` and passes both to Xcode, affecting app and widget targets. The iOS direct build and archive scripts already support equivalent version inputs; export scripts inherit the archived version. This is a CLI contract change, not a claim of device/store acceptance.

## macOS local installation default

`apple/macos/Build/install-local.sh` now defaults to strict `developer-id` verification, requiring a Developer ID Application signed host, widget and embedded Rust library with matching team, Sandbox and App Group entitlements. By default, the newest Developer ID ZIP in `dist/macos/developer-id/` is extracted and installed. Set `SOURCE_APP=/path/to/FluxNews.app` to select an unpackaged app explicitly. For deliberate development-only installs, `INSTALL_MODE=development` opts into the prior Apple Development/provisioning verification. Note that the ordinary `macos` build and App Store archive do **not** produce a Developer ID signed app: use `apple/macos/Build/release-developer-id.sh` (Developer ID signing/notarization pipeline) before the default local installation. The Developer ID release pipeline still has its own environment/signing prerequisites.

## R cleanup: distribution entry points

The former iOS `export-testflight.sh` has been replaced by `apple/ios/Build/export-appstore.sh`; the former macOS `release.sh` is now `apple/macos/Build/release-developer-id.sh`. Both former files have been deleted. The central `Build/release.sh` delegates to these named distribution scripts; for a notarized Developer ID ZIP run `bash Build/release.sh macos --target developer-id [--version-code N --version-name V]`. The Developer ID script accepts explicit version overrides, and its output is `dist/macos/developer-id/`; the newest notarized ZIP in `dist/macos/developer-id/` is the default source for `install-local.sh`. App Store and Developer ID are distinct signing/distribution channels. External automation using the old paths must be updated.

The cleanup is not a claim of release acceptance: validate CI and run the Apple signing/notarization/export workflows on the owner's Mac before merging.

## macOS distribution artifact layout

The macOS unpackaged app and both distribution artifacts live under `dist/macos/`:

- `dist/macos/FluxNews.app`: unpackaged app from macOS build; the Developer ID release signs and notarizes this app.

- `dist/macos/appstore/*.pkg`: Mac App Store Connect package for Transporter (unchanged).
- `dist/macos/developer-id/FluxNews-<version>-macos-<architecture>.zip`: notarized Developer ID ZIP (moved from `dist/release/`).

By default `install-local.sh` extracts the newest Developer ID ZIP from `dist/macos/developer-id/` and installs its verified app; `SOURCE_APP` can still select an unpackaged app explicitly; existing ZIP files in the legacy `dist/release/` directory and the former `dist/FluxNews.app` are not automatically moved or removed. Re-run the Developer ID release to create an artifact in the new directory.


## 13. Current release-readiness ownership

This section is the active owner for cross-platform release-readiness work that
was previously duplicated in the completed repository-migration record.

Before the first native 3.0.0 publication:

- **iOS:** validate the production TestFlight/App Store archive/export path and
  resulting App Store Connect/Transporter artifact with the owner's signing and
  provisioning setup.
- **macOS:** validate production Mac App Store provisioning, archive/export,
  App Group/embedded-library signing and Transporter behavior. The previously
  accepted B1 Sandbox/App Group runtime gate is not reopened by this work.
- **Release/tag ordering:** final release tags, including the first native
  Android tag `android/v3.0.0`, are created **only by the manually triggered
  release workflow** in `mode=release`, after all mandatory checks pass for
  the explicitly selected source SHA. `mode=validate` creates no tags or
  GitHub Releases. The owner must not create final release tags manually.
- **Publication review:** review root `README.md`, `PRIVACY.md`, store
  metadata and screenshots against actual native 3.0.0 behavior before
  publication.
- **F-Droid:** all remaining F-Droid acceptance and publication conditions are
  owned only by [`FDROID_OPEN_GATES.md`](FDROID_OPEN_GATES.md); do not mirror
  them here as an independent checklist.
- **Dependencies/security:** current update and RustSec work is owned only by
  [`DEPENDENCY_MAINTENANCE.md`](DEPENDENCY_MAINTENANCE.md).
- **Saved Media bootstrap compatibility:** the retained historical bootstrap URL
  is owned by
  [`SAVED_MEDIA_BOOTSTRAP_COMPATIBILITY.md`](SAVED_MEDIA_BOOTSTRAP_COMPATIBILITY.md).

No tag, GitHub Release, store upload or F-Droid submission is authorized by
documentation completion alone.
