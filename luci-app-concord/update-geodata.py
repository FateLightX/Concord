#!/usr/bin/env python3
"""Refresh the bundled Concord and Zashboard geodata from current upstream releases."""
import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


PROJECT = Path(__file__).resolve().parent
DESTINATION = PROJECT / "assets/geodata"
MAX_DOWNLOAD = 160 * 1024 * 1024
USER_AGENT = "luci-app-concord-geodata-builder"


def download(url, destination, limit=MAX_DOWNLOAD):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    total = 0
    digest = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=90) as response, destination.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise RuntimeError(f"Download exceeds {limit} bytes: {url}")
            digest.update(chunk)
            output.write(chunk)
    if total == 0:
        raise RuntimeError(f"Empty download: {url}")
    return total, digest.hexdigest()


def fetch_json(url):
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def verify_maxmind_sha(asset_name, sidecar_path, actual_sha):
    contents = sidecar_path.read_text().strip()
    fields = contents.split()
    if len(fields) != 2 or fields[1].lstrip("*") != asset_name:
        raise RuntimeError(f"Unexpected SHA256SUMS entry for {asset_name}")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", fields[0]):
        raise RuntimeError(f"Invalid upstream SHA256 for {asset_name}")
    expected = fields[0].lower()
    if actual_sha != expected:
        raise RuntimeError(f"SHA-256 mismatch for {asset_name}")
    return expected


def verify_dbip_integrity(tarball_path, integrity):
    if not integrity.startswith("sha512-"):
        raise RuntimeError("DB-IP package did not provide an SHA-512 SRI digest")
    digest = hashlib.sha512(tarball_path.read_bytes()).digest()
    expected = base64.b64encode(digest).decode("ascii")
    if expected != integrity.removeprefix("sha512-"):
        raise RuntimeError("DB-IP npm package integrity verification failed")


def verify_current_assets():
    manifest_path = DESTINATION / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    for name, metadata in manifest["files"].items():
        path = DESTINATION / name
        if not path.is_file():
            raise RuntimeError(f"Missing geodata input: {path}")
        data = path.read_bytes()
        if len(data) != metadata["size"]:
            raise RuntimeError(f"Size mismatch for {name}")
        if hashlib.sha256(data).hexdigest() != metadata["sha256"]:
            raise RuntimeError(f"SHA-256 mismatch for {name}")
    sums = DESTINATION / "SHA256SUMS"
    if not sums.is_file():
        raise RuntimeError("Missing geodata SHA256SUMS")
    return manifest


def refresh():
    DESTINATION.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="concord-geodata-") as temporary:
        temp = Path(temporary)

        core_release = fetch_json(
            "https://api.github.com/repos/MetaCubeX/meta-rules-dat/releases/tags/latest"
        )
        core_assets = {asset["name"]: asset for asset in core_release.get("assets", [])}
        core_files = ("geosite.dat", "geoip.metadb", "GeoLite2-ASN.mmdb")
        file_metadata = {}
        for name in core_files:
            asset = core_assets.get(name)
            checksum = core_assets.get(name + ".sha256sum")
            if not asset or not checksum:
                raise RuntimeError(f"Latest MetaCubeX release lacks {name} or its checksum")
            data_path = temp / name
            checksum_path = temp / (name + ".sha256sum")
            size, actual = download(asset["browser_download_url"], data_path)
            download(checksum["browser_download_url"], checksum_path, limit=4096)
            expected = verify_maxmind_sha(name, checksum_path, actual)
            file_metadata[name] = {
                "size": size,
                "sha256": expected,
                "source": asset["browser_download_url"],
            }

        geolite_commit = fetch_json(
            "https://api.github.com/repos/P3TERX/GeoLite.mmdb/commits/download"
        )
        commit = geolite_commit.get("sha", "")
        if not re.fullmatch(r"[a-fA-F0-9]{40}", commit):
            raise RuntimeError("Could not resolve the latest GeoLite data commit")
        country_name = "GeoLite2-Country.mmdb"
        country_url = (
            "https://raw.githubusercontent.com/P3TERX/GeoLite.mmdb/"
            f"{commit}/{country_name}"
        )
        country_path = temp / country_name
        size, sha = download(country_url, country_path)
        file_metadata[country_name] = {
            "size": size,
            "sha256": sha,
            "source": country_url,
        }

        npm = fetch_json("https://registry.npmjs.org/dbip-city-lite/latest")
        version = npm.get("version", "")
        tarball_url = npm.get("dist", {}).get("tarball", "")
        integrity = npm.get("dist", {}).get("integrity", "")
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise RuntimeError("Invalid latest dbip-city-lite version")
        tarball_path = temp / f"dbip-city-lite-{version}.tgz"
        _, tar_sha = download(tarball_url, tarball_path)
        verify_dbip_integrity(tarball_path, integrity)
        city_name = "dbip-city-lite.mmdb.gz"
        with tarfile.open(tarball_path, "r:gz") as archive:
            member = archive.getmember("package/" + city_name)
            source = archive.extractfile(member)
            if source is None:
                raise RuntimeError("DB-IP package lacks the city database")
            city_path = temp / city_name
            with city_path.open("wb") as output:
                shutil.copyfileobj(source, output)
        with gzip.open(city_path, "rb") as city_data:
            city_data.read(32)
        size, sha = city_path.stat().st_size, hashlib.sha256(city_path.read_bytes()).hexdigest()
        file_metadata[city_name] = {
            "size": size,
            "sha256": sha,
            "source": tarball_url,
            "package_version": version,
            "package_integrity": integrity,
            "package_sha256": tar_sha,
            "license": npm.get("license", ""),
        }

        manifest = {
            "schema": 1,
            "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "core_geo": {
                "repository": "MetaCubeX/meta-rules-dat",
                "release": core_release.get("tag_name", "latest"),
                "published_at": core_release.get("published_at", ""),
            },
            "geolite": {
                "repository": "P3TERX/GeoLite.mmdb",
                "commit": commit,
                "updated_at": geolite_commit.get("commit", {}).get("committer", {}).get("date", ""),
                "license": "CC-BY-SA-4.0",
            },
            "dbip_city": {
                "package": "dbip-city-lite",
                "version": version,
                "license": npm.get("license", ""),
                "integrity": integrity,
            },
            "files": file_metadata,
        }
        sums = "".join(
            f"{metadata['sha256']}  {name}\n" for name, metadata in file_metadata.items()
        )
        for name in file_metadata:
            os.replace(temp / name, DESTINATION / name)
        (DESTINATION / "manifest.json.tmp").write_text(json.dumps(manifest, indent=2) + "\n")
        os.replace(DESTINATION / "manifest.json.tmp", DESTINATION / "manifest.json")
        (DESTINATION / "SHA256SUMS.tmp").write_text(sums)
        os.replace(DESTINATION / "SHA256SUMS.tmp", DESTINATION / "SHA256SUMS")
    return verify_current_assets()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Verify the checked-in geodata snapshot without downloading")
    args = parser.parse_args()
    try:
        manifest = verify_current_assets() if args.verify else refresh()
    except (OSError, ValueError, KeyError, urllib.error.URLError, RuntimeError, tarfile.TarError) as error:
        raise SystemExit(f"Geodata refresh failed: {error}")
    print(
        "Geodata snapshot verified"
        if args.verify
        else "Geodata snapshot refreshed",
        manifest["updated_at"],
        "from MetaCubeX release",
        manifest["core_geo"]["release"],
    )
