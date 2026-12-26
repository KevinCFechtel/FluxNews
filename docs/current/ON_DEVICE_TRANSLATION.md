# On-Device Article Translation (Draft ADR)

> **Status: DRAFT — proposed addition to `docs/ARCHITECTURE_DECISIONS.md`.
> Not agreed until reviewed and merged by the human owner.**
> Ziel-Datei im Repo: `docs/current/ON_DEVICE_TRANSLATION.md`, Branch `docs/adr-on-device-translation`.

## Context

FluxNews should offer on-device translation of article content: teaser text
in lists and full text in the Reader view, without sending text to external
servers, consistent with the app's privacy-first positioning. The feature
must work across all distribution channels, including F-Droid, which forbids
bundled proprietary libraries (ML Kit, Play Services) in builds published
through its repository.

Key platform asymmetry:

- **Apple** provides first-party system translation APIs (Translation
  framework, iOS 18+; Foundation Models framework, iOS 26+). Calling them adds
  no engine, no model downloads, and no proprietary dependency to the app.
- **Android** has no free, OS-level translation API equivalent. ML Kit
  on-device translation is a proprietary SDK linked into the APK and requires
  Play Services; F-Droid will not build an app bundling it. The system
  `TranslationManager`/translation-service surface (Android 12+) delegates to
  a separately installed translator provider app and is FOSS-compatible.

Product requirements agreed by the owner:

- Teaser text in article lists is shown translated. List scrolling must stay
  performant: no engine calls on the scroll path; translated teasers are
  precomputed in the background during/after sync and read from a cache.
- Reader full text is translated on open; a short loading state while the
  translation runs is acceptable UX.
- Translation runs as a non-blocking background step during/after sync; it
  must never gate or delay sync completion.
- Both Android flavors (`play` with ML Kit, `foss` FOSS-only) ship the
  feature from v1.
- Android: feature targets API 31+ (Android 12); on older devices the
  feature is hidden (older hardware is also less suited for fast on-device
  inference). The AIDL companion path would technically work below API 31,
  but the feature gate simplifies testing and matches the newer
  implementation preference.

## Decision

### D1. Translation results are durable core data, not ephemeral presentation

Because list teasers must be translated with scroll-path performance, the
translated teaser (and Reader full text, once produced) is persisted in the
Rust core as cached translation data, keyed by:

`(article_id, target_language, content_version)`

`content_version` is derived from the article's content (hash of teaser /
body as provided by Miniflux at sync time). When sync reconciliation
changes article content, the cached translation is invalidated and re-enqueued.
The cache is explicitly a derived cache: it can be dropped wholesale (clear
storage) with no data loss, and it never replaces the original text.

### D2. Core owns translation state and job queue; native owns engines

This follows the existing responsibility boundary (core: durable data,
sync, events; native: engines, OS integration):

- **Rust core owns**: the translation cache store; per-article translation
  job state (`pending / in-progress / ready / failed / unsupported`); the
  enqueue step during/after sync reconciliation; structured events when job
  state or cache entries change; the user's target-language and
  translation-enabled settings; queries for translated teaser/full text.
- **Native clients own**: the translation engine (ML Kit / Apple Translation
  / companion AIDL); the background worker that drains the core's job queue
  (WorkManager on Android, BGTaskScheduler on Apple platforms); engine
  availability detection and capability reporting back to the core.

The core API expresses domain intent: `enqueue_translations`,
`pending_translation_jobs`, `report_translation_result(article_id, lang,
content_version, text)`, `translated_teaser(article_id)`. It knows nothing
about which engine produced a translation.

### D3. Sync integration: non-blocking post-reconcile step

After sync reconciliation completes, the core enqueues translation jobs for
new or content-changed articles. Enqueuing is part of the sync epilogue but
never blocks sync completion or its events. A background native worker
drains the queue at its own pace (battery/network state permitting;
translation itself is offline, but pacing protects CPU). Jobs are
idempotent and re-drainable after app restart or engine changes.

### D4. Presentation flow

- **List (teaser)**: the list reads the translated teaser from the core
  cache in the same query path as the original. If a job is pending, the
  list shows the original teaser (optionally with a subtle
  "translating" affordance) and updates when the core emits the
  translation-ready event, following the existing "events inform, UI
  re-queries" rule. No engine work happens on the scroll path.
