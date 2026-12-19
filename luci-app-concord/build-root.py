#!/usr/bin/env python3
"""Stage the Concord OpenWrt package from its local sources."""
import argparse
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

project = Path(__file__).resolve().parent
bundled_core_version = project / "build/concord.version"
default_core_version = (
    bundled_core_version.read_text().strip()
    if bundled_core_version.is_file()
    else (project / "core/version").read_text().strip()
)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("root", type=Path)
parser.add_argument("--direct-core", action="store_true", help="Install an executable core for persistent storage")
parser.add_argument("--cpu", choices=("aarch64", "x86_64"), default="aarch64", help="CPU for the package's executables")
parser.add_argument("--core", type=Path, default=project / "build/concord.gz", help="Gzip-compressed Concord executable")
parser.add_argument("--core-version", help="Version string for the bundled Concord core")
parser.add_argument("--refresh-assets", action="store_true", help="Download the latest Zashboard and GeoIP/GeoSite data before staging")
args = parser.parse_args()
if args.core_version is None:
    version_file = args.core.with_name("concord.version")
    args.core_version = version_file.read_text().strip() if version_file.is_file() else default_core_version
if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\+[0-9A-Za-z.-]+)?", args.core_version):
    parser.error("--core-version must be an upstream version such as 0.1.0+3")
if args.refresh_assets:
    subprocess.run([sys.executable, str(project / "update-assets.py")], check=True)

geodata_source = project / "assets/geodata"
geodata_manifest = json.loads((geodata_source / "manifest.json").read_text())
if geodata_manifest.get("schema") != 1:
    raise SystemExit("Unsupported bundled geodata manifest schema")
required_geodata = {
    "geosite.dat", "geoip.metadb", "GeoLite2-ASN.mmdb",
    "GeoLite2-Country.mmdb", "dbip-city-lite.mmdb.gz",
}
if set(geodata_manifest.get("files", {})) != required_geodata:
    raise SystemExit("Bundled geodata manifest does not list the expected latest datasets")
for name, metadata in geodata_manifest["files"].items():
    asset = geodata_source / name
    if not asset.is_file() or asset.stat().st_size != metadata.get("size"):
        raise SystemExit(f"Bundled geodata size mismatch: {name}")
    if hashlib.sha256(asset.read_bytes()).hexdigest() != metadata.get("sha256"):
        raise SystemExit(f"Bundled geodata SHA256 mismatch: {name}")

zashboard_archive = project / "assets/zashboard-latest.zip"
zashboard_manifest = json.loads((project / "assets/zashboard.json").read_text())
if (not zashboard_archive.is_file()
        or zashboard_archive.stat().st_size != zashboard_manifest.get("size")
        or hashlib.sha256(zashboard_archive.read_bytes()).hexdigest() != zashboard_manifest.get("sha256")):
    raise SystemExit("Bundled latest Zashboard archive does not match its release manifest")

root = args.root.resolve()
if root.exists():
    raise SystemExit(f"Destination already exists: {root}")
root.mkdir(parents=True)


def put(path, data, mode=0o644):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        target.write_text(data)
    elif isinstance(data, bytes):
        target.write_bytes(data)
    else:
        shutil.copyfile(data, target)
    target.chmod(mode)


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError(f"Unexpected upstream source around {old!r}")
    return text.replace(old, new, 1)


put("etc/config/concord", project / "files/concord.conf", 0o600)
put("etc/init.d/concord", project / "files/concord.init", 0o755)
put("etc/concord/ucode/subscription-metadata.uc", project / "files/subscription-metadata.uc")
put("etc/concord/scripts/cron.sh", project / "files/cron.sh")

for name in ("geoip_cn.nft", "geoip6_cn.nft"):
    put(f"usr/share/concord/cn-bypass/{name}", project / "files/cn-bypass" / name)

for name in ("debug.sh", "include.sh"):
    put(f"etc/concord/scripts/{name}", project / "files" / name, 0o755)
for name in ("hijack.ut", "include.uc", "mixin.uc"):
    put(f"etc/concord/ucode/{name}", project / "files" / name, 0o755)
put("etc/concord/ucode/hijack-guard.ut", project / "files/hijack-guard.ut", 0o755)
put("etc/concord/mixin.yaml", project / "files/mixin.yaml")
put("etc/concord/profiles/default.yaml", project / "files/default.yaml", 0o600)
for directory in ("subscriptions", "run/core/providers/rule", "run/core/providers/proxy"):
    (root / "etc/concord" / directory).mkdir(parents=True, exist_ok=True)
