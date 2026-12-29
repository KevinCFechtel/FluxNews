# Shared Native Mobile Product Semantics

> **Scope:** Product and behavior contract shared by future native iOS/iPadOS and Android clients.
>
> This document captures mobile semantics that must not be rediscovered independently per platform. It does **not** prescribe SwiftUI/UIKit, Jetpack Compose/Android View, lifecycle, gesture-recognizer, browser, scheduler, credential-store, or media-framework implementation details. Platform-native presentation remains preferred.

## 1. Architecture boundary

The Rust Core remains authoritative for domain models, Miniflux networking, SQLite persistence, sync/reconciliation, offline mutations, article/Reader processing, search, feed preferences, notification candidates, widget projections, media/listening/download domain state, playback progress, policies, and retention.

Native mobile clients own platform presentation and navigation, gestures, visible snapshots, lifecycle integration, credential storage, browser/share presentation, background execution, notification delivery, widgets, runtime media playback/transfers, automotive UI, and other OS integrations.

Do not create a parallel Swift/Kotlin Miniflux or durable domain layer around Core functionality.

Platform-specific networking integration must preserve the platform's native trust decisions. The Apple implementation uses platform trust through the Rust TLS integration. A native Android implementation must explicitly validate equivalent Android system/user trust behavior rather than copying the Apple mechanism or introducing a second Kotlin Miniflux client.

## 2. Account and local-state lifecycle

Account credentials and custom HTTP headers are stored in the platform-native credential facility and used to configure/validate the existing Core contract.

The following actions have distinct semantics:

- **Rebuild Local State:** preserve account credentials, global preferences, and compatible account/feed preferences while rebuilding reconstructable synchronized Core state.
- **Remove Account:** remove credentials, account-bound Core state, account/feed preferences, and account media while preserving global application/display preferences.

There is no general FluxNews Factory Reset product action.

Legacy Flutter migration is copy/import-only and must not become an ongoing dependency. After migration, the native client operates solely on native/Core-owned state.

## 3. Background Sync semantics

`Background Sync` is the single user-facing preference controlling ongoing non-manual automatic synchronization on native mobile clients.

When **off**:

- no scheduled background news sync;
- no automatic foreground/resume sync;
- manual sync remains available.

When **on**:

- the platform may schedule appropriate background refresh work;
- foreground/resume may perform a fallback/complementary sync when freshness policy says it is needed;
- do not start a duplicate sync when one is already running or a sufficiently recent background sync already succeeded.

The mandatory initial/bootstrap sync after account setup is independent of this preference.

There is no separate mobile `Sync on Start` preference.

The scheduling mechanism is platform-specific: for example BGTaskScheduler on Apple platforms and an appropriate Android scheduler/lifecycle mechanism on Android.

## 4. Navigation and list state

`BrowserScope`/the equivalent Core-backed scope selection is the source of truth for the selected All News, Starred, Category, or Feed scope. Platform UI must not create a second durable selected-feed/category truth.

Expansion state, drawer/sheet visibility, and similar presentation state remain platform-local.

`Unread Only` and article sort direction are persistent Article List presentation controls: the chosen read filter and sort direction are stored platform-locally and restored after an app restart. They apply globally across all scopes; the selected scope itself still follows the startup-scope preference and is not persisted as a second durable truth.

A semantic list reset caused by scope/filter/sort or another explicitly defined reset event returns the Article List to its natural starting position. The mechanism is platform-specific. iOS keeps the owned Timeline controller and moves its current UIKit table-based Timeline to the natural scroll edge so the system navigation chrome follows its normal Large Title behavior; Android must use its own native list/navigation semantics rather than copying that implementation.

Feed icons, including available normal/dark variants from Core, should be used by native clients rather than independently deriving another icon model.

Article-row accessory order is semantic and stable. Measured from the visual outer edge inward in a horizontal group, or from the top downward in a vertical rail, the order is: **Unread → Star → Comments → Audio**. Optional audio duration belongs to the Audio accessory and must not become an independent slot. Platform/layout variants may change the axis but not this semantic ordering.

The headphones accessory in the feed/source-name row indicates **Listening List
membership**, not mere audio availability. Show it only while the article is
in the Listening List, including Search results. Adding/removing membership
updates this status without replacing the visible article snapshot; the existing
audio slot stays reserved to keep geometry stable. Audio availability still
governs audio actions and the audio-duration icon in the publication row.

Native mobile clients provide the retained article presentation modes **Compact**, **Visual**, and **Visual Compact**. Across productive variants, feed/source metadata precedes the headline and the publication row follows the headline. The publication row uses either the localized absolute publication date/time or the configured localized relative age. When Miniflux reading time is available, it is shown inline with that publication value rather than becoming a separate row. Miniflux `reading_time` is persisted and projected through Core/UniFFI; native clients must not independently estimate it.