- **Reader (full text)**: on open, the client requests the article; if a
  cached full-text translation exists it is shown immediately; otherwise the
  Reader shows the original with a translation progress state, triggers the
  translation (which enqueues/prioritizes the job on the native side), and
  swaps in the result when ready.
- Translation display is a presentation toggle the user can switch per view;
  original text always remains available.

### D5. Engines per platform (no bundled AI in FluxNews itself)

- **iOS / macOS**: system **Translation framework** as the default engine.
  Optionally **Foundation Models** (guided generation) on Apple Intelligence
  devices for higher-quality contextual translation. No bundled models,
  no third-party SDK.
- **Android `play` flavor**: **ML Kit on-device translation**
  (`com.google.mlkit:translate` + `language-id`). Feature hidden at runtime
  when Play Services are unavailable. Published via Play Store only.
- **Android `foss` flavor** (F-Droid): **no ML dependency.** Engine
  resolution order:
  1. Bind to the open-source companion app **Offline Translator**
     (`dev.davidv.translator`, Firefox/Marian models) via its public AIDL
     API, when installed.
  2. Fallback: delegate via `ACTION_PROCESS_TEXT` / share intent to any
     installed translation app.
  3. Fallback: guide the user to install a companion translator (F-Droid
     link); jobs remain pending, the feature degrades gracefully.
- On Android, the feature is gated at **API 31+** regardless of flavor.
- The app ships no translation models and no ML runtime on any platform.
  This is the same delegation philosophy as "open in installed app or
  browser" for full-article reading.

### D6. Language targeting and scope control (cost/battery)

- **Target language defaults to the system language** (`Locale` on Android,
  `Locale.preferredLanguages` on Apple). Translation is offered as:
  "translate foreign-language content into my language" or off. A single
  target-language override in settings covers multilingual edge cases
  (device language != preferred reading language, language learners,
  bilingual households). This matches the established browser pattern
  (Safari / Chrome / Firefox Translations: default UI language, optional
  picker).
- **Source-language detection is automatic and on-device**, from two
  combined sources: feed/article language metadata (`xml:lang` / feed
  language where available), and on-device text detection: Apple
  `NLLanguageRecognizer` (system API, no extra dependency), ML Kit
  language-id in the `play` flavor, companion auto-detection in the `foss`
  flavor.
- **Only articles whose detected source language differs from the target
  language are enqueued.** This is the primary cost control; it matches the
  browser pattern of prompting only for foreign-language content.
- **Per-feed setting remains, as opt-out** ("do not translate this feed"),
  as a manual override for unreliable detection, not as the primary
  gating mechanism.
- Reader full-text translation remains available on demand regardless.

### D7. Translation cache lifecycle

Translation cache entries are owned by their article: deleting an article
(including sync-driven cleanup) cascade-deletes its translations. "Clear
local data" clears the translation cache along with other derived caches.
The cache is never reconstructed from translations themselves, only
re-translated from the original text when jobs re-run.

## Android F-Droid compliance analysis

- The F-Droid Inclusion Policy rejects apps bundling proprietary binaries
  ("We cannot build apps using Google's proprietary Play Services"). ML Kit
  compiles into the APK, so it is only acceptable in a flavor F-Droid does
  not build.
- The `NonFreeDep` anti-feature covers dependence on separately installed
  non-free apps, not bundled proprietary code; it does not rescue an
  ML Kit-including F-Droid build.
- The `foss` flavor keeps the published F-Droid build fully FOSS. Delegation
  to a companion app is not flagged: the app remains fully functional
  without it, and the companion itself is FOSS and on F-Droid.

## Companion API contract (Offline Translator)

Verified against the upstream repository (DavidVentura/offline-translator):

- AIDL service: `dev.davidv.translator.ITranslationService`
  (manifest action, service `dev.davidv.translator.AidlTranslationService`,
  `exported="true"`).
- Interface (`ITranslationService.aidl`):

```java
interface ITranslationService {
    void translate(String textToTranslate, String fromLanguage,
                    String toLanguage, ITranslationCallback callback);
}
```

- Callback (`ITranslationCallback.aidl`):
  `onTranslationResult(String translatedText)` on success, error callback
  on failure (verify exact error method signature against the current AIDL
  at binding time).
