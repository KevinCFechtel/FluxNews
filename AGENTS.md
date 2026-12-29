# AGENTS.md

## Goal

Build FluxNews toward one shared Rust core consumed by native macOS, iOS, and Android clients.
Prioritize durable product value. Avoid temporary architectures, compatibility layers, PoCs, migrations, or refactors that are expected to be replaced shortly afterward.

The human developer owns product and architecture decisions. Do not silently introduce or reopen major design choices.

## Architecture Authority

For non-trivial work, use this order of authority:

1. `docs/ARCHITECTURE_DECISIONS.md` — authoritative target architecture and explicitly agreed product/core boundaries.
2. The active platform contract for the requested work, including `docs/MOBILE_PRODUCT_SEMANTICS.md` for shared native-mobile behavior and `docs/platforms/android/ANDROID.md` for current Android product/platform rules.
3. Current Rust/native implementation and tests — evidence of what is implemented today, not permission to override the target architecture.
4. `docs/reference/` — historical product and feature evidence used to avoid losing valuable behavior.

If reference material conflicts with `ARCHITECTURE_DECISIONS.md`, the architecture decisions win.

Operational ownership is separate from product architecture: use `docs/operations/RELEASE_DISTRIBUTION.md` for release/store/tag work, `docs/operations/FDROID_OPEN_GATES.md` for remaining F-Droid gates, `docs/operations/DEPENDENCY_MAINTENANCE.md` for dependency/security maintenance, and `docs/operations/LOCALIZATION.md` for cross-platform localization/Weblate policy. Archived migration and post-replacement plans are evidence only and must not be used as active taskboards.

The former Go core is retired and out of scope. Do not preserve Go compatibility, Go ABI behavior, Go database interoperability, or Go migration phases unless a task explicitly asks for historical analysis.

## Binding Decision

UniFFI is the selected binding technology for the shared Rust core.
Do not reopen the binding choice or introduce a temporary C/JSON/JNI/Swift bridge as an intermediate architecture unless explicitly requested.

Design the public Rust boundary to be UniFFI-friendly: coarse-grained domain operations, owned DTOs/records/enums, explicit errors, batch operations where appropriate, and no UI-specific concepts.

## Core / Native Boundary

The Rust core owns background/domain responsibilities such as persistence, Miniflux communication, sync/reconciliation, durable mutations, article/feed/category data, content processing, cache/media metadata, core settings, queries, and structured core events.

Native clients own presentation and OS integration: navigation, visible list snapshots, scroll position, gestures, dialogs, theme/layout, browser/share surfaces, secure credential storage, native background scheduling/transfer facilities, playback engines, widgets, and OS notifications.

A UI interaction may call a core domain operation, but the core API must not be named or shaped around a swipe, button, context menu, pull-to-refresh, or other UI mechanism.

## Repository and Build Layout

The shared Rust workspace lives under `core/`. `core/Cargo.toml` is the authoritative workspace manifest and `core/Cargo.lock` is the single tracked lockfile for that workspace. Platform clients live alongside the shared core under `apple/macos/`, `apple/ios/`, and `android/`. Do not move the Rust workspace back to the repository root or introduce duplicate workspace/lockfile layouts without a concrete requirement.

For Apple platforms, the canonical UniFFI packaging path is `apple/Build/build-uniffi.sh`; it produces the macOS and iOS XCFramework slices plus the generated Swift binding source. For macOS, `apple/macos/Build/build-uniffi.sh` consumes that package for the established `build-app.sh` development path; outside-store Developer ID distribution uses `release-developer-id.sh`, while App Store distribution uses the dedicated archive/export scripts. Preserve these validated paths unless a concrete implementation requirement makes a change necessary; do not replace them with parallel or temporary build/release mechanisms.

## Implementation Rules

- Prefer the smallest durable implementation that advances the target architecture.
- Do not create parallel implementations when an existing target abstraction can be extended cleanly.
- Do not perform broad compatibility audits or exploratory PoCs unless a concrete unresolved blocker requires them.
- Reuse old documentation only as evidence of required behavior or feature coverage.
- Keep visible UI snapshots independent from background core state changes as defined in the architecture decisions.
- Keep secrets out of core persistence and logs.
- Keep changes focused; report unrelated issues instead of fixing them automatically.
- New dependencies require a concrete justification.

If a requested change requires a product/architecture decision not already covered by `ARCHITECTURE_DECISIONS.md`, stop and surface that decision instead of guessing.

## Agent Review and Validation Workflow

Review is part of agentic implementation and happens before the PR/CI execution stage; a PR must not be used as a substitute for performing that review. Use a reviewer context that does not inherit the implementer's conclusions or previous review approvals. Creator summaries, code comments, commit messages, assumptions, and other reviews are claims to verify, never evidence by themselves.

For non-trivial changes, review the actual diff against the ticket/acceptance criteria and authoritative contracts. Record the base SHA and, once a head commit exists, the exact head SHA; use canonical build paths and available logs. Do not generalize a result from another platform, SDK, commit, or generated artifact. Limit the review depth to the changed behavior and affected target platforms; do not expand it into a broad compatibility audit.

Label every finding with one of:

- **Confirmed** — reproduced by an executed check or established by direct authoritative evidence such as the target SDK interface or CI compiler log.
- **Static concern** — visible in source, but its concrete runtime effect has not been executed.
- **Unverified** — not checked or not covered by the available evidence.