put("etc/hotplug.d/net/99-concord", project / "files/hotplug-net.sh", 0o755)
put("etc/uci-defaults/99_init_concord", project / "files/first-boot.sh", 0o755)
put("etc/uci-defaults/99_firewall_concord", project / "files/firewall-register.sh", 0o755)
put("etc/concord/scripts/first-boot.sh", project / "files/first-boot.sh", 0o755)
put("etc/concord/scripts/reload-on-apply.sh", project / "files/reload-on-apply.sh", 0o755)
put("usr/share/ucitrack/luci-app-concord.json", json.dumps({
    "config": "concord",
    "exec": "/etc/concord/scripts/reload-on-apply.sh",
}) + "\n")
put("etc/concord/scripts/firewall-register.sh", project / "files/firewall-register.sh", 0o755)
put("etc/concord/scripts/firewall_include.sh", project / "files/firewall-include.sh", 0o755)
put("lib/upgrade/keep.d/concord", project / "files/concord.keep")
put("etc/concord/scripts/core.sh", project / "files/core.sh", 0o755)
put("etc/concord/scripts/health.sh", project / "files/health.sh", 0o755)
put("etc/concord/scripts/update-dashboard.sh", project / "files/update-dashboard.sh", 0o755)
put("etc/concord/scripts/upgrade.sh", project / "files/upgrade.sh", 0o755)
put("etc/concord/scripts/cn-bypass.sh", project / "files/cn-bypass.sh", 0o755)
core = args.core
core_dir = "usr/libexec/concord"
binary = gzip.decompress(core.read_bytes())
if args.direct_core:
    put(f"{core_dir}/concord", binary, 0o755)
else:
    put(f"{core_dir}/concord.gz", core)
core_digest = hashlib.sha256(binary).hexdigest()
core_source_info_path = core.with_name("concord-source.json")
core_source_info = json.loads(core_source_info_path.read_text()) if core_source_info_path.is_file() else None
core_source_revision = (project / "core/upstream-revision").read_text().strip()
source_release = None
if core_source_info is not None:
    target_cpu = {"aarch64": "aarch64-unknown-linux-musl", "x86_64": "x86_64-unknown-linux-musl"}[args.cpu]
    if (core_source_info.get("core_version") != args.core_version
            or core_source_info.get("core_sha256") != core_digest
            or core_source_info.get("target") != target_cpu):
        raise SystemExit("Fetched Concord release metadata does not match the selected core, version, and CPU")
    release_tag = core_source_info.get("release_tag", "")
    package_sha = core_source_info.get("package_sha256", "")
    package_name = core_source_info.get("package_asset", "")
    checksums_name = core_source_info.get("checksums_asset", "")
    package_arch = {"aarch64": "aarch64_cortex-a53", "x86_64": "x86_64"}[args.cpu]
    package_for_arch = (
        package_name.endswith(f"_{package_arch}.ipk")
        or package_name.endswith(f"_{package_arch}.apk")
        or (args.cpu == "aarch64" and package_name == f"luci-app-nikki-concord-{release_tag.removeprefix('v')}.apk")
    )
    package_name_matches_release = (
        package_name.startswith(f"luci-app-nikki-concord-{release_tag.removeprefix('v')}_")
        or (args.cpu == "aarch64" and package_name == f"luci-app-nikki-concord-{release_tag.removeprefix('v')}.apk")
    )
    if (
        not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-r[0-9]+", release_tag)
        or not re.fullmatch(r"[a-f0-9]{64}", package_sha)
        or not package_name_matches_release
        or not package_for_arch
        or not checksums_name.startswith("SHA256SUMS-")
        or not checksums_name.endswith("-all")
    ):
        raise SystemExit("Fetched Concord release provenance is incomplete or invalid")
    upstream_revision = core_source_info.get("core_source_revision")
    if upstream_revision is not None:
        if not re.fullmatch(r"[a-f0-9]{40}", upstream_revision):
            raise SystemExit("Fetched Concord source revision is invalid")
        core_source_revision = upstream_revision
    else:
        core_source_revision = None
    source_release = {
        "repository": core_source_info.get("repository"),
        "release_tag": release_tag,
        "package_asset": package_name,
        "package_sha256": package_sha,
        "checksums_asset": checksums_name,
    }
put(f"{core_dir}/core-revision", core_digest + "\n")
put(f"{core_dir}/core-version", args.core_version + "\n")
core_manifest = {
    "version": args.core_version,
    "source": "https://github.com/concord-net/concord",
    "source_revision": core_source_revision,
    "sha256": core_digest,
    "target_cpu": args.cpu,
}
if source_release is not None:
    core_manifest["source_release"] = source_release
