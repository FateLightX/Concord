#!/usr/bin/env python3
"""Build an unsigned APK (OpenWrt 25.12+) or IPK (OpenWrt/ImmortalWrt 23.05/24.10) package."""
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
from pathlib import Path

root = Path(sys.argv[1]).resolve()
destination = Path(sys.argv[2])
mtime = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
package = "luci-app-concord"
prefix = package + "-"
if not destination.name.startswith(prefix) or destination.suffix not in (".apk", ".ipk"):
    raise SystemExit(f"Expected {prefix}<version>[_<arch>].apk or .ipk")
version, _, arch = destination.stem.removeprefix(prefix).partition("_")
arch = arch or "aarch64_cortex-a53"
machines = {
    "aarch64_cortex-a53": 183,
    "aarch64_cortex-a72": 183,
    "aarch64_generic": 183,
    "x86_64": 62,
}
if not version or arch not in machines:
    raise SystemExit(f"Unsupported package version or architecture in {destination.name}")

core_dir = root / "usr/libexec/concord"
bundled = core_dir / "libconcord_tsnet.so"
if bundled.exists() or bundled.is_symlink():
    raise SystemExit("Tailscale is a separate download asset and must not be bundled")
manifest = core_dir / "tsnet-manifest"
if manifest.is_file():
    expected_cpu = "x86_64" if arch == "x86_64" else "aarch64"
    fields = manifest.read_text().split()
    if (len(fields) != 4 or fields[:2] != [f"v{version}", expected_cpu]
            or not re.fullmatch(r"[a-f0-9]{64}", fields[2])
            or not re.fullmatch(r"[1-9][0-9]{0,7}", fields[3])
            or int(fields[3]) > 64 * 1024 * 1024):
        raise SystemExit("Tailscale download metadata does not match the package version and architecture")

core = root / "usr/libexec/concord/concord"
core_stream = core.open("rb") if core.exists() else gzip.open(core.with_suffix(".gz"), "rb")
host_paths = re.compile(
    rb"/(?:Users/[^/\s\x00]+/|home/[^/\s\x00]+/\.(?:cargo|rustup)/"
    rb"|root/\.(?:cargo|rustup)/|(?:private/)?var/folders/|private/tmp/"
    rb"|opt/homebrew/|Library/Developer/|Applications/Xcode"
    rb"|tmp/concord-|(?:root|var/tmp)/nikki-r[0-9]+-release\.)"
)
core_binary_sha = None
with core_stream as executable, (root / "usr/libexec/concord-log").open("rb") as logger:
    for name, stream in (("Concord", executable), ("concord-log", logger)):
        header = stream.read(20)
        if not header.startswith(b"\x7fELF\x02\x01") or int.from_bytes(header[18:20], "little") != machines[arch]:
            raise SystemExit(f"{name} binary does not match package architecture {arch}")
        binary = stream.read()
        if os.fsencode(Path.home()) + b"/" in binary or host_paths.search(binary):
            raise SystemExit(f"{name} contains host paths. Rebuild with source path remapping before packaging.")
        if name == "Concord":
            core_binary_sha = hashlib.sha256(header + binary).hexdigest()