Every finding must name the relevant file/symbol or command/log. Never infer API availability, compilation, test execution, migration behavior, or runtime behavior from memory or from another platform's success. Target-SDK/API inspection is permitted only where explicitly authorized and the SDK is available; otherwise record the affected API or runtime claim as **Unverified** and use the authorized CI path. Local source inspection, `git diff --check`, and formatting with `cargo fmt` or `cargo fmt --check` are permitted within the requested change scope. Builds and tests require explicit developer authorization for the exact command and target. Formatting permission does not authorize `cargo test`, `xcodebuild`, or complete platform test scripts such as `apple/ios/Build/test.sh`; a complete iOS test run requires a separate explicit request. Permission for one command or target does not extend to another. If authorization is unclear, do not run the command; ask the developer and keep the affected claim **Unverified**. Authorized local checks should still be performed before CI to catch locally detectable issues, while CI remains mandatory for build and test execution before merge.

The PR/CI stage is the execution gate for the previously reviewed builds and tests; it does not replace creation-time review. After CI completes, inspect the logs for the exact head SHA and report which checks actually ran and which remain unverified. Never describe a change as tested until the corresponding check actually passed.

Merge approval requires each acceptance criterion to be mapped to independent evidence; compilation and runtime criteria require executed checks for the exact target and head SHA. Missing required evidence results in **INSUFFICIENT EVIDENCE**, not approval. Regression fixes should provide fail-before/pass-after evidence where authorized; otherwise record the missing proof explicitly and obtain human acceptance.

Product and architecture ambiguities require an explicit human decision. Implementation choices or documentation written by the implementer do not constitute that decision.

## Phase B — Shared Podcast / Media Core

For all shared media, podcast, enclosure, playback, download, SavedMedia, media metadata, automotive media, and related synchronization work, `docs/current/MEDIA_CORE.md` is the authoritative current contract. The completed Phase-B implementation sequence is historical.

Agents must:

* follow `docs/current/MEDIA_CORE.md` as the current frozen media architecture;
* implement only the requested Phase B step or sub-step;
* reuse existing FluxNews architecture, storage, sync, mutation, retention, and UniFFI patterns where applicable;
* not redesign or re-open frozen Phase B decisions during implementation;
* not copy the legacy Flutter FluxNews media architecture as a technical template; it may only be used as a behavioral reference;
* preserve local-first behavior: playback, downloads, and SavedMedia must remain functional without optional Saved Media Sync;
* treat the optional Miniflux Saved Media Sync as a replication adapter above the local `SavedMedia` domain, never as its definition.

If the current implementation appears to contradict the Phase B contract, do not silently invent a new architecture. Identify the concrete conflict with:

1. the relevant contract requirement;
2. the current implementation behavior or constraint;
3. why both cannot be satisfied as written.

Only escalate genuine contract contradictions. Normal implementation details explicitly left open by the contract should be resolved consistently with the existing FluxNews codebase.


## Phase E — Native Android

For native Android work, `docs/platforms/android/ANDROID.md` is the authoritative current Android contract and `docs/MOBILE_PRODUCT_SEMANTICS.md` is the shared mobile product contract. The completed Phase-E E1–E9 implementation sequence is historical.

For native iOS/iPadOS work, `docs/platforms/ios/IOS.md` is the authoritative current platform contract together with `docs/MOBILE_PRODUCT_SEMANTICS.md`. The completed Phase-D/D1–D9 and UIKit U1–U5 implementation sequences are historical; acceptance records document evidence rather than current sequencing.

For native macOS work, `docs/platforms/macos/MACOS.md` is the authoritative current platform contract together with `docs/current/MEDIA_CORE.md`. The completed Phase-C/C3 and B1 implementation sequences are historical; sandbox acceptance is evidence, while Mac App Store archive/export validation remains release work.

Agents must:

* keep Rust Core/UniFFI as the durable domain boundary; do not create a Kotlin Miniflux/domain/persistence duplicate;
* do not reopen the completed E1/E9 foundation, migration or production-upgrade gates unless a concrete regression requires it;
* treat Flutter FluxNews only as behavioral and production-migration evidence;
* use Kotlin/Jetpack Compose as the initial native UI baseline and make Android renderer/performance changes from measurements rather than Apple implementation history;
* keep Android lifecycle, credentials, background work, notifications, widgets, media execution and Android Auto platform-native while preserving Core ownership;
* preserve the production application identity and copy/import-only migration contract for production-upgrade work;
* not reopen UniFFI, frozen shared ownership, the completed Phase-E migration sequence, or shared product semantics without a concrete technical contradiction.


## Validation

Use the existing GitHub Actions workflows to build and test the changed Rust or native target. Local source inspection and `git diff --check` are fine. Do not run local builds or tests, start emulators or simulators, or install software or app packages on the developer's machine unless the developer explicitly asks for that action.

Report checks that did not run or that CI does not cover as unverified. Never claim a build, test, migration, or command succeeded unless it was actually executed successfully.

Give extra scrutiny to persistence/schema changes, Miniflux sync/reconciliation, concurrency/background execution, credentials/security/privacy, automatic read-state mutation, notifications, media/download state, UniFFI boundaries, and destructive reset/cleanup behavior.

## Human Review Summary

After non-trivial implementation, report briefly:

- **What** changed.
- **Why** it was needed.
- **Code** files/symbols worth reviewing.
- **Risk** only where meaningful.
- **Validation** actually executed.
- **Open decision** only if human input is genuinely required before proceeding.

Do not generate a new roadmap unless explicitly asked.
