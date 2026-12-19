# F-Droid: Status und verbindliche offene Abnahmen

> Diese Liste ist die operative Restpunkt-Übersicht für die erste native
> F-Droid-Veröffentlichung. Die Einreichung [!62917](https://gitlab.com/fdroid/fdroiddata/-/merge_requests/62917)
> ist offen; der F-Droid-Merge und die Veröffentlichung stehen noch aus.

## Aktueller Kandidat: FluxNews 3.0.0, Build `2026121801` (19. Dezember 2026)

- Der ursprüngliche Build `2026121701` blieb unverändert veröffentlicht. Seine
  APK ließ sich im offiziellen F-Droid-Buildserver mit der vorhandenen
  Entwicklersignatur [nicht bytegenau reproduzieren](https://github.com/KevinCFechtel/FluxNews/actions/runs/50320239810).
  Der damalige Release-Workflow hatte zwei Builds in derselben
  Ubuntu-Umgebung verglichen; [PR #223](https://github.com/KevinCFechtel/FluxNews/pull/223)
  macht den Vergleich mit übernommener Entwicklersignatur jetzt vor der
  GitHub-Veröffentlichung verpflichtend.
- [PR #224](https://github.com/KevinCFechtel/FluxNews/pull/224) behielt
  `versionName=3.0.0` und erhöhte `versionCode` auf `2026121801`. Der
  unveränderliche [Revisionstag `android/v3.0.0-build.2026121801`](https://github.com/KevinCFechtel/FluxNews/releases/tag/android/v3.0.0-build.2026121801)
  zeigt auf `f287a83d564a77c948270e7e6d6006090dae2bdc`.
  [Release #50348038847](https://github.com/KevinCFechtel/FluxNews/actions/runs/50348038847)
  und die [schreibgeschützte Submission-Validierung #50355240054](https://github.com/KevinCFechtel/FluxNews/actions/runs/50355240054)
  bestätigten den bytegenauen Abgleich der entwicklersignierten APK.
- [!62917](https://gitlab.com/fdroid/fdroiddata/-/merge_requests/62917) wurde mit
  [Folgecommit `fbdef7c5`](https://gitlab.com/KevinCFechtel/fdroiddata/-/commit/fbdef7c5357b4144ab6de3e90f8fcfbfe065c018)
  auf den neuen Build umgestellt. Der Commit übernimmt das validierte YAML
  einschließlich der [Maintainer-Korrekturen](https://github.com/KevinCFechtel/FluxNews/pull/222)
  und die sechs öffentlichen Signaturdateien. Die bisherigen MR-Commits, die
  Diskussion und die historischen F-Droid-Builds und -Signaturen bleiben erhalten.
- Die [GitLab-MR-Pipeline #3221672106](https://gitlab.com/KevinCFechtel/fdroiddata/-/pipelines/3221672106)
  lief im Fork auf exakt `fbdef7c5`. Alle neun Jobs waren erfolgreich,
  einschließlich `fdroid rewritemeta`, `fdroid lint`, `fdroid build` und
  `check apk`. Die [Entwickler-APK aus dem Build-Job](https://gitlab.com/KevinCFechtel/fdroiddata/-/jobs/19142117428)
  hat denselben SHA-256 wie die unveränderliche GitHub-APK:
  `205a2e9fc456d0de173b349f48fb2fc90819800c0b5e1a46aaf35a7470d767c8`.
  Der MR-Merge, die Auslieferung über F-Droid und die Geräteabnahmen sind
  separate Schritte.

## Bereits technisch nachgewiesen

- Native Rust-/UniFFI-Erzeugung inklusive `arm64-v8a`, `x86_64` und
  `armeabi-v7a`, mit `de.circle_dev.flux_news` und geprüftem APK-Inhalt.
- Zwei erfolgreiche F-Droid-`fdroidserver`-Rezept-Builds/Lint- und
  Scanner-Durchläufe: [#39140681750](https://github.com/KevinCFechtel/Flux/actions/runs/39140681750)
  und [#39145172707](https://github.com/KevinCFechtel/Flux/actions/runs/39145172707).
  **Nicht** derselbe Commit und daher **kein** Reproduzierbarkeitsbeweis.
- Finaler PR-#66-CI-Zyklus für
  [`c934e1afa`](https://github.com/KevinCFechtel/Flux/commit/c934e1afa8926edb2736a8ca450f392069eb6ef3):
  F-Droid-Rezept, Rust, Android, Apple und Release-Vertrag erfolgreich.
- Native Kandidatenmetadaten können mit exakter Quell-SHA und den
  Android-Versionsdateien vorbereitet werden. Historische Flutter-Builds
  und bisherige `AllowedAPKSigningKeys` werden dabei nicht überschrieben.
- `rustls-platform-verifier 0.7.1` und dessen Android-Komponente `0.2.0`
  stammen aus derselben verifizierten Upstream-Revision
  `252e25161a91af476cbea620e29d277592d27ec7`. Der Kotlin-Teil wird als
  Gradle-Library aus dem darauf fixierten Git-Submodul gebaut; die frühere
  lokale Maven-/AAR-Einbindung ist entfernt. Gradle bricht bei abweichender
  Rust-Version, Android-Komponentenversion oder Quell-SHA ab.
- Android-Unit-Tests und Lint, die UniFFI-0.32-Binding-Erzeugung, Rust-
  Cross-Compilation für `arm64-v8a`, `x86_64` und `armeabi-v7a` sowie
  Development- und Production-Release-Builds mit NDK `29.0.14206865` sind
  lokal erfolgreich. Die Release-APKs enthalten die erwarteten Rust-
  Bibliotheken; R8 erhält die JNI-erreichbaren Verifier-Klassen.
- **FD-02 erfüllt:** Der native Metadateneintrag enthält keine
  `scanignore`-Ausnahme mehr. `fdroidserver 2.4.5 lint` war erfolgreich; der
  Scanner meldete für den frischen Checkout von `5f16003e` **0 Probleme**.
  Die Gradle-Wrapper-JARs des Hauptprojekts und des Submoduls wurden dabei
  regelkonform automatisch aus der Scan-Arbeitskopie entfernt. Das
  veröffentlichte Cargo-Hilfspaket enthält selbst keine AAR- oder JAR-Datei.

## Einreichung vorbereiten und Review bearbeiten

Nach erfolgreicher GitHub-Veröffentlichung in FluxNews
[`fdroid-submit.yml`](../../.github/workflows/fdroid-submit.yml) auf `main`
mit dem unveränderlichen `release_tag` ausführen. `validate` prüft und erzeugt
die vorgeschlagenen Dateien ohne GitLab-Secret und ohne Schreibzugriff.
Nach Freigabe der offenen Abnahmen erstellt `submit` einen neuen Merge
Request; `update` übernimmt Rezeptkorrekturen mit demselben Tag und der
offiziellen `merge_request_iid`. Beide Schreibmodi benötigen die manuelle
Freigabe im Environment `fdroid-submit`.

Rezeptkorrekturen werden auf `main` geprüft und erneut gegen den
unveränderlichen Release-Commit gebaut. Die öffentlichen Signaturen müssen
auf dem Test-APK exakt die bereits veröffentlichte APK reproduzieren.
Ändert die Korrektur Anwendungscode oder dessen Abhängigkeiten, ist ein
neuer Release-Kandidat erforderlich. Eindeutig fremde App-Metadaten und
Signaturdateien sowie reguläre `srclibs/<name>.yml`-Dateien für Bibliotheken,
die das validierte Build-Rezept nicht verwendet, können ohne erneuten
Quellbuild übernommen werden, solange die validierten Submission-Dateien
exakt gleich bleiben. Änderungen an FluxNews, verwendeten Source-Libraries,
relevanten globalen Vorgaben oder am MR-Branch sowie Konflikte und nicht
klassifizierbare Änderungen stoppen die Einreichung. Details und
Wiederholungsverhalten: [Release-Handbuch](RELEASE_DISTRIBUTION.md#f-droid-github-actions).

## Abnahmen für die erste native F-Droid-Veröffentlichung

| ID | Muss erledigt werden | Konkretes Abnahmekriterium |
| --- | --- | --- |
| FD-01 – Android-TLS-Laufzeitabnahme | Der Quellbuild, die Versions-/SHA-Prüfung sowie die Migration auf JNI 0.22 sind implementiert und kompilieren. Offen bleibt die erneute Laufzeitabnahme der aktualisierten Bibliotheken auf einem Gerät/Emulator mit dem reproduzierbaren Zweiphasentest `android/Build/test-transport-runtime.sh`. | Öffentliche System-CA erfolgreich; dieselbe private Test-CA ohne Installation abgelehnt und nach Installation im Android-Benutzerspeicher akzeptiert; falscher Hostname und nicht vertrauenswürdige Kette weiterhin abgelehnt |
| FD-03 – Reproduzierbarkeit | **Für FluxNews 3.0.0 / Build `2026121801` nachgewiesen.** GitHub Actions und die F-Droid-MR-Pipeline im Fork reproduzierten die veröffentlichte entwicklersignierte APK. | Für jeden weiteren Release-Kandidaten mit dessen exakter Quell-SHA erneut nachweisen. |
| FD-04 – Signatur & Upgrade | Bestehende Flutter-F-Droid-Installationen beider überlieferten Signaturpfade identifizieren; native Upgrade-Pfade auf Geräten prüfen. | Update mit gleicher Package-ID, monotonem `versionCode`, passendem Signaturschlüssel und erhaltenen Nutzerdaten für jeden tatsächlich unterstützten Kanal nachgewiesen |
| FD-05 – FluxNews-Release-SHA / finaler F-Droid-Cutover | Der Repository-Cutover von Flux nach **FluxNews** ist abgeschlossen. Die erste native Einreichung in !62917 ist auf die freigegebene Release-SHA `f287a83d` ausgerichtet. | Der offizielle F-Droid-Branch übernimmt dieses Rezept; historische Flutter-Tags und -Builds bleiben erreichbar. |
| FD-06 – Release-Gate/Publish | Das GitHub-Release ist veröffentlicht, !62917 ist eingereicht und dessen GitLab-Pipeline ist grün. | Merge in `fdroiddata` und Auslieferung der vorgesehenen Signaturvarianten über den offiziellen F-Droid-Index stehen noch aus. |

## Historische lokale Validierung

- Kein vollständiger lokaler `fdroid build`. Die oben verlinkten späteren
  Quellbuilds liefen in GitHub Actions und GitLab CI.
- Keine aktualisierte Android-TLS-Geräteabnahme: Es war kein Gerät oder
  Emulator verbunden; `test-transport-runtime.sh` beendete sich deshalb mit
  `No usable Android device is connected`.
- Keine Apple-Builds oder Apple-Tests, keine vollständige GitHub-Actions-
  Matrix und keine Veröffentlichung.

FD-04 bleibt eine Geräteabnahme und wird nicht durch `cargo audit`,
`cargo test`, Scanner oder einen F-Droid-Rezept-Build ersetzt.

Ressourcen:
[Historischer F-Droid-Plan](../archive/migration/POST_REPLACEMENT_FOLLOWUP_PLAN.md),
[Release-Architektur](RELEASE_DISTRIBUTION.md),
[Dependency-Policy](DEPENDENCY_MAINTENANCE.md),
[Ruffle rustls-Quellbuild](https://github.com/ruffle-rs/ruffle-android/pull/866).

**Kein Punkt dieser Liste ist ein Grund, die erfolgreiche technische
Vorarbeit in einem dauerhaft offenen F-Droid-Branch zu halten.**

## Nachtrag: erfolgreicher Flux-Android-Release (20. Oktober 2026)

Der [Release-Workflow #39410044142](https://github.com/KevinCFechtel/Flux/actions/runs/39410044142) für Android 3.0.0 / Build `2026101801` / Quell-SHA `75022c001b5ad0d0f3935c0846fb5c59f5faac87` ist vollständig grün: Rust- und Android-Tests, zwei unabhängige F-Droid-Rezept-Builds, APK-Bytevergleich, Entwickler-Signierung und [GitHub-Release `android/v3.0.0`](https://github.com/KevinCFechtel/Flux/releases/tag/android/v3.0.0). Dies belegt die Reproduzierbarkeit **dieses** Kandidaten. Es erfolgte **keine** offizielle F-Droid-Einreichung und **kein** FluxNews-Cutover. Die historische Signatur-/Upgrade-Abnahme (FD-04) und weitere oben genannte Schritte bleiben separat.

Der temporäre Signierungsdiagnose-Workflow wurde mit Commit [`1e51a6e`](https://github.com/KevinCFechtel/Flux/commit/1e51a6e96ff43f09d84d25de0c8723815cc07153) entfernt. Details zum fehlgeschlagenen Versuch mit veralteter Source-SHA und zum erfolgreichen Release stehen in [FLUX_ANDROID_RELEASE_CANDIDATES.md](../FLUX_ANDROID_RELEASE_CANDIDATES.md).