- The AIDL files are dual-licensed **GPL-3.0-or-later OR MIT**, explicitly so
  independently licensed apps can bind to the service. FluxNews may vendor
  a copy of the AIDL files under MIT.
- Language codes: short codes ("en", "de"); source-language auto-detection
  is supported by the companion.
- The companion also implements the Android system translation service
  (TranslationManager surface, API 31+), which matches the Android 12+
  feature gate and can serve as a future, lower-integration path.
- Batch translation: the AIDL surface is per-call; the worker translates
  pending teasers in a loop with pacing, binding once per work session.

## Binding sketch (foss flavor)

```kotlin
interface TranslationEngine {            // native engine abstraction
    val available: Boolean
    suspend fun translate(text: String, from: String?, to: String): TranslatedText?
}

class CompanionAppTranslator(private val context: Context) : TranslationEngine {
    // 1. Intent("dev.davidv.translator.ITranslationService")
    //      .setPackage("dev.davidv.translator")
    // 2. bindService with auto-create; bridge AIDL callback via suspendCoroutine.
    // 3. Hold the binding for the duration of a WorkManager work session
    //    (bind once, drain many queued teasers, unbind on session end).
    // 4. Dead-object / versioning guard: catch RemoteException and
    //    DeadObjectException, mark engine unavailable, degrade to PROCESS_TEXT.
}
```

## Core API sketch (indicative)

```rust
// domain intent, no engine/UI concepts
enqueue_translations(&self, article_ids: Vec<ArticleId>, scope: TranslationScope);
// TranslationScope::Teaser | TranslationScope::FullText
pending_translation_jobs(&self, limit: u32) -> Vec<TranslationJob>;
report_translation_result(&self, job: JobId, result: TranslationResult);
// TranslationResult::Success { text } | Failure { reason } | Unsupported
translated_teaser(&self, article_id: ArticleId) -> Option<TranslatedText>;
translation_state(&self, article_id: ArticleId) -> TranslationState;
// events: TranslationJobStateChanged, TranslationReady
```

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| AIDL contract is a community API without stability guarantee | Vendor AIDL copy (MIT); feature-detect; degrade to PROCESS_TEXT fallback |
| Companion not installed | Fallback chain + install guidance; jobs stay pending, feature degrades gracefully |
| Sync enqueues too many jobs (new subscription with 500 articles) | Job pacing in worker; cap + priority (visible feed first); per-feed opt-out for teaser translation |
| Battery/CPU cost on low-end devices | API 31+ gate; worker pacing; per-feed opt-out; engine capability check |
| ML Kit flavor drift vs foss flavor | One `TranslationEngine` interface; per-flavor engine tests in CI |
| Article text length vs. engine limits | Chunk per-paragraph for Reader text with progress aggregation |
| Cache growth | Translation cache is derived data: size cap / LRU eviction / clear-on-demand in settings |
| Language detection quality | Start from feed/article language metadata; fall back to engine auto-detect |

## Consequences

- Translation becomes a core-domain feature (cache, job state, sync
  epilogue, events) plus a thin native engine layer. This is a larger
  surface than ephemeral Reader-only translation, but it is the only way
  to meet the translated-teaser performance requirement.
- FluxNews still ships no AI/ML runtime and no translation models on any
  platform.
- The F-Droid build offers the feature via FOSS companion apps; the Play
  build offers it inline via ML Kit. Both flavors ship from v1, isolated
  behind the `TranslationEngine` interface.
- Rust core gains a translation module: cache store, job queue, events,
  and a sync epilogue hook. UniFFI boundary stays coarse-grained and
  UI-agnostic.

## Resolved questions (owner decisions)

1. Scope: translated teasers in lists (precomputed, cached) + translated
   Reader full text with acceptable loading state; sync-epilogue translation
   step, non-blocking.
2. Both Android flavors ship the feature from v1.
3. Android feature gate: API 31+; feature hidden on older devices.
4. Target language: system language by default, single settings override;
   translation applies automatically only to foreign-language articles
   (on-device detection); per-feed opt-out as manual escape hatch.
5. Translation cache: cascade-deleted with the article; cleared with
   "clear local data".

## Open questions for the owner

None blocking the merge of this ADR. Follow-up decisions can be taken during
implementation (e.g., exact detection confidence threshold for enqueuing
translation jobs).