put(f"{core_dir}/core-manifest.json", json.dumps(core_manifest) + "\n")
core_geodata_names = {
    "geosite.dat": "GeoSite.dat",
    "geoip.metadb": "geoip.metadb",
    "GeoLite2-ASN.mmdb": "ASN.mmdb",
}
core_geodata_sums = []
for source_name, installed_name in core_geodata_names.items():
    source_path = geodata_source / source_name
    digest = geodata_manifest["files"][source_name]["sha256"]
    put(f"usr/share/concord/geodata/{installed_name}", source_path)
    core_geodata_sums.append(f"{digest}  {installed_name}")
put("usr/share/concord/geodata/SHA256SUMS", "\n".join(core_geodata_sums) + "\n")
put("usr/share/concord/geodata/manifest.json", json.dumps({
    "core_geo": geodata_manifest["core_geo"],
    "geolite": geodata_manifest["geolite"],
    "files": {
        installed_name: geodata_manifest["files"][source_name]
        for source_name, installed_name in core_geodata_names.items()
    },
}) + "\n")
put("usr/share/concord/geodata/LICENSE-MetaCubeX-GPL-3.0", geodata_source / "LICENSE-MetaCubeX-GPL-3.0")
put("usr/share/concord/geodata/THIRD_PARTY_NOTICES.md", geodata_source / "THIRD_PARTY_NOTICES.md")
if core_source_info is not None:
    put("usr/libexec/concord-log", core.with_name("concord-log"), 0o755)
else:
    zig = shutil.which("zig")
    if zig is None:
        raise SystemExit("Install Zig to build the bounded log writer.")
    with tempfile.TemporaryDirectory() as tmp:
        log_writer = Path(tmp) / "concord-log"
        subprocess.run(
            [zig, "cc", "-target", f"{args.cpu}-linux-musl", "-static", "-Os", "-s",
             f"-ffile-prefix-map={project}=/build",
             str(project / "files/bounded-log.c"), "-o", str(log_writer)],
            check=True,
        )
        put("usr/libexec/concord-log", log_writer, 0o755)
put("usr/share/licenses/luci-app-concord/LICENSE", project.parent / "LICENSE")


def minify_js(text: str) -> str:
    # Safe zero-dependency JS minifier: strips comments, blank lines, and redundant horizontal spaces
    # outside strings/template literals/regex literals while preserving newlines (zero ASI risk).
    out = []
    i = 0
    n = len(text)
    in_str = ""
    prev_sig = ""
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = ""
                prev_sig = ch
            i += 1
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        # Block comment /* ... */
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                break
            out.append(" ")
            i = end + 2
            continue
        # Line comment // ...
        if ch == "/" and i + 1 < n and text[i + 1] == "/" and (i == 0 or text[i - 1] in " \t\n;{}()"):
            end = text.find("\n", i + 2)
            if end < 0:
                break
            i = end
            continue
        # Regex literal /.../flags (appears after operator/delimiter, never after identifier/number/)/])
        if ch == "/" and prev_sig in ("", "(", "[", "{", ",", ";", ":", "=", "!", "?", "&", "|", "^", "~", "+", "-", "*", "%", "<", ">"):
            out.append(ch)
            i += 1
            in_cc = False
            while i < n:
                rc = text[i]
                out.append(rc)
                if rc == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                if rc == "[":
                    in_cc = True
                elif rc == "]":
                    in_cc = False
                elif rc == "/" and not in_cc:
                    i += 1
                    break
                i += 1
            prev_sig = "/"
            continue
        # Collapse horizontal whitespace and strip around safe punctuation
        if ch in (" ", "\t"):
            while i < n and text[i] in (" ", "\t"):
                i += 1
            nxt = text[i] if i < n else ""
            if out and out[-1] not in "\n({[,;:=" and nxt not in "\n)}],;:=&|?<>!":
                if not (out[-1] in "&|?<>=!" and nxt not in "+-"):
                    out.append(" ")
            continue
        if ch == "\r":
            i += 1
            continue
        if ch == "\n":
            if out and out[-1] == " ":
                out.pop()
            if out and out[-1] != "\n":
                out.append("\n")
            i += 1
            continue
        out.append(ch)
        prev_sig = ch
        i += 1
    return "".join(out).strip() + "\n"


luci = project / "files/luci"
for directory, prefix in (("root", Path()), ("htdocs", Path("www"))):
    tree = luci / directory
    for source in tree.rglob("*"):
        relative = source.relative_to(tree)
        if not source.is_file() or any(part.startswith(".") for part in relative.parts):
            continue
        data = minify_js(source.read_text()) if source.suffix == ".js" else source
        put(prefix / relative, data)

