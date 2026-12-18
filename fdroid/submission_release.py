"""Verify Android release artifacts and replay their F-Droid signatures."""

import base64
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote
from zipfile import ZipFile

from prepare_native_recipe import SHA_PATTERN, VERSION_PATTERN, parse_versions

REPOSITORY = "KevinCFechtel/FluxNews"
APP = "de.circle_dev.flux_news"
DEVELOPER_KEY = "fee5401bc9d59cf5a8a461ba9698c482e87ed8ffb9258786a3d01d0356ea2ebb"
FDROID_KEY = "d8e5c241fc3ed7e8b1fdcfb237e4b2680e763e3c2c1412c91ff568d6c57eabd7"
ABIS = {"arm64-v8a", "x86_64", "armeabi-v7a"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def command(*args, **kwargs):
    return subprocess.check_output(args, timeout=300, **kwargs)


def github(path, *, raw=False):
    headers = ("-H", "Accept: application/vnd.github.raw+json") if raw else ()
    result = command("gh", "api", *headers, f"repos/{REPOSITORY}/{path}")
    return result.decode() if raw else json.loads(result)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inputs(tag, mode, iid):
    match = re.fullmatch(rf"(android/)?v({VERSION_PATTERN})(?:-build\.([1-9][0-9]{{0,9}}))?", tag)
    require(match and (not match[3] or match[1] and int(match[3]) <= 2100000000),
            "release_tag must be android/vX.Y.Z, android/vX.Y.Z-build.<versionCode>, or vX.Y.Z")
    require(mode in {"validate", "submit", "update"}, "Unknown submission mode")
    require(
        re.fullmatch(r"[1-9][0-9]{0,9}", iid) if mode == "update" else iid == "",
        "A positive merge_request_iid is required only in update mode",
    )
    return match[2]


@dataclass(frozen=True)
class Candidate:
    version: str
    code: int
    sha: str
    android_revision: bool = field(default=False, kw_only=True)

    @property
    def apk_name(self):
        return f"FluxNews-{self.version}-{self.code}-developer.apk"


@dataclass(frozen=True)
class Release(Candidate):
    tag: str
    release_id: int
    apk_sha256: str
    sums_sha256: str

    @property
    def url(self):
        return f"https://github.com/{REPOSITORY}/releases/tag/{self.tag}"

    @property
    def marker(self):
        return (
            f"FluxNews release: {self.url} | {self.release_id} | "
            f"{self.code} | {self.sha} | {self.apk_sha256}"
        )


def resolve_release(tag):
    version = inputs(tag, "validate", "")
    data = github(f"releases/tags/{quote(tag, safe='')}")
    require(
        data["tag_name"] == tag and data["draft"] is False and data["prerelease"] is False
        and data["immutable"] is True and data["published_at"]
        and type(data["id"]) is int and data["id"] > 0,
        "Expected a published, immutable, stable GitHub Release",
    )
    scope = "android" if tag.startswith("android/") else "all"
    notes = data["body"].splitlines()
    sources = [line.removeprefix("Source: ") for line in notes if line.startswith("Source: ")]
    require(
        notes and notes[0] == f"# FluxNews {version} ({scope})" and "## Android" in notes
        and len(sources) == 1 and re.fullmatch(SHA_PATTERN, sources[0]),
        "Missing or ambiguous source provenance from the scoped release workflow",
    )
    sha = sources[0]
    require(data["target_commitish"] == sha, "Release target differs from the declared source SHA")
    base_android_tag = f"android/v{version}"
    android_tag = tag if scope == "android" else base_android_tag
    for ref in dict.fromkeys((tag, android_tag)):
        target = github(f"git/ref/tags/{ref}")
        require(
            target["ref"] == f"refs/tags/{ref}" and target["object"]["type"] == "commit"
            and target["object"]["sha"] == sha,
            "Release and Android platform tags must point directly to the release SHA",
        )
    source_version, code = parse_versions(
        github(f"contents/Build/versions/android.properties?ref={sha}", raw=True)
    )
    require(source_version == version, "Release tag disagrees with the source Android version")
    android_revision = android_tag != base_android_tag
    if android_revision:
        require(android_tag == f"{base_android_tag}-build.{code}",
                "Android revision tag disagrees with the source versionCode")
    names = [f"FluxNews-{version}-{code}-developer.apk", "SHA256SUMS"]
    assets = data["assets"]
    require(
        sorted(asset["name"] for asset in assets) == sorted(names)
        and all(asset["state"] == "uploaded" and asset["size"] > 0
                and re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"]) for asset in assets),
        "Expected exactly the developer APK and SHA256SUMS from the release workflow",
    )
    hashes = {asset["name"]: asset["digest"].removeprefix("sha256:") for asset in assets}
    return Release(version, code, sha, tag, data["id"], hashes[names[0]], hashes[names[1]],
                   android_revision=android_revision)


def verify_apk_checksum(candidate, apk, sums):
    expected = re.fullmatch(rf"([0-9a-f]{{64}}) [ *]{re.escape(candidate.apk_name)}\n?", sums.read_text())
    actual = digest(apk)
    require(expected and expected[1] == actual, "APK SHA-256 mismatch")
    return actual


def verify_checksums(release, apk, sums):
    require(digest(sums) == release.sums_sha256, "SHA256SUMS differs from the immutable asset")
    require(verify_apk_checksum(release, apk, sums) == release.apk_sha256, "APK SHA-256 mismatch")


def verify_badging(release, apk, badging):
    packages = [line for line in badging.splitlines() if line.startswith("package:")]
    require(len(packages) == 1, "Missing or ambiguous APK package identity")
    for key, value in (("name", APP), ("versionName", release.version), ("versionCode", str(release.code))):
        require(re.findall(rf" {key}='([^']*)'", packages[0]) == [value], f"Wrong APK {key}")
    with ZipFile(apk) as archive:
        libraries = archive.namelist()
        for abi in ABIS:
            require(libraries.count(f"lib/{abi}/libflux_uniffi.so") == 1, f"Missing or duplicate {abi} library")


def verify_signer(output):
    # Count all APK signer digest lines before validating their format. A source
    # stamp is separate from the APK signer.
    signer_digests = re.findall(
        r"^(?!Source Stamp Signer:? )[^\n]* certificate SHA-256 digest:[^\n]*$", output, re.M,
    )
    require(
        len(signer_digests) == 1 and re.fullmatch(
            rf"(?:Signer #[0-9]+:?|V3\.0 Signer:) certificate SHA-256 digest: {DEVELOPER_KEY}",
            signer_digests[0],
        ),
        "Wrong or ambiguous APK signer",
    )
    certificates = re.findall(r"-----BEGIN CERTIFICATE-----\s*(.*?)\s*-----END CERTIFICATE-----", output, re.S)
    matches = [
        der for pem in certificates
        if hashlib.sha256(der := base64.b64decode("".join(pem.split()), validate=True)).hexdigest() == DEVELOPER_KEY
    ]
    require(len(matches) == 1, "Unable to extract the verified developer certificate")
    return matches[0]


def signature_dir(release):
    return Path("metadata") / APP / "signatures" / str(release.code)


def extract_release(release, output):
    output.mkdir(parents=True)
    command(
        "gh", "release", "download", release.tag, "--repo", REPOSITORY, "--dir", output,
        "--pattern", release.apk_name, "--pattern", "SHA256SUMS",
    )
    apk = output / release.apk_name
    verify_checksums(release, apk, output / "SHA256SUMS")
    return extract_signatures(release, apk, output)


def extract_signatures(candidate, apk, output):
    build_tools = Path(os.environ["ANDROID_HOME"]) / "build-tools/37.0.0"
    verify_badging(candidate, apk, command(build_tools / "aapt", "dump", "badging", apk, text=True))
    certificate = verify_signer(command(
        build_tools / "apksigner", "verify", "--print-certs-pem", apk, text=True,
    ))
    # Pin the verifier used internally by fdroid signatures too.
    config = {"sdk_path": os.environ["ANDROID_HOME"], "apksigner": str(build_tools / "apksigner")}
    (output / "config.yml").write_text(json.dumps(config))
    command("fdroid", "signatures", apk.resolve(), cwd=output)
    directory = output / signature_dir(candidate)
    require((directory / "APKSigningBlock").is_file() and (directory / "APKSigningBlockOffset").is_file(),
            "fdroid signatures did not produce the required v2/v3 signature")
    # The official publisher uses this public certificate for v2/v3-only APKs.
    (directory / "signer-certificate.der").write_bytes(certificate)
    return signature_files(candidate, output)


def signature_files(release, root):
    directory = root / signature_dir(release)
    result = {}
    for path in directory.iterdir():
        require(
            not path.is_symlink() and path.is_file()
            and re.fullmatch(
                r"APKSigningBlock(?:Offset)?|signer-certificate\.der|differences\.json|"
                r"MANIFEST\.MF|[A-Za-z0-9_-]+\.(?:RSA|EC|DSA|SF)", path.name,
            ),
            "Unexpected file in extracted signature directory",
        )
        contents = path.read_bytes()
        require(contents, "Empty signature file")
        result[path.relative_to(root).as_posix()] = contents
    require(
        {"APKSigningBlock", "APKSigningBlockOffset", "signer-certificate.der"}
        <= {Path(path).name for path in result}
        and digest(directory / "signer-certificate.der") == DEVELOPER_KEY,
        "Incomplete signature files or wrong certificate",
    )
    return result


def replay_digest(signatures, unsigned, output):
    from apksigcopier import do_patch, exclude_meta

    require(unsigned and unsigned.is_file() and unsigned.stat().st_size > 0, "Missing F-Droid build APK")
    # Replay the exact files being submitted, as F-Droid publish does.
    do_patch(str(signatures), str(unsigned), str(output), v1_only=None, exclude=exclude_meta)
    return digest(output)


def verify_reproducibility(release, plan, unsigned, output):
    require(replay_digest(plan / signature_dir(release), unsigned, output) == release.apk_sha256,
             "F-Droid build with the published signatures differs from the immutable developer APK")


def verify_signed_candidate(candidate, signed, unsigned, output):
    apk = signed / candidate.apk_name
    expected = verify_apk_checksum(candidate, apk, signed / "SHA256SUMS")
    extract_signatures(candidate, apk, output)
    actual = replay_digest(output / signature_dir(candidate), unsigned, output / "replayed.apk")
    require(actual == expected,
            "F-Droid build with the candidate signatures differs from the APK to be published")
    return actual
