#!/usr/bin/env python3
"""Fetch the latest OpenWrt-musl Concord core from a compiled app release package."""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import tarfile
import tempfile
import urllib.error
import urllib.request
import zlib
from pathlib import Path


PROJECT = Path(__file__).resolve().parent
BUILD = PROJECT / "build"
REPOSITORY = "user-7392/nikki-concord"
API = f"https://api.github.com/repos/{REPOSITORY}"
USER_AGENT = "luci-app-concord-core-import"
MAX_PACKAGE = 96 * 1024 * 1024
MAX_CORE = 96 * 1024 * 1024
ARCHES = {
    "aarch64-unknown-linux-musl": ("aarch64", 183, "aarch64", "aarch64_cortex-a53"),
    "x86_64-unknown-linux-musl": ("x86_64", 62, "x86_64", "x86_64"),
}


def request(url, accept=None):
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    return urllib.request.Request(url, headers=headers)


def fetch_json(url):
    with urllib.request.urlopen(
        request(url, "application/vnd.github+json"), timeout=40
    ) as response:
        return json.load(response)


def download(url, path, maximum):
    total = 0
    digest = hashlib.sha256()
    with urllib.request.urlopen(request(url), timeout=120) as response, path.open("wb") as output:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > maximum:
                raise RuntimeError(f"Asset exceeds {maximum} bytes")
            output.write(block)
            digest.update(block)
    if total == 0:
        raise RuntimeError("Downloaded an empty package asset")
    return total, digest.hexdigest()


def asset_map(release):
    return {asset.get("name"): asset for asset in release.get("assets", [])}


def read_tar_member(archive_bytes, member_name, *, gzip_outer=False):
    if gzip_outer:
        archive_bytes = gzip.decompress(archive_bytes)
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as archive:
        member = next((item for item in archive.getmembers() if item.name.lstrip("./") == member_name), None)
        if member is None or not member.isfile():
            raise RuntimeError(f"Package is missing {member_name}")
        stream = archive.extractfile(member)
        if stream is None:
            raise RuntimeError(f"Could not read {member_name}")
        return stream.read()


def package_payload(package, name, expected_version):
    if name.endswith(".ipk"):
        outer = gzip.decompress(package)
        with tarfile.open(fileobj=io.BytesIO(outer), mode="r:") as archive:
            control_member = next((entry for entry in archive.getmembers() if entry.name.endswith("control.tar.gz")), None)
            data_member = next((entry for entry in archive.getmembers() if entry.name.endswith("data.tar.gz")), None)
            if control_member is None or data_member is None:
                raise RuntimeError("IPK package lacks its control or data archive")
            control_stream = archive.extractfile(control_member)
            data_stream = archive.extractfile(data_member)
            if control_stream is None or data_stream is None:
                raise RuntimeError("Could not read the IPK control or data archive")
            control_archive = gzip.decompress(control_stream.read())
            data_archive = data_stream.read()
        with tarfile.open(fileobj=io.BytesIO(control_archive), mode="r:") as control:
            member = next((entry for entry in control.getmembers() if entry.name.endswith("control")), None)
            if member is None:
                raise RuntimeError("IPK control archive lacks control metadata")
            metadata = control.extractfile(member)
            if metadata is None:
                raise RuntimeError("Could not read IPK control metadata")
            fields = dict(line.split(": ", 1) for line in metadata.read().decode(errors="replace").splitlines() if ": " in line)
        if fields.get("Package") != "luci-app-nikki-concord" or fields.get("Version") != expected_version:
            raise RuntimeError("IPK package identity or version does not match the release tag")
        return data_archive
    if not name.endswith(".apk"):
        raise RuntimeError(f"Unsupported package archive {name}")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    control_archive = decoder.decompress(package)
    data_archive = decoder.unused_data
    if not control_archive or not data_archive:
        raise RuntimeError("APK control/data gzip members are incomplete")
    with tarfile.open(fileobj=io.BytesIO(control_archive), mode="r:") as control:
        metadata = control.extractfile(".PKGINFO")
        if metadata is None:
            raise RuntimeError("APK package lacks .PKGINFO")
        fields = dict(line.split(" = ", 1) for line in metadata.read().decode(errors="replace").splitlines() if " = " in line)
    if fields.get("pkgname") != "luci-app-nikki-concord" or fields.get("pkgver") != expected_version:
        raise RuntimeError("APK package identity or version does not match the release tag")
    return data_archive