core_version = (core_dir / "core-version").read_text().strip()
core_revision = (core_dir / "core-revision").read_text().strip()
core_manifest = json.loads((core_dir / "core-manifest.json").read_text())
expected_cpu = "x86_64" if arch == "x86_64" else "aarch64"
source_revision = core_manifest.get("source_revision")
source_release = core_manifest.get("source_release")
source_release_tag = source_release.get("release_tag", "") if isinstance(source_release, dict) else ""
source_package_asset = source_release.get("package_asset", "") if isinstance(source_release, dict) else ""
source_package_arch = "x86_64" if arch == "x86_64" else "aarch64_cortex-a53"
source_package_matches_arch = (
    isinstance(source_package_asset, str)
    and (
        source_package_asset.endswith(f"_{source_package_arch}.ipk")
        or source_package_asset.endswith(f"_{source_package_arch}.apk")
        or (
            arch != "x86_64"
            and isinstance(source_release_tag, str)
            and source_package_asset == f"luci-app-nikki-concord-{source_release_tag.removeprefix('v')}.apk"
        )
    )
)
valid_source_revision = (
    source_revision is None
    or (isinstance(source_revision, str) and re.fullmatch(r"[a-f0-9]{40}", source_revision))
)
valid_source_release = (
    isinstance(source_release, dict)
    and source_release.get("repository") == "user-7392/nikki-concord"
    and isinstance(source_release_tag, str)
    and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-r[0-9]+", source_release_tag)
    and isinstance(source_package_asset, str)
    and source_package_asset.startswith(f"luci-app-nikki-concord-{source_release_tag.removeprefix('v')}")
    and source_package_matches_arch
    and isinstance(source_release.get("package_sha256"), str)
    and re.fullmatch(r"[a-f0-9]{64}", source_release["package_sha256"])
    and isinstance(source_release.get("checksums_asset"), str)
    and source_release.get("checksums_asset", "").startswith("SHA256SUMS-")
    and source_release.get("checksums_asset", "").endswith("-all")
)
if (not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\+[0-9A-Za-z.-]+)?", core_version)
        or core_revision != core_binary_sha
        or core_manifest.get("version") != core_version
        or core_manifest.get("sha256") != core_binary_sha
        or core_manifest.get("target_cpu") != expected_cpu
        or not valid_source_revision
        or (source_revision is None and not valid_source_release)):
    raise SystemExit("Concord version manifest does not match the packaged core binary")
depends = [
    "luci-base",
    "rpcd-mod-ucode",
    "ucode-mod-uci",
    "ca-bundle",
    "curl",
    "yq",
    "busybox",
    "ip-full",
    "jsonfilter",
    "firewall4",
    "nftables-json",
    "kmod-inet-diag",
    "kmod-nft-socket",
    "kmod-nft-tproxy",
    "kmod-tun",
    "kmod-dummy",
]
installed_size = sum(p.stat().st_size for p in root.rglob("*") if not p.is_symlink() and p.is_file())
pkgdesc = "Concord - LuCI service with the Concord core"
project = Path(__file__).resolve().parent
hook = (project / "files/post-install.sh").read_bytes()
firewall = (project / "files/firewall-register.sh").read_bytes()


def metadata(info):
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = mtime
    return info


if destination.suffix == ".apk":
    def package_entry(info):
        info = metadata(info)
        if info.isfile():
            value = (root / info.name).read_bytes()
        elif info.issym():
            value = info.linkname.encode()
        else:
            return info
        info.pax_headers["APK-TOOLS.checksum.SHA1"] = hashlib.sha1(value).hexdigest()
        return info

    payload = io.BytesIO()
    with gzip.GzipFile(fileobj=payload, mode="wb", mtime=mtime) as compressed:
        with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            for item in sorted(root.iterdir()):
                tar.add(item, arcname=item.name, filter=package_entry)
    data = payload.getvalue()
    info = "\n".join([
        f"pkgname = {package}",
        f"pkgver = {version}",
        f"pkgdesc = {pkgdesc}",
        "url = https://github.com/FateLightX/Concord",
        f"arch = {arch}",
        "license = GPL-3.0-or-later",
        f"size = {installed_size}",
        *[f"depend = {dep}" for dep in depends],
        f"datahash = {hashlib.sha256(data).hexdigest()}",
        "",
    ]).encode()

    def control_entry(name, content, mode):
        entry = metadata(tarfile.TarInfo(name))
        entry.size = len(content)
        entry.mode = mode
        return entry.tobuf(format=tarfile.USTAR_FORMAT) + content + b"\0" * (-len(content) % 512)

    upgrade_hook = hook.replace(b"#!/bin/sh\n", b"#!/bin/sh\nCONCORD_PACKAGE_UPGRADE=1\n", 1)
    disable_boot_hook = b"""#!/bin/sh
[ -z "${IPKG_INSTROOT:-}" ] && [ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0
/etc/init.d/concord stop_for_removal || exit $?
/etc/init.d/concord disable || exit $?
/etc/concord/scripts/cn-bypass.sh schedule off >/dev/null
"""
    unregister = firewall.replace(b"#!/bin/sh\n", b"""#!/bin/sh
CONCORD_REMOVE_FIREWALL=1
if [ -z "${IPKG_INSTROOT:-}" ] && [ "${IPKG_NO_SCRIPT:-0}" != 1 ] &&
    [ -x /etc/init.d/ucitrack ]; then
    trap '/etc/init.d/ucitrack reload >/dev/null 2>&1 || :' EXIT
fi
""", 1)
    control_payload = b"".join([
        control_entry(".PKGINFO", info, 0o644),
        control_entry(".post-install", hook, 0o755),
        control_entry(".post-upgrade", upgrade_hook, 0o755),
        control_entry(".pre-deinstall", disable_boot_hook, 0o755),
        control_entry(".post-deinstall", unregister, 0o755),
    ])
    destination.write_bytes(gzip.compress(control_payload, mtime=mtime) + data)