po2lmo = shutil.which("po2lmo") or project / "build/po2lmo"
for language in ("zh-cn", "zh-tw"):
    source = project / "files" / f"{language}.po"
    target = root / f"usr/lib/lua/luci/i18n/concord.{language}.lmo"
    target.parent.mkdir(parents=True, exist_ok=True)
    if Path(po2lmo).is_file():
        subprocess.run([po2lmo, source, target], check=True)
    else:
        from lmo import write_catalog
        write_catalog(source.read_text(), target)


def zashboard_patches():
    patches = []

    def adapt(old, new):
        patches.append((old, new))

    adapt(
        "fetchVersion:async()=>(await Sl()).data?.version||``,",
        "fetchVersion:async()=>{let{data:e}=await Sl();return e?.implementation===`concord`?"
        "`Concord ${e.version}`:e?.version||``},",
    )
    adapt(
        "Se.value=n,M.value=!!n&&!/\\bhonk\\b/i.test(n),Ee.value=",
        "Se.value=n,M.value=!!n&&!/\\bhonk\\b/i.test(n),"
        "localStorage.setItem(`concord-mode`,/^Concord\\b/i.test(n)?`1`:`0`),Ee.value=",
    )
    adapt(
        "!(!M.value||!b.value||e.disableUpgradeCore)&&(Ce.value=await Ie()",
        "!(!M.value||!b.value||e.disableUpgradeCore||localStorage.getItem(`concord-mode`)===`1`)"
        "&&(Ce.value=await Ie()",
    )
    adapt(
        "De=i(()=>({logo:ye,url:l[Oe.value?.[0]??n.Meta].url}))",
        "De=i(()=>localStorage.getItem(`concord-mode`)===`1`?{logo:ye,"
        "url:`https://github.com/concord-net/concord`}:{logo:ye,url:l[Oe.value?.[0]??n.Meta].url})",
    )
    adapt(
        "Ve.value&&!G.value.disableUpgradeCore&&e.push({key:Z.upgradeCore",
        "Ve.value&&!G.value.disableUpgradeCore&&localStorage.getItem(`concord-mode`)!==`1`"
        "&&e.push({key:Z.upgradeCore",
    )
    adapt(
        "Ve.value&&(e.push({key:Z.restartCore",
        "Ve.value&&localStorage.getItem(`concord-mode`)!==`1`&&(e.push({key:Z.restartCore",
    )
    adapt(
        "We.value&&e.push({key:Z.flushSmartWeights",
        "We.value&&localStorage.getItem(`concord-mode`)!==`1`&&e.push({key:Z.flushSmartWeights",
    )
    adapt(
        "fetchSmartWeights:async()=>(await $l()).data.weights",
        "fetchSmartWeights:async()=>localStorage.getItem(`concord-mode`)===`1`?{}:(await $l()).data.weights",
    )
    adapt(
        "sn.value&&!!$.value&&!on.value?.disableUpgradeCore&&(",
        "sn.value&&!!$.value&&localStorage.getItem(`concord-mode`)!==`1`"
        "&&!on.value?.disableUpgradeCore&&(",
    )
    adapt(
        "max:`65535`,onChange:e=>c(n.key,e)},null,40,Kn",
        "max:`65535`,readOnly:localStorage.getItem(`concord-mode`)===`1`&&n.key!==`mixed-port`,"
        "title:localStorage.getItem(`concord-mode`)===`1`&&n.key!==`mixed-port`?"
        "e.$t(`concordPortInLuCI`):``,onChange:e=>c(n.key,e)},null,40,Kn",
    )
    adapt("v=r(()=>K.value)", "v=r(()=>K.value&&localStorage.getItem(`concord-mode`)!==`1`)")
    country_sha = geodata_manifest["files"]["GeoLite2-Country.mmdb"]["sha256"]
    asn_sha = geodata_manifest["files"]["GeoLite2-ASN.mmdb"]["sha256"]
    city_sha = geodata_manifest["files"]["dbip-city-lite.mmdb.gz"]["sha256"]
    country_url = "https://testingcf.jsdelivr.net/gh/P3TERX/GeoLite.mmdb@download/GeoLite2-Country.mmdb"
    asn_url = "https://testingcf.jsdelivr.net/gh/P3TERX/GeoLite.mmdb@download/GeoLite2-ASN.mmdb"
    city_url = "https://cdn.jsdelivr.net/npm/dbip-city-lite/dbip-city-lite.mmdb.gz"
    adapt(
        f"gp=`{country_url}`,_p=`{asn_url}`",
        f"gp=`./geodata/GeoLite2-Country-{country_sha}.mmdb`,"
        f"_p=`./geodata/GeoLite2-ASN-{asn_sha}.mmdb`",
    )
    adapt(
        f"N=`{city_url}`,P=`earth:${{N}}`",
        f"N=`../geodata/dbip-city-lite-{city_sha}.mmdb.gz`,P=`earth:${{N}}`",
    )
    for anchor, hint in (
        ("Restart core", "Change this port in LuCI → Concord → Mixin Config"),
        ("重启核心", "请在 LuCI → Concord → 混入配置修改此端口"),
        ("重啟核心", "請在 LuCI → Concord → 混入設定修改此連接埠"),
    ):
        adapt(f"restartCore:`{anchor}`,", f"restartCore:`{anchor}`,concordPortInLuCI:`{hint}`,")
    return patches


