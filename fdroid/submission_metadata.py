"""Extend official fdroiddata metadata without reserializing its history."""

import yaml

from prepare_native_recipe import ANDROID_APP_SUBDIR, VERSION_PATTERN, native_recipe
from submission_release import DEVELOPER_KEY, FDROID_KEY, require

DISPLAY_FIELDS = {
    "AntiFeatures", "AuthorName", "Categories", "Changelog", "Description",
    "IssueTracker", "License", "MaintainerNotes", "Name", "SourceCode", "Summary", "WebSite",
}
CURRENT = {"CurrentVersion", "CurrentVersionCode"}
POLICY = {"UpdateCheckMode", "UpdateCheckData", "VercodeOperation"}
LEGACY_UPDATE_DATA = r"pubspec.yaml|version:\s.+\+(\d+)|.|version:\s(.+)\+"
DISABLED_UPDATE_POLICY = {"UpdateCheckMode": "None"}
NATIVE_UPDATE_POLICY = {
    "UpdateCheckMode": rf"Tags ^android/v{VERSION_PATTERN}(?:-build\.[1-9][0-9]{{0,9}})?$",
    "UpdateCheckData": (
        r"Build/versions/android.properties|(?m)^BUILD_NUMBER=(\d+)$|.|"
        rf"(?m)^VERSION_NAME=({VERSION_PATTERN})$"
    ),
}
REPO = "https://github.com/KevinCFechtel/FluxNews.git"
# Published builds and existing MRs can still use the Gradle root as their subdir.
NATIVE_SUBDIRS = ("android", ANDROID_APP_SUBDIR)
MISSING = object()


class StrictLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        require(not self.check_event(yaml.AliasEvent), "Metadata must not use YAML aliases")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(key) for key, _ in node.value]
        require(all(isinstance(key, (str, int)) for key in keys) and len(keys) == len(set(keys)),
                "Duplicate or invalid YAML mapping key")
        return super().construct_mapping(node, deep)


class Metadata:
    def __init__(self, text):
        self.text = text
        self.data = yaml.load(text, Loader=StrictLoader)
        root = yaml.compose(text)
        require(isinstance(root, yaml.MappingNode), "Expected a metadata mapping")
        self.nodes = {key.value: (key, value) for key, value in root.value}
        builds = self.data["Builds"]
        require(isinstance(builds, list) and builds and not self.nodes["Builds"][1].flow_style,
                "Expected a block sequence of existing builds")
        codes = [build["versionCode"] for build in builds]
        require(all(type(code) is int and code > 0 for code in codes) and len(codes) == len(set(codes)),
                "Invalid or duplicate historical build versionCode")
        require(
            self.data["RepoType"] == "git" and self.data["Repo"] == REPO
            and self.data["AutoUpdateMode"] == "None" and "Binaries" not in self.data
            and set(self.data["AllowedAPKSigningKeys"]) == {DEVELOPER_KEY, FDROID_KEY}
            and len(self.data["AllowedAPKSigningKeys"]) == 2,
            "Official source, manual release policy, or dual signing configuration changed",
        )

    def build(self, code):
        matches = [build for build in self.data["Builds"] if build["versionCode"] == code]
        return matches[0] if matches else None

    def field_text(self, key):
        start, end = self.field_span(key)
        return self.text[start:end]

    def field_span(self, key):
        start, value = self.nodes[key]
        return start.start_mark.index, self.line_end(value)

    def line_end(self, node):
        # A block node's end_mark includes interstitial comments up to the
        # next key. Use the end of its final content instead.
        if isinstance(node, yaml.MappingNode) and node.value and not node.flow_style:
            return self.line_end(node.value[-1][1])
        if isinstance(node, yaml.SequenceNode) and node.value and not node.flow_style:
            return self.line_end(node.value[-1])
        index = node.end_mark.index
        if index and self.text[index - 1] == "\n":
            return index
        end = self.text.find("\n", index)
        return end + 1 if end != -1 else len(self.text)

    def append_build(self, recipe):
        # Insert after the last build, leaving historical text/comments intact.
        index = self.field_span("Builds")[1]
        return self.text[:index] + "\n" + recipe.strip("\n") + "\n" + self.text[index:]

    def native_build_text(self, release):
        build_identity(self.data["Builds"][-1], release)
        key, builds = self.nodes["Builds"]
        require(len(builds.value) > 1, "Missing historical builds before the native build")
        start = self.line_end(builds.value[-2])
        history = self.text[key.start_mark.index:start]
        fields = {}
        for field, value in builds.value[-1].value:
            end = self.line_end(value)
            # Include the whitespace and comments that introduce this field.
            fields[field.value] = self.text[start:end]
            start = end
        end = min((key.start_mark.index for key, _ in self.nodes.values()
                   if key.start_mark.index >= start), default=len(self.text))
        fields[None] = self.text[start:end]
        return history, fields

    def edit(self, changes):
        text = self.text
        spans = []
        for key, replacement in changes.items():
            if key in self.nodes:
                spans.append((*self.field_span(key), replacement))
            else:
                text += replacement
        for start, end, replacement in sorted(spans, reverse=True):
            text = text[:start] + replacement + text[end:]
        return text


def build_identity(build, release):
    require(
        build and build["versionName"] == release.version and build["versionCode"] == release.code
        and build["commit"] == release.sha and build.get("subdir") in NATIVE_SUBDIRS,
        "Native recipe disagrees with the immutable release identity",
    )