Visual Compact must retain its article title; adding publication or reading-time metadata must never collapse the headline. Article audio availability is consumed from a batched/article-level Core projection. Productive list rows must not perform per-row enclosure/media queries merely to populate the Audio accessory.

The reading-time/audio icon follows the publication value with normal spacing,
without an additional dot separator. Native formatting between date and time
remains unchanged.

Publisher article tags are inline in the publication row, including Search.
Date and reading time retain their normal width budget; topics use only the
remaining space and never add a row or increase its height. Show at most the first
topic name, truncating with an ellipsis after reserving the tag symbol and `+N`
for the other topics. Every style, including Visual Compact with or without an
image, uses the same order: neutral tag symbol, first name in a subtle box with
minimal horizontal and no vertical padding, then the remaining-topic `+N`.
The counter stays outside the box and is absent when the visible name is the only
topic. If no meaningfully readable name fits, show the tag symbol and `+N` for all
topics (including `+1` for one hidden topic); omit the visual group if
even that cannot fit. No wrapping, scrolling, smaller fonts, or fallback row.
All topics remain accessible even when visually omitted. Labels are not controls.
Whitespace/empty/duplicate display labels are normalized only in native
presentation; Core retains the complete metadata. No tags means no additional
spacing. This adds no editing, filtering, or setting.

On native iOS/iPadOS, standard Visual portrait additionally uses the accepted full-content-width 16:9 image and the publication row uses the current Apple iconography/layout described by the frozen UIKit Timeline contract. The removed reduced-width image/info-rail experiment is an iOS implementation history, not an Android requirement. Android should express the same content semantics using its native layout and image pipeline.

## 5. Article routing and Reader

Link/Reader choice and feed-specific detail-rendering preferences are shared product semantics. The native platform chooses the appropriate browser presentation.

The global Open Article preference offers three shared routings:

- **Original link** — every normal row tap opens the web presentation, honoring the feed-specific `openInMiniflux` preference where the platform supports it.
- **Reader** — every normal row tap opens the Reader.
- **Browser + Reader** (split routing, added 28 December 2026) — only a tap on the article preview text opens the Reader; taps anywhere else on the row (headline, image, metadata, publication row) follow the Original link routing including `openInMiniflux`. Tap sources without row geometry (widgets, keyboard or screen-reader activation) resolve to the non-preview behavior. The option is opt-in; the previous two routings are unchanged when it is not selected.

Supported article actions should preserve current Core/native semantics where available, including open original, explicit Reader, comments, open in Miniflux, copy link, native share, and configured Miniflux third-party-service actions. Explicit Original/Reader/Miniflux actions, swipe actions and context menus remain independent of the global preference in all three routings.

Do not copy an Apple browser implementation to Android or vice versa; preserve the routing behavior and use the native platform facility.

## 6. Mark as Read on Scrollover

Scrollover is a user-facing article-read feature on native mobile clients, but
**the accepted qualification algorithms differ by platform**. Do not impose
iOS UIKit visibility/geometry rules on the already accepted Android Compose
implementation solely because both features are called Scrollover.

### Android — accepted Compose scroll-session semantics

Android E3-D/E3-E uses the first-visible LazyList index, not per-row visibility
tracking. For each user scroll interaction it records the idle starting
first-visible index and highest first-visible index reached. When the interaction
becomes idle, it submits one Core bulk-read batch for stable article IDs in
`[startIndex, highestReachedIndex)`; at the true end of the loaded dataset its
accepted end-of-list behavior includes the remaining tail. Reversal does not
erase the previously reached maximum. Known programmatic movement is excluded;
structural snapshot replacement resets the in-flight interaction, whereas
append-only paging can retain it. Already emitted IDs are not re-emitted unless
explicitly re-armed (for example by Undo).

**Important behavioral difference:** first-visible-index progression is not
proof that every intermediate row was actually visible. A fast fling may
therefore mark intervening articles read even if Compose did not render them
within the viewport. That is a known consequence of the **existing accepted
Android algorithm**, not a regression to fix by silently replacing its tracker.
Any proposal to require actual per-row visibility on Android is a separate
product/performance decision requiring explicit approval and new acceptance.

