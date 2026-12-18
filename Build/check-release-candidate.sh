#!/usr/bin/env bash
set -euo pipefail
# Invoked on a full checkout with origin/main and release tags available.
[[ $# == 4 || $# == 5 ]] || {
  echo "Usage: $0 <scope> <version> <full-sha> <validate|release> [android-revision: true|false]" >&2
  exit 2
}
scope="$1"; version="$2"; sha="$3"; mode="$4"
revision="${5:-false}"
[[ "$scope" =~ ^(android|ios|macos|all)$ && "$mode" =~ ^(validate|release)$ ]] || exit 2
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([.-][a-zA-Z0-9][a-zA-Z0-9.-]*)?$ ]] || exit 2
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "Full 40-character SHA required" >&2; exit 2; }
[[ "$revision" == true || "$revision" == false ]] || exit 2
if [[ "$revision" == true && ( "$scope" != android || ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ) ]]; then
  echo "Android build revisions require scope android and a stable version name" >&2
  exit 2
fi
git cat-file -e "$sha^{commit}"
git merge-base --is-ancestor "$sha" origin/main || { echo "Candidate must be reachable from main" >&2; exit 1; }
git checkout --detach "$sha" >/dev/null
for platform in android ios macos; do
  unset BUILD_NUMBER VERSION_NAME
  source "Build/versions/$platform.properties"
  [[ "$BUILD_NUMBER" =~ ^[1-9][0-9]*$ ]] || exit 1
  if [[ "$platform" == android ]]; then
    [[ "$BUILD_NUMBER" =~ ^[1-9][0-9]{0,9}$ ]] && (( 10#$BUILD_NUMBER <= 2100000000 )) || exit 1
    android_code="$BUILD_NUMBER"
  fi
  if [[ "$scope" == all || "$scope" == "$platform" ]]; then
    [[ "$VERSION_NAME" == "$version" ]] || { echo "$platform version mismatch: $VERSION_NAME vs $version" >&2; exit 1; }
  fi
  printf '%s_code=%s\n' "$platform" "$BUILD_NUMBER"
done
tag="$scope/v$version"
if [[ "$scope" == all ]]; then
  tag="v$version"
fi
if [[ "$revision" == true ]]; then
  base_tag="android/v$version"
  released="$(git ls-remote --refs --tags origin "refs/tags/$base_tag" "refs/tags/$base_tag-build.*")"
  found_base=0
  while read -r released_sha released_ref; do
    [[ -n "$released_sha" ]] || continue
    git merge-base --is-ancestor "$released_sha" "$sha" || {
      echo "Candidate must descend from the existing Android release at $released_ref" >&2
      exit 1
    }
    properties="$(git show "$released_sha:Build/versions/android.properties")"
    released_version="$(sed -n 's/^VERSION_NAME=//p' <<< "$properties")"
    released_code="$(sed -n 's/^BUILD_NUMBER=//p' <<< "$properties")"
    [[ "$released_version" == "$version" && "$released_code" =~ ^[1-9][0-9]{0,9}$ ]] || exit 1
    if [[ "$released_ref" == "refs/tags/$base_tag" ]]; then
      found_base=1
    else
      [[ "$released_ref" == "refs/tags/$base_tag-build.$released_code" ]] || exit 1
    fi
    if (( 10#$android_code <= 10#$released_code )); then
      echo "Android revision versionCode must exceed $released_code at $released_ref" >&2
      exit 1
    fi
  done <<< "$released"
  if (( ! found_base )); then
    echo "Missing base Android tag: $base_tag" >&2
    exit 1
  fi
  tag="$base_tag-build.$android_code"
fi
if [[ "$mode" == release ]]; then
  tags=("$tag")
  if [[ "$scope" == all ]]; then
    tags=("android/v$version" "ios/v$version" "macos/v$version" "v$version")
  fi
  existing_tags=()
  for release_tag in "${tags[@]}"; do
    remote="$(git ls-remote --tags origin "refs/tags/$release_tag")" || {
      echo "Unable to verify immutable tag state for $release_tag" >&2
      exit 1
    }
    [[ -z "$remote" ]] || existing_tags+=("$release_tag")
  done
  if (( ${#existing_tags[@]} > 0 )); then
    printf 'Existing immutable tag(s): %s\n' "${existing_tags[*]}" >&2
    if [[ "$scope" == all && ${#existing_tags[@]} -lt ${#tags[@]} ]]; then
      echo "Partial combined release state detected; manual recovery is required. Existing tags will not be moved or deleted automatically." >&2
    fi
    exit 1
  fi
fi
printf 'sha=%s\ntag=%s\n' "$sha" "$tag"