def find_checksum_asset(assets):
    candidates = [name for name in assets if name.startswith("SHA256SUMS-") and name.endswith("-all")]
    if not candidates:
        raise RuntimeError("Release has no architecture-wide SHA256SUMS asset")
    return assets[sorted(candidates)[-1]]


def verify_package_checksum(release_assets, package_asset, package_sha):
    sums_asset = find_checksum_asset(release_assets)
    with urllib.request.urlopen(request(sums_asset["browser_download_url"]), timeout=40) as response:
        lines = response.read(1024 * 1024).decode("ascii").splitlines()
    for line in lines:
        fields = line.split()
        if len(fields) == 2 and fields[1].lstrip("*") == package_asset["name"]:
            if fields[0].lower() != package_sha:
                raise RuntimeError("Upstream app package checksum verification failed")
            return sums_asset["name"]
    raise RuntimeError("SHA256SUMS does not contain the selected architecture package")


def import_core(target, output_dir=BUILD):
    if target not in ARCHES:
        raise RuntimeError(f"Unsupported OpenWrt core target {target}")
    core_cpu, machine, tsnet_cpu, package_arch = ARCHES[target]
    release = fetch_json(API + "/releases/latest")
    version_tag = release.get("tag_name", "")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-r[0-9]+", version_tag):
        raise RuntimeError(f"Latest app package release tag is not supported: {version_tag!r}")
    package_version = version_tag.removeprefix("v")
    assets = asset_map(release)
    package_name = f"luci-app-nikki-concord-{package_version}_{package_arch}.ipk"
    package_asset = assets.get(package_name)
    if package_asset is None:
        package_name = f"luci-app-nikki-concord-{package_version}_{package_arch}.apk"
        package_asset = assets.get(package_name)
    if package_asset is None and package_arch == "aarch64_cortex-a53":
        package_name = f"luci-app-nikki-concord-{package_version}.apk"
        package_asset = assets.get(package_name)
    if package_asset is None:
        raise RuntimeError(f"Release {version_tag} has no binary package for {package_arch}")

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="concord-import-core-") as directory:
        temp = Path(directory)
        package_path = temp / package_asset["name"]
        package_size, package_sha = download(package_asset["browser_download_url"], package_path, MAX_PACKAGE)
        sums_name = verify_package_checksum(assets, package_asset, package_sha)
        data_archive = package_payload(package_path.read_bytes(), package_asset["name"], package_version)

        def read_payload(name):
            return read_tar_member(data_archive, name, gzip_outer=True)

        core_gzip = read_payload("usr/libexec/nikkic/concord.gz")
        if len(core_gzip) > MAX_CORE:
            raise RuntimeError("Concord core archive exceeds the download limit")
        executable = gzip.decompress(core_gzip)
        if (len(executable) < 64 or not executable.startswith(b"\x7fELF\x02\x01")
                or int.from_bytes(executable[18:20], "little") != machine):
            raise RuntimeError("Release Concord core ELF architecture does not match the requested target")
        phoff = int.from_bytes(executable[32:40], "little")
        phentsize = int.from_bytes(executable[54:56], "little")
        phnum = int.from_bytes(executable[56:58], "little")
        if phentsize < 56 or phoff + phentsize * phnum > len(executable):
            raise RuntimeError("Release Concord core has an invalid ELF program header table")
        interpreters = []
        for index in range(phnum):
            offset = phoff + phentsize * index
            kind = int.from_bytes(executable[offset:offset + 4], "little")
            if kind == 3:  # PT_INTERP
                file_offset = int.from_bytes(executable[offset + 8:offset + 16], "little")
                file_size = int.from_bytes(executable[offset + 32:offset + 40], "little")
                if file_offset + file_size > len(executable):
                    raise RuntimeError("Release Concord core has an invalid ELF interpreter segment")
                interpreters.append(executable[file_offset:file_offset + file_size])
        expected_interpreter = f"/lib/ld-musl-{core_cpu}.so.1\0".encode("ascii")
        if interpreters != [expected_interpreter]:
            raise RuntimeError("Release Concord core is not a dynamically linked OpenWrt musl executable")
        core_sha = hashlib.sha256(executable).hexdigest()
        core_revision = read_payload("usr/libexec/nikkic/core-revision").decode().strip()
        if core_sha != core_revision:
            raise RuntimeError("Packaged Concord core SHA256 does not match core-revision")
        core_version = read_payload("usr/libexec/nikkic/core-version").decode().strip()
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\+[0-9A-Za-z.-]+)?", core_version):
            raise RuntimeError(f"Invalid packaged Concord core version: {core_version!r}")
        tsnet_manifest = read_payload("usr/libexec/nikkic/tsnet-manifest").decode().split()
        if len(tsnet_manifest) != 4:
            raise RuntimeError("Upstream package has an invalid Tailscale manifest")
        tsnet_tag, manifest_cpu, library_sha, library_size = tsnet_manifest
        if (tsnet_tag != version_tag or manifest_cpu != tsnet_cpu
                or not re.fullmatch(r"[a-f0-9]{64}", library_sha)
                or not library_size.isdigit() or int(library_size) > MAX_CORE):
            raise RuntimeError("Upstream Tailscale manifest does not match the selected target")
        library_name = f"libconcord_tsnet-{tsnet_cpu}-{library_sha}.so"
        library_asset = assets.get(library_name)
        if library_asset is None:
            raise RuntimeError(f"Release {version_tag} lacks the core-pinned {library_name}")
        library_path = temp / library_name
        actual_library_size, actual_library_sha = download(library_asset["browser_download_url"], library_path, MAX_CORE)
        if actual_library_sha != library_sha or actual_library_size != int(library_size):
            raise RuntimeError("Upstream Tailscale library failed its core manifest hash check")
        library_bytes = library_path.read_bytes()
        if (not library_bytes.startswith(b"\x7fELF\x02\x01")
                or int.from_bytes(library_bytes[16:18], "little") != 3
                or int.from_bytes(library_bytes[18:20], "little") != machine
                or b"concord_openwrt_musl" not in library_bytes):
            raise RuntimeError("The pinned Tailscale library is not an OpenWrt musl shared ELF")

        source_info = {
            "repository": REPOSITORY,
            "release_tag": version_tag,
            "published_at": release.get("published_at", ""),
            "package_asset": package_asset["name"],
            "package_size": package_size,
            "package_sha256": package_sha,
            "checksums_asset": sums_name,
            "core_version": core_version,
            "core_sha256": core_revision,
            "core_source_revision": None,
            "tsnet_manifest": tsnet_tag,
            "tsnet_asset": library_name,
            "tsnet_sha256": library_sha,
            "tsnet_size": actual_library_size,
            "target": target,
        }
        outputs = {
            output_dir / "concord.gz": core_gzip,
            output_dir / "concord-log": read_payload("usr/libexec/nikkic-log"),
            output_dir / "concord.version": core_version.encode() + b"\n",
            output_dir / "concord.source-revision": b"unknown\n",
            output_dir / "concord-source.json": (json.dumps(source_info, indent=2) + "\n").encode(),
            output_dir / "concord.tsnet-manifest": read_payload("usr/libexec/nikkic/tsnet-manifest"),
            output_dir / "libconcord_tsnet.so": library_bytes,
        }
        for destination, data in outputs.items():
            temporary = destination.with_name(destination.name + ".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, destination)
    return source_info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=tuple(ARCHES))
    parser.add_argument("--output-dir", type=Path, default=BUILD, help="Directory for the imported core and matching assets")
    options = parser.parse_args()
    try:
        info = import_core(options.target, options.output_dir.resolve())
    except (OSError, ValueError, KeyError, urllib.error.URLError, RuntimeError, tarfile.TarError) as error:
        raise SystemExit(f"Core import failed: {error}")
    print(
        f"Imported Concord {info['core_version']} ({info['core_sha256'][:12]}) "
        f"from {info['release_tag']} for {info['target']}; bundled matching Tailscale library."
    )