See [Android E3-D and Scrollover](platforms/android/ANDROID.md#e3-d--native-android-scrollover).

### iOS/iPadOS — accepted UIKit execution, flexible read qualification

The existing UIKit Timeline currently uses resolved row geometry and observed
visibility for its Scrollover detection. **This is an implementation choice,
not a mandatory product requirement or an acceptance gate.** A native client
may mark articles read on genuine user-initiated forward scroll progress without
individually proving that each article was visually displayed. Fast scrolling
may include articles passed between observed viewport samples. This is
acceptable product behavior; do not change the accepted implementation solely
to enforce or remove an exposure test.

Preserve the established operational safeguards: user-initiated forward
scrolling rather than reverse-only or known programmatic movement, stable
article identities, safe session-bound read mutations, non-structural Timeline
updates, and the existing iOS Undo mechanism. Undo remains the recovery path
when users want to restore read status, under its existing qualification and
expiry rules; it is not a promise that every single Scrollover read will
display an Undo action.

The current UIKit geometry implementation, including its direction-reversal
and end-of-list behavior, remains valid. Its precise exposure-tracking
algorithm can evolve through a separate reviewed implementation change without
reopening an alleged product obligation to prove visual exposure.

See [iOS/iPadOS UIKit Timeline](platforms/ios/IOS.md#iosipados-article-timeline--uikit).

On both platforms, the Core remains the owner of durable read state. Native
code uses exact article-ID mutations, preserves account/session safety, and
offers Undo according to the platform's accepted presentation rules.

## 7. Swipe actions

Swipe behavior is represented as semantic article actions rather than hard-coded UI positions.

The mobile contract supports zero, one, or two configured actions per side. Visual order is inner-to-outer; the outer action is the Full Swipe action.

Interaction semantics:

- a normal/partial swipe reveals available action controls and performs no mutation by itself;
- tapping a revealed action executes it;
- a deliberate Full Swipe executes the outer action directly;
- reversing an open swipe first closes/crosses the neutral position before revealing the opposite side;
- platform implementations should use native-feeling thresholds, animation, and feedback.

Current default actions are Read/Unread and Star/Unstar on their established sides. Future configuration must preserve the semantic action model rather than storing platform widget details.

The retained configurable semantic action set is Read/Unread, Star/Unstar,
Open Original, Open in Miniflux, Open Comments, Share, Save to Third-Party
Service, Listening List, Play Audio, and Download Audio. A platform may expose a subset in
a particular gesture location when the remaining actions stay reachable through
native menus/overflow.

Conditional actions are omitted where their precondition is unavailable. The
Listening List action derives Add/Remove from the batched article-audio
projection and appears only for articles with audio; Download Audio appears
only when that same projection exposes at least one downloadable enclosure.
These media actions preserve the 0-2-per-side swipe contract and must never add
per-row Core media queries.

**Play Audio** is a configurable swipe action and an audio context-menu action
in both Timeline and Search. It is separate from the existing Listening List
Add/Remove action and does not change swipe defaults. With one audio enclosure
it starts directly; with multiple audio enclosures the user chooses which one
to play before any mutation.

The action first calls the regular Core article-level Listening List add,
including its existing auto-download policy, SavedMedia and artwork/transfer
effects, then starts the selected enclosure through the process-scoped native
player. Existing membership is never toggled off. Playback uses the normal
validated local-file/stream fallback and resume/completed/restart rules; it does
not wait for a download to finish or bypass download network constraints.
An add failure prevents playback. A playback failure retains the successful
add and policy-driven transfer work. Session replacement invalidates the pending
action. The action itself does not mark an article read/starred, change scope,
or replace the visible article snapshot; normal playback policies still apply.

## 8. Scope-level Mark as Read

`Mark All as Read` is a mutation action and is not part of Filter/Sort presentation controls.

`Mark All as Read & Next` is an explicit workflow action, not the default behavior of Mark All as Read.

Its semantics are:

- Feed scope: mark the current Feed read, then navigate to the next Feed in visible navigation order;
- Category scope: mark the current Category read, then navigate to the next Category in visible navigation order;
- All News, Starred, Search, and Listening List do not invent a `Next` target;
- there is no wrap-around at the end;
- if no next sibling exists, the `& Next` action is unavailable;
- navigation requires at least one unread article to be marked successfully; a scope with no unread articles is a no-op and never continues;
- if the originating scope/selection changes while the asynchronous mutation is running, its completion cannot navigate or publish into the newer scope;
- plain `Mark All as Read` never changes scope.

A long press on `Mark All as Read` or `Mark All as Read & Next` executes that button's own workflow immediately without the confirmation dialog; the long press only skips the dialog and never changes what the button does. `Mark All as Read` marks the current scope read without changing scope (it never continues to a next scope); `Mark All as Read & Next` marks the current scope read and navigates to the next scope (the action only exists when a next scope exists). The long press is an additional shortcut on directly presented action slots only (overflow menus do not support the gesture); the configurable actions with their confirmation dialogs remain the discoverable path, and platforms expose the shortcut to assistive technology (Android custom accessibility action, iOS accessibility hint). Both platforms describe the shortcut in the Action Bar settings with a per-button hint at the configured mark-all-read options. An unread-free scope never continues, and a stale origin cannot trigger navigation.

## 9. Semantic mobile actions and overflow

Mobile UI actions should have stable semantic identities independent of where a platform presents them. Current/future examples include:

- `sync`;
- `filterAndSort`;
- `search`;
- `listeningList`;
- `markAllRead`;
- `markAllReadAndNext`;
- `settings`;
- `more`.

The default iOS/iPadOS Article List actions are Sync, Filter/Sort, and More. iPhone portrait exposes them in the Bottom Action Bar using a structurally distinct bottom-toolbar branch; its scope capsule is centered in an independent top safe-area inset and the Timeline keeps the native `.automatic` top edge effect on iOS/iPadOS 26+. Compact iPhone landscape instead returns the scope capsule to the native leading navigation toolbar and Sync/Filter/More to the native trailing toolbar, while disabling the Timeline top edge effect for that mode. When persistent split navigation is visible, the detail normally keeps the detached action capsule because the sidebar already communicates the selected scope; if the system reports a non-`nil` `toolbarVerticalEdge`, Sync/Filter/More instead become native top-toolbar items so iPhone Duo can place them in its vertical system bar. If the sidebar is hidden, the wider scope capsule with chevron remains horizontal in the detached inset row. Regular split modes keep the native automatic top edge effect regardless of whether the system bar is horizontal or vertical; the vertical preference changes only action placement. In the sidebar, category selection and category expansion are separate interactions so expanding or collapsing a selected category does not depend on List-selection behavior. This Apple layout is not an Android requirement.

Supported semantic actions may be configured into direct Article List action slots and ordered by user preference. An always-available overflow path must preserve access to applicable actions that are not shown directly. Configuration stores semantic action identities/order, never concrete SwiftUI/Compose control identities. Platform layout may limit how many configured actions are directly visible without changing the configured meaning.

Listening List functionality itself belongs to the media phase; representing its semantic action does not move media implementation into an earlier phase.

## 10. Widget product semantics

Each home-screen widget instance owns its own presentation configuration. The shared mobile configuration dimensions are:

- scope: All News, Category, Feed, or Bookmarks;
- read filter: Unread or All;
- sort: Newest First or Oldest First.

The read filter applies inside the selected scope; for Bookmarks, All means all retained starred articles and Unread means unread starred articles.

Widgets consume a bounded, versioned, credential-free projection prepared by the main app. A widget extension/provider must not initialize Core, open the production Core SQLite database, access Miniflux credentials, or perform Miniflux networking. Platform-specific storage, configuration APIs, widget families/sizes, icon files and routing mechanisms remain native concerns.

Article taps enter the normal FluxNews article-open path, including feed-specific routing. A widget does not own a separate Open in Miniflux preference.

## 11. Configuration backup and restore

Native mobile clients provide encrypted configuration export/import using the shared Core backup envelope plus a versioned platform-local settings payload.

Backup/restore is configuration handoff, not article/database/media backup. Account credentials, Core settings and compatible feed preferences follow the Core backup contract; platform presentation settings are validated by the native client before replacement.

Restore must be reachable both from normal Settings and from the account-required startup surface so a fresh installation can adopt a valid backup without creating a temporary account.

A backup is not implicitly cross-platform between iOS/iPadOS and Android. Cross-platform portability requires an explicit future contract for compatible platform payloads.

## 12. Localization baseline

The retained native-mobile production language set is English, German, Spanish, Galician, Dutch, Tamil, and Turkish.

Each native platform owns its localization resources and accessibility wording. Legacy Flutter ARB resources may be translation evidence during migration but are not runtime localization sources for a native client.

## 13. Support diagnostics

Native mobile Settings provide a user-facing Support Diagnostics destination with:

- a Debug Logging preference;
- retained-record count;
- a structured log viewer with timestamp, level, category, and message;
- newest-first display plus text search and level filtering;
- refresh and per-record copy;
- privacy-sanitized export through the platform-native share/file flow;
- confirmed Clear Logs;
- a concise privacy/retention explanation.

Normal support-level Info/Warning/Error records remain available when Debug Logging is off; Debug/Trace retention is gated by the preference. Legacy Clear Logs on Start is not part of the native product.

The exact platform log sink/view implementation remains native. Core diagnostics may be bridged into the support log, but platforms must not create a second authoritative durable application/domain log model.

## 14. Platform-native implementation rule

Shared semantics define **what the user-visible behavior means**. Platform implementations define **how that behavior is expressed natively**.

Examples that remain Apple-specific and must not become Android architecture requirements include:

- UIKit Timeline integration with native Large Title and scroll-edge behavior;
- `UINavigationController` lifecycle details;
- custom `UIPanGestureRecognizer` implementation;
- SwiftUI observation/per-row invalidation mechanics;
- Apple-specific ScrollView geometry integration.

Likewise, future Android/Compose-specific workarounds must not become requirements for the Apple client unless they reveal a genuine shared product/Core semantic.