patches = zashboard_patches()
put("usr/share/concord/dashboard-patches-v2.json", json.dumps(patches))
bundled = root / "usr/share/concord/dashboard"
with tempfile.TemporaryDirectory() as unpacked:
    with ZipFile(project / "assets/zashboard-latest.zip") as archive:
        archive.extractall(unpacked)
    shutil.copytree(Path(unpacked) / "dist", bundled)
dashboard_geodata = bundled / "geodata"
dashboard_geodata.mkdir(parents=True, exist_ok=True)
dashboard_geodata_names = {
    "GeoLite2-Country.mmdb": f"GeoLite2-Country-{geodata_manifest['files']['GeoLite2-Country.mmdb']['sha256']}.mmdb",
    "GeoLite2-ASN.mmdb": f"GeoLite2-ASN-{geodata_manifest['files']['GeoLite2-ASN.mmdb']['sha256']}.mmdb",
    "dbip-city-lite.mmdb.gz": f"dbip-city-lite-{geodata_manifest['files']['dbip-city-lite.mmdb.gz']['sha256']}.mmdb.gz",
}
for source_name, bundled_name in dashboard_geodata_names.items():
    shutil.copyfile(geodata_source / source_name, dashboard_geodata / bundled_name)
dashboard_geodata_manifest = json.loads((geodata_source / "manifest.json").read_text())
for source_name, bundled_name in dashboard_geodata_names.items():
    dashboard_geodata_manifest["files"][source_name]["bundled_name"] = bundled_name
(dashboard_geodata / "manifest.json").write_text(json.dumps(dashboard_geodata_manifest, indent=2) + "\n")
shutil.copyfile(geodata_source / "THIRD_PARTY_NOTICES.md", dashboard_geodata / "THIRD_PARTY_NOTICES.md")
shutil.copyfile(geodata_source / "LICENSE-MetaCubeX-GPL-3.0", dashboard_geodata / "LICENSE-MetaCubeX-GPL-3.0")
put("usr/share/concord/dashboard-version", zashboard_manifest["tag"] + "\n")
dashboard = root / "etc/concord/run/dashboard"
dashboard.mkdir(parents=True, exist_ok=True)
# Keep the packaged symlink unchanged so apk can preserve an updated panel.
(dashboard / "current").symlink_to("bundled")

def patch_zashboard_bundle(directory, patch_list):
    scripts = {path: path.read_text() for path in directory.rglob("*.js")}
    changed = []
    for old, new in patch_list:
        matches = [path for path, text in scripts.items() if old in text]
        if len(matches) != 1 or scripts[matches[0]].count(old) != 1:
            raise RuntimeError(f"Unexpected Zashboard source around {old!r}")
        path = matches[0]
        scripts[path] = replace_once(scripts[path], old, new)
        changed.append(path)

    worker = directory / "sw.js"
    worker_text = worker.read_text()
    for path in dict.fromkeys(changed):
        asset = path.relative_to(directory).as_posix()
        revision = hashlib.sha256(scripts[path].encode()).hexdigest()
        worker_text = replace_once(
            worker_text,
            f'url:"{asset}",revision:null',
            f'url:"{asset}",revision:"{revision}"',
        )
    for path in dict.fromkeys(changed):
        path.write_text(scripts[path])
    worker.write_text(worker_text)


patch_zashboard_bundle(bundled, patches)

for path in root.rglob("*"):
    if path.is_file() and path.suffix in {".sh", ".js", ".json", ".uc", ".ut"}:
        data = path.read_text()
        if re.search(r"(/etc/(config/|init.d/)?nikki(?:/|[\"'\s])|luci\.nikki\b|tools\.nikki\b)", data):
            raise SystemExit(f"Production namespace reference in {path}")
