#!/usr/bin/env python3
"""Refresh the latest Zashboard distribution and bundled geodata snapshots."""
import argparse
import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path


PROJECT = Path(__file__).resolve().parent
ASSETS = PROJECT / "assets"
GEODATA = ASSETS / "geodata"
USER_AGENT = "luci-app-concord-asset-refresh"
MAX_DOWNLOAD = 180 * 1024 * 1024


def request(url, *, accept=None):
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    return urllib.request.Request(url, headers=headers)


def fetch_json(url):
    with urllib.request.urlopen(
        request(url, accept="application/vnd.github+json"), timeout=45
    ) as response:
        return json.load(response)


def download(url, path, limit=MAX_DOWNLOAD):
    total = 0
    digest = hashlib.sha256()
    with urllib.request.urlopen(request(url), timeout=120) as response, path.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise RuntimeError(f"Download exceeds the {limit}-byte limit: {url}")
            digest.update(chunk)
            output.write(chunk)
    if not total:
        raise RuntimeError(f"Downloaded an empty asset: {url}")
    return total, digest.hexdigest()


def release_asset(release, name):
    for asset in release.get("assets", []):
        if asset.get("name") == name:
            url = asset.get("browser_download_url", "")
            if not url.startswith("https://github.com/"):
                raise RuntimeError(f"Unexpected release asset URL for {name}")
            return asset
    raise RuntimeError(f"Release {release.get('tag_name')} lacks {name}")


def verify_sha_sidecar(name, sidecar, actual):
    fields = sidecar.read_text().strip().split()
    if (
        len(fields) != 2
        or fields[1].lstrip("*") != name
        or not re.fullmatch(r"[a-fA-F0-9]{64}", fields[0])
        or fields[0].lower() != actual
    ):
        raise RuntimeError(f"Upstream SHA256 verification failed for {name}")
    return fields[0].lower()


def verify_sri_sha512(path, integrity):
    if not integrity.startswith("sha512-"):
        raise RuntimeError("The npm registry did not provide a SHA-512 SRI digest")
    digest = base64.b64encode(hashlib.sha512(path.read_bytes()).digest()).decode("ascii")
    if digest != integrity.removeprefix("sha512-"):
        raise RuntimeError("The DB-IP npm package failed SRI verification")


def record_file(path, source, **metadata):
    return {
        "size": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "source": source,
        **metadata,
    }


def download_geodata(work):
    release = fetch_json(
        "https://api.github.com/repos/MetaCubeX/meta-rules-dat/releases/tags/latest"
    )
    release_assets = {}
    records = {}
    for name in ("geosite.dat", "geoip.metadb", "GeoLite2-ASN.mmdb"):
        asset = release_asset(release, name)
        sidecar = release_asset(release, name + ".sha256sum")
        target = work / name
        sidecar_path = work / (name + ".sha256sum")
        size, digest = download(asset["browser_download_url"], target)
        download(sidecar["browser_download_url"], sidecar_path, 4096)
        digest = verify_sha_sidecar(name, sidecar_path, digest)
        records[name] = record_file(target, asset["browser_download_url"])
        records[name]["size"] = size
        records[name]["sha256"] = digest
        release_assets[name] = asset

    geolite_commit = fetch_json(
        "https://api.github.com/repos/P3TERX/GeoLite.mmdb/commits/download"
    )
    commit = geolite_commit.get("sha", "")
    if not re.fullmatch(r"[a-fA-F0-9]{40}", commit):
        raise RuntimeError("Could not resolve the latest P3TERX GeoLite commit")
    country_name = "GeoLite2-Country.mmdb"
    country_url = (
        "https://raw.githubusercontent.com/P3TERX/GeoLite.mmdb/"
        f"{commit}/{country_name}"
    )
    country_path = work / country_name
    download(country_url, country_path)
    records[country_name] = record_file(country_path, country_url)

    npm = fetch_json("https://registry.npmjs.org/dbip-city-lite/latest")
    city_version = npm.get("version", "")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", city_version):
        raise RuntimeError("Invalid dbip-city-lite version from npm registry")
    npm_tarball_url = npm.get("dist", {}).get("tarball", "")
    npm_integrity = npm.get("dist", {}).get("integrity", "")
    npm_tarball = work / f"dbip-city-lite-{city_version}.tgz"
    _, npm_sha256 = download(npm_tarball_url, npm_tarball)
    verify_sri_sha512(npm_tarball, npm_integrity)
    city_name = "dbip-city-lite.mmdb.gz"
    city_path = work / city_name
    with tarfile.open(npm_tarball, "r:gz") as archive:
        member = archive.getmember(f"package/{city_name}")
        stream = archive.extractfile(member)
        if stream is None or not member.isfile():
            raise RuntimeError("The latest dbip-city-lite package lacks its database")
        with city_path.open("wb") as output:
            shutil.copyfileobj(stream, output)
    with gzip.open(city_path, "rb") as city_data:
        if not city_data.read(16):
            raise RuntimeError("The DB-IP City Lite gzip asset is empty")
    records[city_name] = record_file(
        city_path,
        npm_tarball_url,
        package_version=city_version,
        package_integrity=npm_integrity,
        package_sha256=npm_sha256,
        license=npm.get("license", ""),
    )

    manifest = {
        "schema": 1,
        "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "core_geo": {
            "repository": "MetaCubeX/meta-rules-dat",
            "release": release.get("tag_name", "latest"),
            "published_at": release.get("published_at", ""),
        },
        "geolite": {
            "repository": "P3TERX/GeoLite.mmdb",
            "commit": commit,
            "updated_at": geolite_commit.get("commit", {}).get("committer", {}).get("date", ""),
            "license": "CC-BY-SA-4.0",
        },
        "dbip_city": {
            "package": "dbip-city-lite",
            "version": city_version,
            "license": npm.get("license", ""),
            "integrity": npm_integrity,
        },
        "files": records,
    }
    sums = "".join(
        f"{value['sha256']}  {name}\n" for name, value in records.items()
    )
    return manifest, sums