def approved_recipe(template, release):
    text = native_recipe(template, release.version, release.code, release.sha)
    build = yaml.load(text, Loader=StrictLoader)[0]
    build_identity(build, release)
    require("output" not in build, "Native Gradle recipe must use F-Droid's APK output discovery")
    require(
        not {"binary", "disable", "novcheck", "scanignore", "scandelete"} & build.keys()
        and build.get("rm") in (None, ["Archived/Flutter"]),
        "Native recipe must keep both signing paths and must not suppress scanner findings",
    )
    return text, build


def changed_fields(before, after):
    return {key for key in before.keys() | after.keys()
            if before.get(key, MISSING) != after.get(key, MISSING)}


def update_check_policy(data):
    return {key: data[key] for key in POLICY & data.keys()}


def carry_review_edits(upstream, base, branch, previous, desired, release):
    build = branch.build(release.code)
    previous_build = previous.build(release.code)
    build_identity(build, release)
    build_identity(previous_build, release)
    require(
        [item for item in branch.data["Builds"] if item is not build] == base.data["Builds"],
        "Merge request modifies historical builds or adds an unrelated build",
    )
    reviewed_policy = update_check_policy(branch.data)
    require(
        branch.data["CurrentVersion"] == release.version
        and branch.data["CurrentVersionCode"] == release.code
        and (reviewed_policy == NATIVE_UPDATE_POLICY
             or reviewed_policy == DISABLED_UPDATE_POLICY == update_check_policy(previous.data)),
        "Merge request version or update-check policy changed unexpectedly",
    )
    for key in changed_fields(previous_build, build):
        require(build.get(key, MISSING) == desired.get(key, MISSING),
                f"Merge request changed recipe field {key!r}; incorporate the review edit on main first")
    structural = {"Builds"} | CURRENT | POLICY
    changes = changed_fields(base.data, branch.data) - structural
    changes |= {key for key in (base.nodes.keys() & branch.nodes.keys()) - structural
                if base.field_text(key) != branch.field_text(key)}
    require(changes <= DISPLAY_FIELDS, "Merge request has unexpected application metadata changes")
    edits = {}
    for key in sorted(changes):
        old, reviewed, new = (
            metadata.field_text(key) if key in metadata.nodes else ""
            for metadata in (base, branch, upstream)
        )
        require(new == old or new == reviewed, f"Upstream and review edits conflict on {key}")
        if new != reviewed:
            edits[key] = reviewed
    return edits


def verify_reviewed_recipe_text(base, branch, previous, proposed, release):
    history, reviewed = branch.native_build_text(release)
    require(history == base.field_text("Builds"), "Merge request changes historical build metadata")
    _, original = previous.native_build_text(release)
    _, desired = proposed.native_build_text(release)
    for key in changed_fields(original, reviewed):
        require(
            reviewed.get(key, MISSING) == desired.get(key, MISSING),
            f"Merge request changed recipe text near {key or 'the end of the build'!r}; "
            "incorporate the review edit on main first",
        )
    shared = original.keys() & reviewed.keys()
    original_order = [key for key in original if key in shared]
    reviewed_order = [key for key in reviewed if key in shared]
    if original_order != reviewed_order:
        require(reviewed_order == [key for key in desired if key in shared],
                "Merge request reordered recipe fields; incorporate the review edit on main first")
    for key in POLICY:
        before, edited, approved = (
            metadata.field_text(key) if key in metadata.nodes else ""
            for metadata in (previous, branch, proposed)
        )
        require(edited in (before, approved),
                f"Merge request changed {key} text; incorporate the review edit on main first")


def extend_metadata(upstream, recipe, desired, release, *, review=None):
    data = upstream.data
    update_policy = update_check_policy(data)
    detected_release = (
        update_policy == NATIVE_UPDATE_POLICY
        and data["CurrentVersionCode"] == release.code
        and data["CurrentVersion"] == release.version
    )
    require(
        type(data["CurrentVersionCode"]) is int and (release.code > data["CurrentVersionCode"] or detected_release)
        and all(
            build["versionCode"] < release.code and build.get("commit") != release.sha
            and (build["versionName"] != release.version
                 or (release.android_revision and build.get("subdir") in NATIVE_SUBDIRS))
            for build in data["Builds"]
        ),
        "Release version or source already exists, or versionCode is not newer than upstream",
    )
    require(
        update_policy == NATIVE_UPDATE_POLICY
        or (
            data.get("UpdateCheckMode") in {"None", "Tags"}
            and data.get("UpdateCheckData") in {None, LEGACY_UPDATE_DATA}
            and data.get("VercodeOperation") in (None, ["%c + 1", "%c + 2", "%c + 3"])
        ),
        "Upstream update-check policy changed; review before applying the native configuration",
    )
    edits = carry_review_edits(upstream, *review, desired, release) if review else {}
    edits.update({
        "CurrentVersion": f"CurrentVersion: {release.version}\n",
        "CurrentVersionCode": f"CurrentVersionCode: {release.code}\n",
    })
    for key, value in NATIVE_UPDATE_POLICY.items():
        # fdroid rewritemeta wraps the long UpdateCheckData scalar after the space.
        line = f"{key}: \n  {value}\n" if key == "UpdateCheckData" else f"{key}: {value}\n"
        if key in upstream.nodes:
            edits[key] = line
        else:
            edits["CurrentVersion"] = line + edits["CurrentVersion"]
    if "VercodeOperation" in upstream.nodes:
        edits["VercodeOperation"] = ""
    result = Metadata(Metadata(upstream.edit(edits)).append_build(recipe))
    require(result.data["Builds"] == data["Builds"] + [desired],
            "Generated metadata differs from the approved recipe or changes historical builds")
    if review:
        verify_reviewed_recipe_text(*review, result, release)
    return result.text