else:
    def add_bytes(tar, name, content, mode):
        entry = metadata(tarfile.TarInfo(name))
        entry.size = len(content)
        entry.mode = mode
        tar.addfile(entry, io.BytesIO(content))

    data_buf = io.BytesIO()
    with gzip.GzipFile(fileobj=data_buf, mode="wb", mtime=mtime) as gz:
        with tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as tar:
            for item in sorted(root.iterdir()):
                tar.add(item, arcname="./" + item.name, filter=metadata)
    data_tgz = data_buf.getvalue()

    control = "\n".join([
        f"Package: {package}",
        f"Version: {version}",
        f"Depends: {', '.join(depends)}",
        "Section: luci",
        f"Architecture: {arch}",
        f"Installed-Size: {installed_size}",
        f"Description: {pkgdesc}",
        "",
    ]).encode()

    conffiles = "\n".join(
        "/" + rel
        for rel in (
            "etc/config/concord",
            "etc/concord/mixin.yaml",
            "etc/concord/profiles/default.yaml",
        )
        if (root / rel).is_file()
    ).encode() + b"\n"

    preinst = b"""#!/bin/sh
[ -z "${IPKG_INSTROOT:-}" ] && [ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0
if [ "${1:-}" = "upgrade" ] || [ -x /etc/concord/scripts/health.sh ]; then
    : > /tmp/.concord-opkg-upgrade
fi
"""
    postinst = hook.replace(
        b'[ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0\n',
        b"""[ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0
if [ -f /tmp/.concord-opkg-upgrade ]; then
    rm -f /tmp/.concord-opkg-upgrade
    CONCORD_PACKAGE_UPGRADE=1
fi
""",
        1,
    )
    prerm = b"""#!/bin/sh
[ -z "${IPKG_INSTROOT:-}" ] && [ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0
[ "${1:-}" = "remove" ] || exit 0
/etc/init.d/concord stop_for_removal || exit $?
/etc/init.d/concord disable || exit $?
/etc/concord/scripts/cn-bypass.sh schedule off >/dev/null
"""
    postrm = firewall.replace(
        b"#!/bin/sh\n",
        b"""#!/bin/sh
[ -z "${IPKG_INSTROOT:-}" ] && [ "${IPKG_NO_SCRIPT:-0}" != 1 ] || exit 0
[ "${1:-}" = "remove" ] || exit 0
CONCORD_REMOVE_FIREWALL=1
if [ -x /etc/init.d/ucitrack ]; then
    trap '/etc/init.d/ucitrack reload >/dev/null 2>&1 || :' EXIT
fi
""",
        1,
    )

    control_buf = io.BytesIO()
    with gzip.GzipFile(fileobj=control_buf, mode="wb", mtime=mtime) as gz:
        with tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as tar:
            add_bytes(tar, "./control", control, 0o644)
            add_bytes(tar, "./conffiles", conffiles, 0o644)
            add_bytes(tar, "./preinst", preinst, 0o755)
            add_bytes(tar, "./postinst", postinst, 0o755)
            add_bytes(tar, "./prerm", prerm, 0o755)
            add_bytes(tar, "./postrm", postrm, 0o755)
    control_tgz = control_buf.getvalue()

    outer_buf = io.BytesIO()
    with gzip.GzipFile(fileobj=outer_buf, mode="wb", mtime=mtime) as gz:
        with tarfile.open(fileobj=gz, mode="w|", format=tarfile.GNU_FORMAT) as tar:
            add_bytes(tar, "./debian-binary", b"2.0\n", 0o644)
            add_bytes(tar, "./control.tar.gz", control_tgz, 0o644)
            add_bytes(tar, "./data.tar.gz", data_tgz, 0o644)
    destination.write_bytes(outer_buf.getvalue())