def update_zashboard(work):
    release = fetch_json("https://api.github.com/repos/Starfie1d1272/zashboard/releases/latest")
    tag = release.get("tag_name", "")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise RuntimeError(f"Unexpected latest Zashboard tag: {tag!r}")
    asset = release_asset(release, "dist-no-fonts.zip")
    asset_path = work / "zashboard-latest.zip"
    size, digest = download(asset["browser_download_url"], asset_path)
    expected = asset.get("digest", "")
    if expected:
        if not expected.startswith("sha256:") or expected.removeprefix("sha256:") != digest:
            raise RuntimeError("Zashboard release asset digest verification failed")
    else:
        raise RuntimeError("Latest Zashboard release does not expose an asset SHA-256 digest")
    with zipfile.ZipFile(asset_path) as archive:
        if "dist/index.html" not in archive.namelist():
            raise RuntimeError("Zashboard release archive lacks dist/index.html")
        if archive.testzip() is not None:
            raise RuntimeError("Zashboard release archive failed CRC validation")
    metadata = {
        "repository": "Starfie1d1272/zashboard",
        "tag": tag,
        "published_at": release.get("published_at", ""),
        "asset": asset["name"],
        "source": asset["browser_download_url"],
        "size": size,
        "sha256": digest,
    }
    license_request = request("https://raw.githubusercontent.com/Starfie1d1272/zashboard/main/LICENSE")
    with urllib.request.urlopen(license_request, timeout=30) as response:
        license_text = response.read(64 * 1024 + 1)
    if not license_text or len(license_text) > 64 * 1024:
        raise RuntimeError("Invalid Zashboard LICENSE response")
    return asset_path, metadata, license_text


def verify_current():
    manifest = json.loads((GEODATA / "manifest.json").read_text())
    for name, metadata in manifest["files"].items():
        path = GEODATA / name
        if not path.is_file() or path.stat().st_size != metadata["size"]:
            raise RuntimeError(f"Geodata asset missing or size mismatch: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != metadata["sha256"]:
            raise RuntimeError(f"Geodata SHA-256 mismatch: {name}")
    dashboard = json.loads((ASSETS / "zashboard.json").read_text())
    archive = ASSETS / "zashboard-latest.zip"
    if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != dashboard["sha256"]:
        raise RuntimeError("Zashboard archive is missing or its SHA-256 is invalid")
    return manifest, dashboard


def refresh():
    ASSETS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="concord-assets-") as directory:
        work = Path(directory)
        geodata_manifest, sums = download_geodata(work)
        zashboard_path, zashboard_manifest, zashboard_license = update_zashboard(work)
        GEODATA.mkdir(parents=True, exist_ok=True)
        for name in geodata_manifest["files"]:
            os.replace(work / name, GEODATA / name)
        (GEODATA / "manifest.json.tmp").write_text(json.dumps(geodata_manifest, indent=2) + "\n")
        (GEODATA / "SHA256SUMS.tmp").write_text(sums)
        os.replace(GEODATA / "manifest.json.tmp", GEODATA / "manifest.json")
        os.replace(GEODATA / "SHA256SUMS.tmp", GEODATA / "SHA256SUMS")
        os.replace(zashboard_path, ASSETS / "zashboard-latest.zip")
        (ASSETS / "zashboard.json.tmp").write_text(json.dumps(zashboard_manifest, indent=2) + "\n")
        os.replace(ASSETS / "zashboard.json.tmp", ASSETS / "zashboard.json")
        (ASSETS / "zashboard-LICENSE.tmp").write_bytes(zashboard_license)
        os.replace(ASSETS / "zashboard-LICENSE.tmp", ASSETS / "zashboard-LICENSE")
    return verify_current()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Verify the currently bundled release assets without downloading")
    options = parser.parse_args()
    try:
        geo, zashboard = verify_current() if options.verify else refresh()
    except (OSError, ValueError, KeyError, urllib.error.URLError, RuntimeError, tarfile.TarError) as error:
        raise SystemExit(f"Asset refresh failed: {error}")
    verb = "verified" if options.verify else "refreshed"
    print(f"Latest assets {verb}: Zashboard {zashboard['tag']}, GeoX {geo['core_geo']['release']}, DB-IP City {geo['dbip_city']['version']}")
