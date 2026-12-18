#!/usr/bin/env python3
"""Stage the separate OpenWrt package from Nikki v1.26.2."""
import argparse
import io
import tarfile
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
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
parser.add_argument("--tsnet", type=Path, help="Tailscale shared library to publish separately")
parser.add_argument("--tsnet-assets", type=Path, help="Directory for the standalone Tailscale download asset")
parser.add_argument("--release-version", help="Package version for the Tailscale download manifest")
args = parser.parse_args()
if args.core_version is None:
    version_file = args.core.with_name("concord.version")
    args.core_version = version_file.read_text().strip() if version_file.is_file() else default_core_version
if args.tsnet is not None:
    if args.tsnet_assets is None or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-r[0-9]+)?", args.release_version or ""):
        parser.error("--tsnet requires --tsnet-assets and a valid --release-version")
    if args.tsnet_assets.resolve().is_relative_to(args.root.resolve()):
        parser.error("--tsnet-assets must be outside the package staging directory")
elif args.tsnet_assets is not None or args.release_version is not None:
    parser.error("--tsnet-assets and --release-version require --tsnet")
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
# Materialize the pinned LuCI and service inputs outside the checkout.
baseline = "5e3f1121f8959094ae1df86eb4cef176356e284a"
baseline_tmp = tempfile.TemporaryDirectory(prefix="concord-baseline-")
reference = Path(baseline_tmp.name)
repo = project.parent
tree = baseline + ":reference"
if subprocess.run(["git", "-C", repo, "cat-file", "-e", tree], stderr=subprocess.DEVNULL).returncode:
    repo = reference / "upstream.git"
    subprocess.run(["git", "init", "--bare", "--quiet", repo], check=True)
    subprocess.run(["git", "-C", repo, "fetch", "--depth=1",
                    "https://github.com/user-7392/nikki-concord.git", baseline], check=True)
archive = subprocess.check_output(["git", "-C", repo, "archive", tree])
with tarfile.open(fileobj=io.BytesIO(archive)) as inputs:
    inputs.extractall(reference, filter="data")
upstream = reference / "nikki/files"
luci = reference / "luci-app-nikki"


def renamed(text):
    return re.sub(r"\bnikki\b", "concord", text).replace("OpenWrt-concord", "OpenWrt-nikki")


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


config = replace_once(
    renamed((upstream / "nikki.conf").read_text()),
    "option 'tun_stack' 'mixed'",
    "option 'tun_stack' 'mips'",
)
config = replace_once(
    config,
    "option 'ui_url' 'https://github.com/Zephyruso/zashboard/releases/latest/download/dist-cdn-fonts.zip'",
    "option 'ui_url' 'https://github.com/Starfie1d1272/zashboard/releases/latest/download/dist-no-fonts.zip'",
)
config = replace_once(
    config,
    "\toption 'mixin_file_content' '0'\n",
    "\toption 'mixin_file_content' '0'\n\toption 'geox_auto_update' '1'\n\toption 'geox_update_interval' '24'\n",
)
config = replace_once(
    config,
    "\toption 'fast_reload' '0'\n",
    "\toption 'fast_reload' '0'\n\toption 'force_restart' '0'\n",
)
put("etc/config/concord", config, 0o600)

init = renamed((upstream / "nikki.init").read_text())
init = replace_once(init, 'PROG="/usr/bin/mihomo"', 'PROG="/etc/concord/scripts/core.sh"')
init = replace_once(
    init, 'start_service() {\n',
    """host_has_nikki() {
    [ "$(readlink /proc/self/ns/net)" = "$(readlink /proc/1/ns/net)" ] &&
        { pidof mihomo >/dev/null || nft list table inet nikki >/dev/null 2>&1; }
}

profile_ports() {
    local specs
    specs=$(yq -M -r '
        [
            .port, ."socks-port", ."mixed-port", ."redir-port", ."tproxy-port",
            (.listeners[] | .port),
            ."external-controller", ."external-controller-tls",
            ([.dns, ."tuic-server"] | .[] |
                select(.enable | to_string | downcase | test("^(true|yes|on|y)$")) | .listen),
            (.tunnels[] | select(tag == "!!str") | split(",") | .[1]),
            (.tunnels[] | select(tag == "!!map") | .address),
            ([."ss-config", ."vmess-config"] | .[] | select(tag == "!!str") |
                split("@") | .[-1])
        ] | .[] | ((select(tag == "!!int") | @json), select(tag != "!!int"))
    ' "$1") || return 1
    printf "%s\\n" "$specs" | awk -F "[,/]" '
        {
            for (field = 1; field <= NF; field++) {
                spec = $field
                sub(/^.*:/, "", spec)
                count = split(spec, ports, "-")
                for (i = 1; i <= count; i++)
                    gsub(/^[][[:space:]]+|[][[:space:]]+$/, "", ports[i])
                if (count > 2 || ports[1] !~ /^[0-9]+$/ ||
                    (count == 2 && ports[2] !~ /^[0-9]+$/)) continue
                start = ports[1] + 0
                end = count == 1 ? start : ports[2] + 0
                if (start > 65535 || end > 65535) continue
                if (start > end) { swap = start; start = end; end = swap }
                if (start == 0) start = 1
                for (port = start; port <= end; port++)
                    if (!seen[port]++) print port
            }
        }
    '
}

add_hijack_route() {
    ip "$1" route add "$2" default dev "$3" table "$4" || return 1
    if ! printf "route\\t%s\\t%s\\t%s\\t%s\\n" "$1" "$2" "$3" "$4" >> "$TEMP_DIR/hijack-entries"; then
        ip "$1" route del "$2" default dev "$3" table "$4"
        return 1
    fi
}

add_hijack_rule() {
    ip "$1" rule add pref "$2" fwmark "$3" table "$4" || return 1
    if ! printf "rule\\t%s\\t%s\\t%s\\t%s\\n" "$1" "$2" "$3" "$4" >> "$TEMP_DIR/hijack-entries"; then
        ip "$1" rule del pref "$2" fwmark "$3" table "$4"
        return 1
    fi
}

recorded_default_routes() {
    local family="$1" kind="$2" device="$3" table="$4" output table_id=""
    # A TUN device and its routes can disappear before the stop hook runs.
    if ! output=$(LC_ALL=C ip -o "$family" route show table "$table" exact default type "$kind" 2>&1); then
        case "$output" in
            *"FIB table does not exist"*) return 0 ;;
            "Dump terminated")
                case "$table" in
                    main) table_id=254 ;;
                    default) table_id=253 ;;
                    local) table_id=255 ;;
                    ''|*[!0-9]*) printf '%s\\n' "$output"; return 1 ;;
                    *) table_id="$table" ;;
                esac
                if ! output=$(LC_ALL=C ip -N -o "$family" route show table all exact default type "$kind" 2>&1); then
                    printf '%s\\n' "$output"
                    return 1
                fi
                ;;
            *) printf '%s\\n' "$output"; return 1 ;;
        esac
    fi
    printf '%s\\n' "$output" | awk -v device="$device" -v wanted="$table_id" '
        {
            matches = 0
            table = 254
            for (i = 1; i < NF; i++) {
                if ($i == "dev") {
                    if ($(++i) == device) matches = 1
                } else if ($i == "table") {
                    table = $(++i)
                }
            }
            if (matches && (wanted == "" || table == wanted)) print
        }
    '
}

remove_hijack_entries() {
    local phase="$1" shared="$2" failed=0
    local kind family first second table remaining error
    while IFS="$(printf '\\t')" read -r kind family first second table; do
        case "$phase:$kind" in
            rules:rule)
                if ! ip "$family" rule del pref "$first" fwmark "$second" table "$table"; then
                    remaining=$(ip "$family" rule show pref "$first" fwmark "$second" table "$table") || failed=1
                    [ -z "$remaining" ] || failed=1
                fi
                ;;
            routes:route)
                if [ "$shared" = 1 ] && [ "$first" = local ]; then
                    # A later Nikki may rely on this identical TProxy route.
                    remaining=$(ip "$family" rule show table "$table") || { failed=1; continue; }
                    [ -z "$remaining" ] || continue
                fi
                if ! error=$(LC_ALL=C ip "$family" route del "$first" default dev "$second" table "$table" 2>&1); then
                    if ! remaining=$(recorded_default_routes "$family" "$first" "$second" "$table" 2>&1); then
                        log "Proxy" "Could not verify $family $first default dev $second table $table: $remaining (delete: $error)"
                        failed=1
                    elif [ -n "$remaining" ]; then
                        log "Proxy" "Could not remove $family $first default dev $second table $table: $error; remaining: $remaining"
                        failed=1
                    fi
                fi
                ;;
            routes:dummy)
                if ! ip link del dev "$family" && ip link show dev "$family"; then
                    failed=1
                fi
                ;;
        esac
    done < "$TEMP_DIR/hijack-entries" >/dev/null 2>&1
    return "$failed"
}

remove_legacy_rules() {
    local family="$1" table="$2" pref="$3" mark="$4"
    local context="$1 legacy rule pref $3 fwmark $4 table $2"
    local rules own next error budget mark_text mask_text
    mark_text=$(printf '%#x' "${mark%/*}") && mask_text=$(printf '%#x' "${mark#*/}") ||
        { log "Proxy" "Invalid $context."; return 1; }
    [ "$mask_text" = 0xffffffff ] || mark_text="$mark_text/$mask_text"
    rules=$(LC_ALL=C ip "$family" rule show pref "$pref" fwmark "$mark" table "$table" 2>&1) ||
        { log "Proxy" "Could not read $context: $rules"; return 1; }
    budget=$(printf '%s\\n' "$rules" | wc -l)
    while [ -n "$rules" ]; do
        # The kernel delete selector can also match rules with extra qualifiers.
        own=$(printf '%s\\n' "$rules" | awk -v mark="$mark_text" '
            NF == 7 && $2 == "from" && $3 == "all" &&
                $4 == "fwmark" && $5 == mark && $6 == "lookup" { print }
        ')
        [ -n "$own" ] || return 0
        if [ "$own" != "$rules" ] || [ "$budget" -le 0 ]; then
            log "Proxy" "Could not safely distinguish all matches for $context."
            return 1
        fi
        error=$(LC_ALL=C ip "$family" rule del pref "$pref" fwmark "$mark" table "$table" 2>&1) || :
        next=$(LC_ALL=C ip "$family" rule show pref "$pref" fwmark "$mark" table "$table" 2>&1) ||
            { log "Proxy" "Could not verify removal of $context: $next"; return 1; }
        if [ "$next" = "$rules" ]; then
            log "Proxy" "Could not remove $context: ${error:-rule still present}"
            return 1
        fi
        rules="$next"
        budget=$((budget - 1))
    done
}

legacy_default_route_present() {
    local output status=0
    if ! output=$(LC_ALL=C ip "$1" route show table "$4" exact default type "$2" proto boot 2>&1); then
        case "$output" in
            *"FIB table does not exist"*|*"No such file or directory"*) return 1 ;;
        esac
        log "Proxy" "Could not read $1 legacy route table $4: $output"
        return 2
    fi
    printf '%s\\n' "$output" | awk -v device="$3" '
        {
            for (i = 1; i < NF; i++) {
                if ($i != "dev" || $(i+1) != device) continue
                if ($0 ~ /(^|[[:space:]])(via|from|nexthop|encap|nhid)([[:space:]]|$)/)
                    foreign = 1
                else
                    owned = 1
            }
        }
        END { exit !owned ? 1 : foreign ? 2 : 0 }
    ' || status=$?
    if [ "$status" = 2 ]; then
        log "Proxy" "Could not safely distinguish $1 legacy $2 defaults via device $3 in table $4."
    fi
    return "$status"
}

remove_legacy_default_route() {
    local family="$1" kind="$2" device="$3" table="$4" remaining status error
    [ -n "$device" ] || return 0
    remaining=$(LC_ALL=C ip "$family" rule show table "$table" 2>&1) ||
        { log "Proxy" "Could not check users of $family legacy table $table: $remaining"; return 1; }
    [ -z "$remaining" ] || return 0
    status=0
    legacy_default_route_present "$@" || status=$?
    [ "$status" != 1 ] || return 0
    [ "$status" = 0 ] || return 1
    error=$(LC_ALL=C ip "$family" route del "$kind" default dev "$device" table "$table" proto boot 2>&1) || :
    legacy_default_route_present "$@" || {
        status=$?
        [ "$status" = 1 ]
        return
    }
    log "Proxy" "Could not remove $family legacy $kind default dev $device table $table: ${error:-route still present}"
    return 1
}

remove_legacy_hijack() {
    host_has_nikki && return 1
    local family previous_proxy previous_tun previous_dummy device
    local proxy_pref proxy_mark proxy_mask tun_pref tun_mark tun_mask details error
    config_get previous_proxy "routing" "tproxy_route_table" "80"
    config_get previous_tun "routing" "tun_route_table" "81"
    config_get previous_dummy "routing" "dummy_device" "concord-dummy"
    config_get proxy_pref "routing" "tproxy_rule_pref" "1024"
    config_get proxy_mark "routing" "tproxy_fw_mark" "0x80"
    config_get proxy_mask "routing" "tproxy_fw_mask" "0xFF"
    config_get tun_pref "routing" "tun_rule_pref" "1025"
    config_get tun_mark "routing" "tun_fw_mark" "0x81"
    config_get tun_mask "routing" "tun_fw_mask" "0xFF"
    device=$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)
    if [ -f "$TEMP_DIR/hijack-routing" ]; then
        {
            IFS= read -r previous_proxy && IFS= read -r previous_tun && IFS= read -r previous_dummy
        } < "$TEMP_DIR/hijack-routing" ||
            { log "Proxy" "Could not read the legacy routing record."; return 1; }
    fi
    # Remove the owned rules first, including when both modes used the same table.
    for family in -4 -6; do
        remove_legacy_rules "$family" "$previous_proxy" "$proxy_pref" "$proxy_mark/$proxy_mask" || return 1
        remove_legacy_rules "$family" "$previous_tun" "$tun_pref" "$tun_mark/$tun_mask" || return 1
        remove_legacy_default_route "$family" local lo "$previous_proxy" || return 1
        remove_legacy_default_route "$family" unicast "$device" "$previous_tun" || return 1
    done
    if details=$(LC_ALL=C ip -details -oneline link show dev "$previous_dummy" 2>/dev/null) &&
        printf '%s\\n' "$details" | grep -Eq '[[:space:]]dummy([[:space:]]|$)' &&
        ! error=$(LC_ALL=C ip link del dev "$previous_dummy" 2>&1) &&
        ip link show dev "$previous_dummy" >/dev/null 2>&1; then
        log "Proxy" "Could not remove legacy dummy device $previous_dummy: $error"
        return 1
    fi
    rm -f "$TEMP_DIR/hijack-routing"
}

start_service() {
""",
)
init = replace_once(
    init,
    'procd_set_param command /bin/sh -c "$PROG -d $RUN_DIR >> $CORE_LOG_PATH 2>&1"',
    'procd_set_param command "$LOG_WRITER" "$CORE_LOG_PATH" "$PROG" -d "$RUN_DIR"',
)
init = replace_once(
    init,
    '\tprocd_set_param file "$RUN_PROFILE_PATH"\n'
    '\tif [ "$fast_reload" = 1 ]; then\n'
    '\t\tprocd_set_param reload_signal HUP\n'
    '\tfi\n',
    '',
)
# Stop/reload only cleans shared routing resources if this service created them.
anchor = '\t\t# fix compatible with dockerd\n'
init = replace_once(init, anchor, '\t\ttouch "$TEMP_DIR/hijack-owned"\n' + anchor)
start = init.index('\t# delete routing policy\n')
stop = init.index('\t# delete cron\n', start)
cleanup = init[start:stop].replace('\t# delete started flag\n\trm "$STARTED_FLAG_PATH" > /dev/null 2>&1\n', '')
init = (
    init[:start] + '\trm -f "$STARTED_FLAG_PATH"\n'
    + '\tif [ -f "$TEMP_DIR/hijack-owned" ]; then\n'
    + ''.join('\t' + line if line.strip() else line for line in cleanup.splitlines(keepends=True))
    + '\t\trm -f "$TEMP_DIR/hijack-owned"\n\tfi\n'
    + init[stop:]
)
# Restrict runtime profile and subscription files to the service and LuCI's privileged RPC.
init = init.replace("USE_PROCD=1\n", "USE_PROCD=1\numask 077\n", 1)
init = replace_once(
    init,
    '\tuci_commit "concord"\n}',
    '\tuci_commit "concord" || return 1\n\t[ "$success" = 1 ]\n}',
)
# Stage the merged profile and validate it before changing a running service.
start = init.index("\t# get profile\n")
test = init.index("\t# test profile\n", start)
activate = init.index("\t# start core\n", test)
settings_start = init.index("\t## mixin config\n", init.index("start_service() {"))
settings_end = init.index("\t## log config\n", settings_start)
settings = init[settings_start:settings_end]
generate = re.sub(r"(?m)^(\t+)return$", r"\1return 1", init[start:test])
for port, listener_var, listener_type in (
    ("redir-port", "redirect_listener_name", "redir"),
    ("tproxy-port", "tproxy_listener_name", "tproxy"),
):
    previous = next(line for line in generate.splitlines() if f'has(\\"{port}\\")' in line)
    valid_port = 'select(tag == "!!int") | select(. > 0) | select(. <= 65535)'
    conditions = (
        f'([."{port}" | {valid_port}] | length > 0) or '
        f'([.listeners | select(tag == "!!seq") | .[] | '
        f'select(.name == strenv(CONCORD_LISTENER_NAME) and .type == "{listener_type}") | '
        f'.port | {valid_port}] | length > 0)'
    )
    generate = replace_once(
        generate, previous,
        f'\t\t\tif ! CONCORD_LISTENER_NAME="${listener_var}" yq -M -e \'{conditions}\' "$RUN_PROFILE_PATH" > /dev/null 2>&1; then',
    )
previous = next(line for line in generate.splitlines() if 'any_c(.name == \\"$tun_listener_name' in line)
generate = replace_once(
    generate, previous,
    "\t\t\tif ! yq -M -e '.tun | select(.enable == true) | .device | select(length > 0)' \"$RUN_PROFILE_PATH\" > /dev/null 2>&1; then",
)

generate = re.sub(r"(?m)^(\t+)(cp -f .*|yq -M -i .*|ucode -S .*)$", r"\1\2 || return 1", generate)
generate = replace_once(
    generate,
    '\tif [ "$profile_type" = "file" ]; then',
    '\tif [ -n "$validation_input" ]; then\n'
    '\t\tcp -f "$validation_input" "$RUN_PROFILE_PATH" || return 1\n'
    '\telif [ "$profile_type" = "file" ]; then',
)
begin = generate.index('\t\tlocal subscription_file;')
end = generate.index('\n\telse\n', begin)
generate = generate[:begin] + """\t\tif ! load_subscription_profile "$subscription_section" "$RUN_PROFILE_PATH" "$subscription_prefer"; then
\t\t\tlog "Profile" "Could not load the subscription file."
\t\t\treturn 1
\t\tfi""" + generate[end:]
prepare = """intercept_target() {
    local port
    if port=$(CONCORD_INTERCEPT_PORT="$1" yq -M -e -r '
        .[strenv(CONCORD_INTERCEPT_PORT)] | select(tag == "!!int") | select(. > 0 and . <= 65535)
    ' "$4" 2>/dev/null); then
        printf 'global %s\\n' "$port"
    else
        port=$(CONCORD_INTERCEPT_KIND="$2" CONCORD_INTERCEPT_NAME="$3" yq -M -e -r '
            [.listeners[] |
                select(.type == strenv(CONCORD_INTERCEPT_KIND) and .name == strenv(CONCORD_INTERCEPT_NAME)) |
                .port | select(tag == "!!int") | select(. > 0 and . <= 65535)][0] | select(. != null)
        ' "$4") || return 1
        printf 'named %s\\n' "$port"
    fi
}

lock_service_profile() {
    [ "${CONCORD_PROFILE_LOCKED:-0}" != 1 ] || return 0
    exec 9>"$1/.profile.lock" && flock -x 9
}

rename_profile_link() {
    CONCORD_RENAME_FROM="$1" CONCORD_RENAME_TO="$2" ucode -e '
        import { rename } from "fs";
        exit(rename(getenv("CONCORD_RENAME_FROM"), getenv("CONCORD_RENAME_TO")) ? 0 : 1);
    '
}

load_activation_uci() {
    if [ -n "${CONCORD_ACTIVATION_UCI_DIR:-}" ]; then
        UCI_CONFIG_DIR="$CONCORD_ACTIVATION_UCI_DIR" config_load concord_activation
    else
        config_load concord
    fi
}

start_prepared_profile() {
    local CONCORD_ACTIVATION_UCI_DIR=""
    if [ -f "$RUN_DIR/.profile/uci/concord_activation" ]; then
        CONCORD_ACTIVATION_UCI_DIR="$RUN_DIR/.profile/uci"
    fi
    # rc.common's start runs service_started even when procd rejected the update.
    CONCORD_PROFILE_PREPARED=1 rc_procd start_service || return 1
    service_started
}

profile_request() {
    curl --noproxy '*' --silent --show-error --fail --connect-timeout 2 \\
        --unix-socket "${CONCORD_RUNTIME:-/var/run/concord}/health/status.sock" "$@"
}

apply_running_profile() (
    local body reply status
    body=$(mktemp "$2/reload.XXXXXX") || return 1
    reply="$body.response"
    trap 'rm -f "$body" "$reply"' EXIT
    CONCORD_RELOAD_PROFILE="$1" yq -n -o=json '{"payload": load_str(strenv(CONCORD_RELOAD_PROFILE))}' \\
        > "$body" || return 1
    status=$(profile_request --no-fail --max-time 60 -X PUT -H 'Content-Type: application/json' \\
        --data-binary "@$body" -o "$reply" -w '%{http_code}' http://localhost/configs) || return 1
    [ "$status" != 204 ] || return 0
    jsonfilter -i "$reply" -e '@.message' 2>/dev/null
    return 1
)

running_profile_matches() {
    local health
    health=$(profile_request --max-time 2 http://localhost/health) &&
        [ "$(printf '%s' "$health" | jsonfilter -e '@.serviceFault')" = false ] &&
        cmp -s "$1" "$2/core/config.yaml"
}

sync_service_crontab() (
    local CONCORD_ACTIVATION_UCI_DIR=""
    if [ -f "$RUN_DIR/.profile/uci/concord_activation" ]; then
        CONCORD_ACTIVATION_UCI_DIR="$RUN_DIR/.profile/uci"
    fi
    load_activation_uci || return 1
    local scheduled_restart scheduled_restart_cron log_scheduled_clear log_scheduled_clear_cron
    config_get_bool scheduled_restart "config" "scheduled_restart" 0
    config_get scheduled_restart_cron "config" "scheduled_restart_cron"
    config_get_bool log_scheduled_clear "log" "scheduled_clear" 0
    config_get log_scheduled_clear_cron "log" "scheduled_clear_cron"
    . "$SH_DIR/cron.sh" || return 1
    concord_service_crontab "$scheduled_restart" "$scheduled_restart_cron" "$log_scheduled_clear" "$log_scheduled_clear_cron"
)

derived_fake_ip6_range() {
    yq -M -p=yaml -o=json -I=0 '{
        "ipv6": .ipv6,
        "dns_enable": .dns.enable,
        "dns_ipv6": .dns.ipv6,
        "mode": .dns."enhanced-mode",
        "range6": .dns."fake-ip-range6"
    } | explode(.)' "$1" | ucode -e '
        import { stdin } from "fs";
        const d = json(stdin.read("all"));
        if (type(d) == "object" &&
            d.dns_enable === true &&
            type(d.mode) == "string" &&
            lc(d.mode) == "fake-ip" &&
            d.dns_ipv6 === true &&
            type(d.range6) == "string" &&
            length(d.range6) > 0) {
            printf("%s\\n", d.range6);
        }
    '
}

install_hijack_table() (
    set -o pipefail
    local fake_ip6_range="$1" redir_port="$2" tproxy_port="$3" cn_bypass_dir="$4" rendered
    rendered=$(mktemp "$TEMP_DIR/nft-hijack.XXXXXX") || return 1
    trap 'rm -f "$rendered"' EXIT
    CONCORD_PROFILE_PATH="$RUN_PROFILE_PATH" \\
        CONCORD_FAKE_IP6_RANGE="$fake_ip6_range" \\
        CONCORD_REDIR_PORT="$redir_port" \\
        CONCORD_TPROXY_PORT="$tproxy_port" \\
        CONCORD_ACTIVATION_UCI_DIR="${CONCORD_ACTIVATION_UCI_DIR:-}" \\
        CONCORD_CN_BYPASS_DIR="$cn_bypass_dir" \\
        utpl -S "$HIJACK_UT" > "$rendered" || return 1
    [ -s "$rendered" ] || return 1
    {
        printf 'table inet concord\\ndelete table inet concord\\n'
        cat "$rendered"
    } | nft -f - && nft list table inet concord >/dev/null 2>&1 &&
        rm -f "$TEMP_DIR/hijack-guard" "$TEMP_DIR/hijack-guard-backup.nft"
)

service_run_state() {
    local service request state result
    service=$(basename "${basescript:-${initscript:-concord}}") || return 2
    request=$(CONCORD_PROCD_SERVICE="$service" ucode -e '
        printf("%J", { name: getenv("CONCORD_PROCD_SERVICE") });
    ') || return 2
    state=$(ubus -t 3 call service list "$request" 2>/dev/null) || return 2
    result=$(CONCORD_PROCD_STATE="$state" CONCORD_PROCD_SERVICE="$service" ucode -e '
        let state;
        try {
            state = json(getenv("CONCORD_PROCD_STATE"));
        } catch (e) {
            print("unknown\\n");
            exit(0);
        }
        const name = getenv("CONCORD_PROCD_SERVICE");
        if (type(state) != "object") { print("unknown\\n"); exit(0); }
        if (!(name in state)) { print("stopped\\n"); exit(0); }
        const svc = state[name];
        if (type(svc) != "object") { print("unknown\\n"); exit(0); }
        const instances = svc.instances;
        if (type(instances) != "object") { print("unknown\\n"); exit(0); }
        let unknown = false;
        for (let k in keys(instances)) {
            const inst = instances[k];
            if (type(inst) != "object") {
                unknown = true;
                continue;
            }
            if (inst.running === true) { print("running\\n"); exit(0); }
            if (inst.running !== false) unknown = true;
        }
        print(unknown ? "unknown\\n" : "stopped\\n");
    ' 2>/dev/null) || return 2
    case "$result" in
        running) return 0 ;;
        stopped) return 1 ;;
        *) return 2 ;;
    esac
}

save_hijack_snapshot() (
    set -o pipefail
    local backup="$TEMP_DIR/hijack-guard-backup.nft" tmp
    tmp=$(mktemp "$TEMP_DIR/nft-backup.XXXXXX") || return 1
    trap 'rm -f "$tmp"' EXIT
    if ! nft -n list table inet concord > "$tmp" 2>/dev/null; then
        log "Proxy" "Could not capture the active nftables table snapshot."
        return 1
    fi
    if [ ! -s "$tmp" ]; then
        log "Proxy" "Captured nftables table snapshot is empty."
        return 1
    fi
    if ! {
        printf 'table inet concord\\ndelete table inet concord\\n'
        cat "$tmp"
    } | nft -c -f - >/dev/null 2>&1; then
        log "Proxy" "Captured nftables table snapshot failed dry-run validation."
        return 1
    fi
    if ! mv -f "$tmp" "$backup"; then
        log "Proxy" "Could not save the nftables table snapshot."
        return 1
    fi
    trap - EXIT
)

restore_hijack_snapshot() (
    set -o pipefail
    local backup="$TEMP_DIR/hijack-guard-backup.nft"
    [ -s "$backup" ] || return 1
    if ! {
        printf 'table inet concord\\ndelete table inet concord\\n'
        cat "$backup"
    } | nft -f -; then
        log "Proxy" "Could not atomically restore the nftables table from snapshot."
        return 1
    fi
    if ! nft list table inet concord >/dev/null 2>&1; then
        log "Proxy" "Restored nftables table snapshot could not be verified."
        return 1
    fi
    rm -f "$TEMP_DIR/hijack-guard" "$backup"
    touch "$TEMP_DIR/hijack-owned"
    log "Proxy" "Restored the previous nftables table from snapshot."
)

recover_transition_guard() {
    local prefer_snapshot="${1:-0}" backup="$TEMP_DIR/hijack-guard-backup.nft" state=0
    if [ ! -f "$TEMP_DIR/hijack-guard" ]; then
        rm -f "$backup"
        return 0
    fi
    service_run_state || state=$?
    case "$state" in
        0)
            if [ "$prefer_snapshot" != 1 ] &&
                refresh_hijack_table_only &&
                [ ! -f "$TEMP_DIR/hijack-guard" ]; then
                rm -f "$backup"
                return 0
            fi
            if [ -s "$backup" ] && restore_hijack_snapshot; then
                return 0
            fi
            log "Proxy" "Could not restore the previous hijack table while Concord is still running. Keeping the transition guard, snapshot, and routing records."
            return 1
            ;;
        1)
            if ! ( CONCORD_PRESERVE_TABLE=0; cleanup_hijack ); then
                log "Proxy" "Could not remove the transition guard table after the service stopped."
                return 1
            fi
            rm -f "$backup"
            return 0
            ;;
        *)
            log "Proxy" "Could not determine whether Concord is running. Keeping the transition guard, snapshot, and recovery records without destructive cleanup."
            return 1
            ;;
    esac
}

install_restart_guard() (
    set -o pipefail
    local snap="${1:-$RUN_DIR/.profile}"
    local uci_dir="" profile_path="$snap/config.yaml" core_path="$snap/core/config.yaml"
    [ -f "$TEMP_DIR/hijack-owned" ] || return 0
    local tables
    if ! tables=$(nft list tables 2>/dev/null); then
        log "Proxy" "Could not query nftables tables before installing transition guard."
        return 1
    fi
    if ! printf '%s\\n' "$tables" | grep -Fxq 'table inet concord'; then
        return 0
    fi
    [ -f "$profile_path" ] || profile_path="$RUN_PROFILE_PATH"
    [ -f "$profile_path" ] || return 1
    if [ -f "$snap/uci/concord_activation" ]; then
        uci_dir="$snap/uci"
    fi
    local CONCORD_ACTIVATION_UCI_DIR="$uci_dir"
    load_activation_uci || return 1
    local proxy_enabled core_only
    config_get_bool proxy_enabled "proxy" "enabled" 0
    config_get_bool core_only "config" "core_only" 0
    [ "$proxy_enabled" = 1 ] && [ "$core_only" = 0 ] || return 0
    local health fake_ip6_range="" rendered had_guard=0 saved_backup=0
    if health=$(profile_request --max-time 1 'http://localhost/health?activation=1' 2>/dev/null); then
        fake_ip6_range=$(printf '%s' "$health" | jsonfilter -e '@.fakeIp6Range' 2>/dev/null || :)
    fi
    if [ -z "$fake_ip6_range" ] && [ -f "$core_path" ]; then
        fake_ip6_range=$(derived_fake_ip6_range "$core_path" 2>/dev/null || :)
    fi
    rendered=$(mktemp "$TEMP_DIR/nft-guard.XXXXXX") || return 1
    trap 'rm -f "$rendered"' EXIT
    CONCORD_PROFILE_PATH="$profile_path" \\
        CONCORD_FAKE_IP6_RANGE="$fake_ip6_range" \\
        CONCORD_ACTIVATION_UCI_DIR="$uci_dir" \\
        utpl -S "$UCODE_DIR/hijack-guard.ut" > "$rendered" || return 1
    [ -s "$rendered" ] || return 1
    [ ! -f "$TEMP_DIR/hijack-guard" ] || had_guard=1
    if [ "$had_guard" = 0 ]; then
        save_hijack_snapshot || return 1
        saved_backup=1
    fi
    if ! touch "$TEMP_DIR/hijack-guard" "$TEMP_DIR/hijack-owned"; then
        [ "$had_guard" = 1 ] || rm -f "$TEMP_DIR/hijack-guard"
        [ "$saved_backup" = 0 ] || rm -f "$TEMP_DIR/hijack-guard-backup.nft"
        log "Proxy" "Could not record transition guard state."
        return 1
    fi
    if ! {
        printf 'table inet concord\\ndelete table inet concord\\n'
        cat "$rendered"
    } | nft -f -; then
        [ "$had_guard" = 1 ] || rm -f "$TEMP_DIR/hijack-guard"
        [ "$saved_backup" = 0 ] || rm -f "$TEMP_DIR/hijack-guard-backup.nft"
        return 1
    fi
    if ! nft list table inet concord >/dev/null 2>&1; then
        log "Proxy" "Transition guard table could not be verified after installation."
        return 1
    fi
)

wait_prepared_proxy_ready() {
    local reason="$1"
    local tcp_mode udp_mode ipv4_proxy ipv6_proxy ipv4_dns_hijack ipv6_dns_hijack
    config_get tcp_mode "proxy" "tcp_mode"
    config_get udp_mode "proxy" "udp_mode"
    config_get_bool ipv4_proxy "proxy" "ipv4_proxy" 0
    config_get_bool ipv6_proxy "proxy" "ipv6_proxy" 0
    config_get_bool ipv4_dns_hijack "proxy" "ipv4_dns_hijack" 0
    config_get_bool ipv6_dns_hijack "proxy" "ipv6_dns_hijack" 0
    local tproxy_enable=0 tun_enable=0
    if [ "$tcp_mode" = tproxy ] || [ "$udp_mode" = tproxy ]; then tproxy_enable=1; fi
    if [ "$tcp_mode" = tun ] || [ "$udp_mode" = tun ]; then tun_enable=1; fi
    local redir_target="" tproxy_target="" redir_name="" tproxy_name=""
    local tproxy_tcp=0 tproxy_udp=0
    PROXY_REDIR_PORT=""
    PROXY_TPROXY_PORT=""
    PROXY_FAKE_IP6_RANGE=""
    if [ "$ipv4_proxy" = 1 ] || [ "$ipv6_proxy" = 1 ]; then
        if [ "$tcp_mode" = redirect ]; then
            config_get redir_name "core" "redirect_listener_name"
            redir_target=$(intercept_target redir-port redir "$redir_name" "$RUN_PROFILE_PATH") || return 1
            PROXY_REDIR_PORT=${redir_target#* }
            [ "${redir_target%% *}" != global ] || redir_name=""
        fi
        if [ "$tproxy_enable" = 1 ]; then
            config_get tproxy_name "core" "tproxy_listener_name"
            tproxy_target=$(intercept_target tproxy-port tproxy "$tproxy_name" "$RUN_PROFILE_PATH") || return 1
            PROXY_TPROXY_PORT=${tproxy_target#* }
            [ "${tproxy_target%% *}" != global ] || tproxy_name=""
            [ "$tcp_mode" != tproxy ] || tproxy_tcp=1
            [ "$udp_mode" != tproxy ] || tproxy_udp=1
        fi
    fi
    if ! PROXY_FAKE_IP6_RANGE=$(CONCORD_PROXY4="$ipv4_proxy" CONCORD_PROXY6="$ipv6_proxy" \\
        CONCORD_REDIR_PORT="$PROXY_REDIR_PORT" CONCORD_REDIR_NAME="$redir_name" \\
        CONCORD_TPROXY_PORT="$PROXY_TPROXY_PORT" CONCORD_TPROXY_NAME="$tproxy_name" \\
        CONCORD_TPROXY_TCP="$tproxy_tcp" CONCORD_TPROXY_UDP="$tproxy_udp" \\
        "$SH_DIR/health.sh" --wait-proxy "$ipv4_dns_hijack" "$ipv6_dns_hijack" "$tun_enable"); then
        log "Proxy" "$reason"
        return 1
    fi
}

verify_prepared_proxy() (
    local CONCORD_ACTIVATION_UCI_DIR=""
    if [ -f "$RUN_DIR/.profile/uci/concord_activation" ]; then
        CONCORD_ACTIVATION_UCI_DIR="$RUN_DIR/.profile/uci"
    fi
    load_activation_uci || return 1
    local proxy_enabled core_only
    config_get_bool proxy_enabled "proxy" "enabled" 0
    config_get_bool core_only "config" "core_only" 0
    if [ "$proxy_enabled" = 0 ] || [ "$core_only" = 1 ]; then
        return 0
    fi
    local PROXY_REDIR_PORT="" PROXY_TPROXY_PORT="" PROXY_FAKE_IP6_RANGE=""
    wait_prepared_proxy_ready "Concord is not ready for the active profile or required listeners. Hot reload will be rolled back."
)

refresh_hijack_table_only() (
    local CONCORD_ACTIVATION_UCI_DIR=""
    if [ -f "$RUN_DIR/.profile/uci/concord_activation" ]; then
        CONCORD_ACTIVATION_UCI_DIR="$RUN_DIR/.profile/uci"
    fi
    load_activation_uci || return 1
    local proxy_enabled core_only
    config_get_bool proxy_enabled "proxy" "enabled" 0
    config_get_bool core_only "config" "core_only" 0
    if [ "$proxy_enabled" = 0 ] || [ "$core_only" = 1 ]; then
        return 0
    fi
    local PROXY_REDIR_PORT="" PROXY_TPROXY_PORT="" PROXY_FAKE_IP6_RANGE=""
    wait_prepared_proxy_ready "Concord is not ready for the active profile or required listeners. Interception was not updated." || return 1
    local cn_bypass_dir
    cn_bypass_dir=$("$SH_DIR/cn-bypass.sh" path) || return 1
    install_hijack_table "$PROXY_FAKE_IP6_RANGE" "$PROXY_REDIR_PORT" "$PROXY_TPROXY_PORT" "$cn_bypass_dir" || return 1
    touch "$TEMP_DIR/hijack-owned"
    log "Proxy" "Hijack rules atomically updated."
)

apply_firewall_routing_reload() (
    local CONCORD_ACTIVATION_UCI_DIR=""
    if [ -f "$RUN_DIR/.profile/uci/concord_activation" ]; then
        CONCORD_ACTIVATION_UCI_DIR="$RUN_DIR/.profile/uci"
    fi
    load_activation_uci || return 1
    local proxy_enabled core_only
    config_get_bool proxy_enabled "proxy" "enabled" 0
    config_get_bool core_only "config" "core_only" 0
    if [ "$proxy_enabled" = 0 ] || [ "$core_only" = 1 ]; then
        ( CONCORD_PRESERVE_TABLE=0; cleanup_hijack ) || return 1
        return 0
    fi
    ( CONCORD_PRESERVE_TABLE=1; cleanup_hijack ) || return 1
    activate_prepared_proxy
)

uci_reload_fingerprint() {
    CONCORD_FP_DIR="$1" CONCORD_FP_KIND="$2" ucode -e '
        import { cursor } from "uci";
        const dir = getenv("CONCORD_FP_DIR");
        const kind = getenv("CONCORD_FP_KIND");
        const uci = cursor(dir, dir);
        const all = uci.get_all("concord_activation");
        if (type(all) != "object") exit(1);
        function clean(sec, skip) {
            const out = {};
            if (type(sec) != "object") return out;
            for (let k in sort(keys(sec))) {
                if (substr(k, 0, 1) == "." || (skip && index(skip, k) >= 0)) continue;
                out[k] = sec[k];
            }
            return out;
        }
        let result;
        if (kind == "process") {
            result = clean(all.procd, ["fast_reload", "force_restart"]);
        } else {
            result = {
                core_only: all.config?.core_only ?? "0",
                proxy_enabled: all.proxy?.enabled ?? "0",
                tcp_mode: all.proxy?.tcp_mode ?? "",
                udp_mode: all.proxy?.udp_mode ?? "",
                ipv4_proxy: all.proxy?.ipv4_proxy ?? "0",
                ipv6_proxy: all.proxy?.ipv6_proxy ?? "0",
                routing: clean(all.routing),
                tun_device: getenv("CONCORD_FP_TUN_DEV") ?? "",
                fake_ip6_range: getenv("CONCORD_FP_FAKE6") ?? "",
            };
        }
        printf("%J\\n", result);
    '
}

profile_reload_fingerprint() {
    yq -M -p=yaml -o=json -I=0 '{
        "ipv6": .ipv6,
        "listeners": [.listeners | select(tag == "!!seq") | .[] | select(.type == "tun")],
        "tun": .tun,
        "dns": {
            "fake_ip_range": .dns."fake-ip-range"
        }
    } | explode(.)' "$1" | ucode -e '
        import { stdin } from "fs";
        const data = json(stdin.read("all"));
        if (type(data) != "object") exit(1);
        function norm(v) {
            if (type(v) == "array") return map(v, norm);
            if (type(v) != "object") return v;
            const out = {};
            for (let k in sort(keys(v))) out[k] = norm(v[k]);
            return out;
        }
        const tun_listeners = type(data.listeners) == "array" ? data.listeners : [];
        const tun_on = (type(data.tun) == "object" && data.tun.enable === true) || length(tun_listeners) > 0;
        const result = tun_on ? {
            tun: data.tun,
            tun_listeners: tun_listeners,
            ipv6: data.ipv6,
            fake_ip_range: data.dns?.fake_ip_range ?? null,
        } : null;
        printf("%J\\n", norm(result));
    '
}

compute_snapshot_fingerprints() (
    set -o pipefail
    local dir="$1"
    mkdir -p "$dir/fp" || return 1
    uci_reload_fingerprint "$dir/uci" process > "$dir/fp/procd" || return 1
    profile_reload_fingerprint "$dir/core/config.yaml" > "$dir/fp/tun" || return 1
    local CONCORD_ACTIVATION_UCI_DIR="$dir/uci"
    load_activation_uci || return 1
    local proxy_enabled core_only tcp_mode udp_mode ipv4_proxy ipv6_proxy
    local redir_name="" tproxy_name="" tun_name="" redir_port="" tproxy_port="" tun_device=""
    config_get_bool proxy_enabled "proxy" "enabled" 0
    config_get_bool core_only "config" "core_only" 0
    config_get tcp_mode "proxy" "tcp_mode"
    config_get udp_mode "proxy" "udp_mode"
    config_get_bool ipv4_proxy "proxy" "ipv4_proxy" 0
    config_get_bool ipv6_proxy "proxy" "ipv6_proxy" 0
    config_get tun_name "core" "tun_listener_name"
    local fake_ip6_range=""
    fake_ip6_range=$(derived_fake_ip6_range "$dir/core/config.yaml") || return 1
    if [ "$proxy_enabled" = 1 ] && [ "$core_only" = 0 ]; then
        if [ "$tcp_mode" = tun ] || [ "$udp_mode" = tun ]; then
            tun_device=$(CONCORD_TUN_LISTENER="$tun_name" yq -M -r '(.tun | select(.enable) | .device) // ([.listeners | select(tag == "!!seq") | .[] | select(.name == strenv(CONCORD_TUN_LISTENER) and .type == "tun") | .device][0] // "")' "$dir/config.yaml" 2>/dev/null || :)
        fi
        if [ "$ipv4_proxy" = 1 ] || [ "$ipv6_proxy" = 1 ]; then
            if [ "$tcp_mode" = redirect ]; then
                config_get redir_name "core" "redirect_listener_name"
                local redir_target
                redir_target=$(intercept_target redir-port redir "$redir_name" "$dir/config.yaml") || return 1
                redir_port=${redir_target#* }
            fi
            if [ "$tcp_mode" = tproxy ] || [ "$udp_mode" = tproxy ]; then
                config_get tproxy_name "core" "tproxy_listener_name"
                local tproxy_target
                tproxy_target=$(intercept_target tproxy-port tproxy "$tproxy_name" "$dir/config.yaml") || return 1
                tproxy_port=${tproxy_target#* }
            fi
        fi
    fi
    CONCORD_FP_TUN_DEV="$tun_device" CONCORD_FP_FAKE6="$fake_ip6_range" \\
        uci_reload_fingerprint "$dir/uci" routing > "$dir/fp/routing" || return 1
    if [ "$proxy_enabled" = 1 ] && [ "$core_only" = 0 ]; then
        local cn_bypass_dir rendered="$dir/fp/nft.tmp"
        cn_bypass_dir=$("$SH_DIR/cn-bypass.sh" path) || return 1
        CONCORD_PROFILE_PATH="$dir/config.yaml" \\
            CONCORD_FAKE_IP6_RANGE="$fake_ip6_range" \\
            CONCORD_REDIR_PORT="$redir_port" \\
            CONCORD_TPROXY_PORT="$tproxy_port" \\
            CONCORD_ACTIVATION_UCI_DIR="$dir/uci" \\
            CONCORD_CN_BYPASS_DIR="$cn_bypass_dir" \\
            utpl -S "$HIJACK_UT" > "$rendered" || return 1
        [ -s "$rendered" ] || return 1
        sha256sum "$rendered" | awk '{ print $1 }' > "$dir/fp/nft.sha256" || return 1
        rm -f "$rendered"
        [ -s "$dir/fp/nft.sha256" ] || return 1
    else
        printf 'disabled\\n' > "$dir/fp/nft.sha256" || return 1
    fi
)

classify_service_reload() (
    local prev="$1" next="$2" want_hijack=0
    if [ "${force_restart:-0}" = 1 ] ||
        [ ! -f "$STARTED_FLAG_PATH" ] ||
        [ ! -f "$prev/controller.json" ] ||
        [ ! -f "$prev/fp/procd" ] ||
        [ ! -f "$prev/fp/tun" ] ||
        [ ! -f "$prev/fp/routing" ] ||
        [ ! -f "$prev/fp/nft.sha256" ] ||
        [ ! -f "$next/fp/procd" ] ||
        [ ! -f "$next/fp/tun" ] ||
        [ ! -f "$next/fp/routing" ] ||
        [ ! -f "$next/fp/nft.sha256" ]; then
        printf 'restart\\n'
        return 0
    fi
    if ! cmp -s "$prev/controller.json" "$next/controller.json" ||
        ! cmp -s "$prev/fp/procd" "$next/fp/procd" ||
        ! cmp -s "$prev/fp/tun" "$next/fp/tun"; then
        printf 'restart\\n'
        return 0
    fi
    if [ "$proxy_enabled" = 1 ] && [ "$core_only" = 0 ]; then
        want_hijack=1
    fi
    if ! cmp -s "$prev/fp/routing" "$next/fp/routing"; then
        printf 'firewall-routing\\n'
        return 0
    fi
    if [ "$want_hijack" = 1 ]; then
        if [ ! -f "$TEMP_DIR/hijack-owned" ]; then
            printf 'firewall-routing\\n'
            return 0
        fi
        if ! cmp -s "$prev/fp/nft.sha256" "$next/fp/nft.sha256" ||
            ! nft list table inet concord >/dev/null 2>&1 ||
            [ -f "$TEMP_DIR/hijack-guard" ]; then
            printf 'firewall-nft\\n'
            return 0
        fi
    elif [ -f "$TEMP_DIR/hijack-owned" ] || nft list table inet concord >/dev/null 2>&1; then
        printf 'firewall-routing\\n'
        return 0
    fi
    printf 'hot\\n'
)

wait_running_profile() {
    local attempt=1
    while [ "$attempt" -le 15 ]; do
        running_profile_matches "$1" "$2" 2>/dev/null && return 0
        [ "$attempt" = 15 ] || sleep 1
        attempt=$((attempt + 1))
    done
    return 1
}

record_profile_reload() (
    local candidate="$1" run="$2" previous="$3" mode="$4"
    mkdir "$candidate/rollback" || return 1
    printf '%s\\n' "$previous" > "$candidate/rollback/previous" || return 1
    cp -p "$run/core/config.yaml" "$candidate/rollback/core.yaml" || return 1
    case "$mode" in
        restart) touch "$candidate/rollback/restart" || return 1 ;;
        firewall-nft) touch "$candidate/rollback/firewall-nft" || return 1 ;;
        firewall-routing) touch "$candidate/rollback/firewall-routing" || return 1 ;;
    esac
    mv "$candidate/rollback" "$run/.profile-reload"
)

recover_profile_reload() {
    local run="$1" live="${2:-1}" journal="$1/.profile-reload" previous restore stop_failed=0 run_state=0
    [ -d "$journal" ] || return 0
    IFS= read -r previous < "$journal/previous" || return 1
    service_run_state || run_state=$?
    if [ "$run_state" != 0 ] && [ "$run_state" != 1 ]; then
        log "Profile" "Could not determine whether Concord is running. Keeping reload recovery state."
        return 1
    fi
    if [ -f "$journal/restart" ] && [ -f "$journal/activation" ] && [ "$run_state" = 0 ]; then
        if ( CONCORD_PRESERVE_TABLE="${CONCORD_PRESERVE_TABLE:-0}"; stop_service_checked ); then
            run_state=1
        else
            stop_failed=1
        fi
    fi
    if [ "$stop_failed" = 1 ]; then
        : # Restore the published snapshot, keeping the journal for a later retry.
    elif [ "$run_state" = 0 ]; then
        if ! running_profile_matches "$journal/core.yaml" "$run"; then
            apply_running_profile "$journal/core.yaml" "$journal" >/dev/null || :
            running_profile_matches "$journal/core.yaml" "$run" || return 1
        fi
    else
        restore=$(mktemp "$run/core/.restore.XXXXXX") || return 1
        if ! cp -p "$journal/core.yaml" "$restore" || ! rename_profile_link "$restore" "$run/core/config.yaml"; then
            rm -f "$restore"
            return 1
        fi
    fi
    if [ "$(readlink "$run/.profile" 2>/dev/null || :)" != "$previous" ]; then
        rm -f "$journal/restore-link" &&
            ln -s "$previous" "$journal/restore-link" &&
            rename_profile_link "$journal/restore-link" "$run/.profile" || return 1
    fi
    [ "$stop_failed" = 0 ] || return 1
    if [ -f "$journal/activation" ]; then
        if [ "$live" = 1 ] && [ -f "$journal/firewall-nft" ] && [ ! -f "$journal/restart" ] && [ "$run_state" = 0 ]; then
            touch "$STARTED_FLAG_PATH" || return 1
            refresh_hijack_table_only || return 1
            sync_service_crontab || return 1
            wait_running_profile "$journal/core.yaml" "$run" || return 1
        elif [ "$live" = 1 ] && [ -f "$journal/firewall-routing" ] && [ ! -f "$journal/restart" ] && [ "$run_state" = 0 ]; then
            touch "$STARTED_FLAG_PATH" || return 1
            apply_firewall_routing_reload || return 1
            sync_service_crontab || return 1
            wait_running_profile "$journal/core.yaml" "$run" || return 1
        else
            ( CONCORD_PRESERVE_TABLE="${CONCORD_PRESERVE_TABLE:-0}"; cleanup ) || return 1
            if [ "$live" = 1 ]; then
                start_prepared_profile && wait_running_profile "$journal/core.yaml" "$run" || return 1
            fi
        fi
    elif [ "$live" = 1 ] && [ "$run_state" = 0 ]; then
        sync_service_crontab || return 1
    fi
    [ "$live" != 0 ] || return 0
    finish_profile_reload "$journal"
}

finish_profile_reload() (
    local journal="$1" finished
    finished=$(mktemp -d "${journal}.done.XXXXXX") || return 1
    if rename_profile_link "$journal" "$finished"; then
        rm -rf "$finished" || log "Profile" "Could not remove the completed reload record."
    else
        rmdir "$finished"
        return 1
    fi
)

publish_service_profile() (
    local candidate="$1" run="$2" activate="${3:-0}" file previous snapshot="" target
    lock_service_profile "$run" || return 1
    [ ! -d "$run/.profile-reload" ] || return 1

    discard_unpublished_profile() {
        [ -n "$snapshot" ] || return 0
        if [ "$(readlink "$run/.profile" 2>/dev/null || :)" != ".profiles/${snapshot##*/}" ]; then
            rm -rf "$snapshot"
        fi
    }
    trap discard_unpublished_profile EXIT

    for file in core/config.yaml controller.json config.yaml; do
        [ -f "$candidate/$file" ] || return 1
    done
    mkdir -p "$run/.profiles" || return 1
    previous=$(readlink "$run/.profile" 2>/dev/null || :)
    if [ -z "$previous" ]; then
        [ ! -e "$run/.profile" ] || return 1
        # The old paths must retain their contents while they are switched to aliases.
        snapshot=$(mktemp -d "$run/.profiles/profile.XXXXXX") || return 1
        mkdir "$snapshot/core" || return 1
        for file in core/config.yaml controller.json config.yaml; do
            if [ -f "$run/$file" ]; then
                cp -p "$run/$file" "$snapshot/$file" || return 1
            fi
        done
        previous=".profiles/${snapshot##*/}"
        ln -s "$previous" "$candidate/profile-link" || return 1
        rename_profile_link "$candidate/profile-link" "$run/.profile" || return 1
        snapshot=""
    fi

    for file in config.yaml controller.json; do
        if [ "$(readlink "$run/$file" 2>/dev/null || :)" != ".profile/$file" ]; then
            ln -s ".profile/$file" "$candidate/profile-alias" || return 1
            rename_profile_link "$candidate/profile-alias" "$run/$file" || return 1
        fi
    done

    snapshot=$(mktemp -d "$run/.profiles/profile.XXXXXX") || return 1
    mkdir "$snapshot/core" || return 1
    for file in core/config.yaml controller.json config.yaml; do
        mv -f "$candidate/$file" "$snapshot/$file" || return 1
    done
    if [ -d "$candidate/uci" ]; then
        mv "$candidate/uci" "$snapshot/uci" || return 1
    fi
    if [ -d "$candidate/fp" ]; then
        mv "$candidate/fp" "$snapshot/fp" || return 1
    fi
    target=".profiles/${snapshot##*/}"
    ln -s "$target" "$candidate/profile-link" || return 1
    if [ "$activate" != 0 ]; then
        record_profile_reload "$candidate" "$run" "$previous" "$activate" || return 1
    fi
    case "$activate" in
        1|hot|firewall-nft|firewall-routing)
            apply_running_profile "$snapshot/core/config.yaml" "$candidate" > "$candidate/apply-error" || return 1
            ;;
    esac
    # No reader sees any newly published file until the whole snapshot is selected.
    rename_profile_link "$candidate/profile-link" "$run/.profile" || return 1
    snapshot=""

    for file in "$run"/.profiles/profile.*; do
        [ -d "$file" ] || continue
        case ".profiles/${file##*/}" in "$previous"|"$target") continue ;; esac
        rm -rf "$file"
    done
    return 0
)

prepare_service_profile() (
    set -o pipefail
    local candidate validation_input="${1:-}" activate="${2:-0}" mode_file="${3:-}"
    candidate=$(mktemp -d "$RUN_DIR/.candidate.XXXXXX") || return 1
    reject_profile() {
        log "Profile" "$1"
        CONCORD_CONFIG_ERROR="$1" yq -n -o=json '{"error": strenv(CONCORD_CONFIG_ERROR)}' > "$candidate/config-check.json"
    }
    publish_config_check() {
        local result=$?
        if [ -n "$validation_input" ]; then
            rm -rf "$candidate"
            exit "$result"
        fi
        if [ ! -s "$candidate/config-check.json" ] && [ "$result" != 0 ]; then
            reject_profile "Could not prepare the Concord configuration. Check the application and core logs."
        fi
        if [ -s "$candidate/config-check.json" ]; then
            mv -f "$candidate/config-check.json" "$RUN_DIR/config-check.json" || result=1
        fi
        rm -rf "$candidate"
        exit "$result"
    }
    trap publish_config_check EXIT
    [ -n "$validation_input" ] || "$SH_DIR/first-boot.sh" || return 1
    config_load concord
    local profile core_only proxy_ipv6_prefer force_restart
    config_get profile "config" "profile"
    config_get_bool core_only "config" "core_only" 0
    config_get_bool proxy_ipv6_prefer "mixin" "proxy_ipv6_prefer" 0
    config_get_bool force_restart "procd" "force_restart" 0
""" + settings + """
    if [ -z "$validation_input" ] && [ "$proxy_enabled" = 1 ] && [ "$core_only" = 0 ] && host_has_nikki; then
        reject_profile "Disable the existing Nikki before enabling transparent proxying."
        return 1
    fi
    RUN_PROFILE_PATH="$candidate/config.yaml"
""" + generate + """
    local parallel=0
    host_has_nikki && parallel=1
    local check_status=0
    CONCORD_PROXY_TCP_IPV6_PREFER="$proxy_ipv6_prefer" \\
        CONCORD_PARALLEL="$parallel" CONCORD_PUBLISHED_RUN="$RUN_DIR" "$PROG" -d "$candidate" --prepare 2>&1 |
        "$LOG_WRITER" "$CORE_LOG_PATH" || check_status=$?
    if [ "$check_status" != 0 ]; then
        log "Profile" "Concord rejected the generated config. Check the core log."
        return 1
    fi
    [ -z "$validation_input" ] || return 0
    if [ "$parallel" = 1 ]; then
        local original_profile=/etc/nikki/run/config.yaml
        if [ ! -r "$original_profile" ]; then
            reject_profile "Cannot check the active Nikki ports. Stop Nikki before starting Concord."
            return 1
        fi
        # Compare only ports. The existing Nikki configuration is never modified.
        if ! profile_ports "$original_profile" > "$candidate/nikki-ports"; then
            reject_profile "Cannot read the active Nikki ports. Stop Nikki before starting Concord."
            return 1
        fi
        {
            profile_ports "$candidate/core/config.yaml" || return 1
            jsonfilter -i "$candidate/controller.json" -e '@.Listen' -e '@.TLSListen' |
                awk -F: '$NF ~ /^[0-9]+$/ { print $NF }'
        } > "$candidate/concord-ports"
        if grep -qFx -f "$candidate/nikki-ports" "$candidate/concord-ports"; then
            reject_profile "Ports overlap with the running Nikki. Stop Nikki or configure different ports for testing."
            return 1
        fi
    fi
    mkdir -p "$RUN_DIR/core/providers/rule" "$RUN_DIR/core/providers/proxy" || return 1
    mkdir "$candidate/uci" || return 1
    # A private copy of the applied UCI lets rollback restore the previous procd and firewall settings.
    uci -q export concord | sed '/^package /d' > "$candidate/uci/concord_activation" || return 1
    compute_snapshot_fingerprints "$candidate" || rm -rf "$candidate/fp"
    if [ "$activate" = auto ]; then
        activate=$(classify_service_reload "$RUN_DIR/.profile" "$candidate")
    fi
    if [ -n "$mode_file" ]; then
        printf '%s\\n' "$activate" > "$mode_file" || return 1
    fi
    local publish_mode="$activate"
    [ "$publish_mode" != start ] || publish_mode=0
    if ! publish_service_profile "$candidate" "$RUN_DIR" "$publish_mode"; then
        local apply_error=""
        if [ -s "$candidate/apply-error" ]; then
            IFS= read -r apply_error < "$candidate/apply-error" || :
        fi
        reject_profile "${apply_error:-Could not publish the Concord configuration.}"
        return 1
    fi
)

"""
init = (
    init[:settings_start] + init[settings_end:start]
    + '\tif [ "$prepared" != 1 ]; then\n'
    + '\t\tprepare_service_profile || return 1\n'
    + '\tfi\n'
    + init[activate:]
)
init = init.replace('start_service() {\n', prepare + """start_service() {
    CONCORD_START_REQUESTED=0
    CONCORD_START_STATUS=0
    CONCORD_COLD_RECOVERY=0
    register_service_instance "$@" || CONCORD_START_STATUS=$?
    return "$CONCORD_START_STATUS"
}

register_service_instance() {
""", 1)
init = replace_once(
    init,
    'reload_service() {\n\tcleanup\n\tstart\n}',
    """extra_command "stop_for_removal" "Stop the service and check firewall cleanup"

stop_for_removal() {
    procd_lock || return 1
    stop_service_checked
}

stop_service_checked() {
    local service instance="${1:-}" request status=0 state attempt
    service=$(basename "${basescript:-${initscript:-concord}}") || return 1
    stop_service "$@" || return $?
    request=$(CONCORD_PROCD_SERVICE="$service" CONCORD_PROCD_INSTANCE="$instance" ucode -e '
        const request = { name: getenv("CONCORD_PROCD_SERVICE") };
        const instance = getenv("CONCORD_PROCD_INSTANCE");
        if (instance) request.instance = instance;
        printf("%J", request);
    ') || return 1
    # procd_kill can lose the ubus exit status. A successful delete also replies
    # before procd has reaped the process, so confirm the instance is gone.
    ubus -t 3 call service delete "$request" >/dev/null 2>&1 || status=$?
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        state=$(ubus -t 3 call service list "$request") || return 1
        if CONCORD_PROCD_STATE="$state" CONCORD_PROCD_SERVICE="$service" CONCORD_PROCD_INSTANCE="$instance" ucode -e '
            const state = json(getenv("CONCORD_PROCD_STATE"));
            const name = getenv("CONCORD_PROCD_SERVICE");
            const instance = getenv("CONCORD_PROCD_INSTANCE");
            if (type(state) != "object") exit(1);
            if (!(name in state)) exit(0);
            const instances = state[name]?.instances;
            exit(instance && type(instances) == "object" && !(instance in instances) ? 0 : 1);
        '; then
            service_stopped
            return
        fi
        [ "$status" = 0 ] || return "$status"
        [ "$attempt" = 10 ] || sleep 1
    done
    return 1
}

restart_service_with_policy() {
    local strict_guard="$1" stop_status=0 start_status=0 enabled=0 guarded=0 guard_status=0
    shift
    procd_lock || return 1
    if ! config_load concord 2>/dev/null; then
        if [ "$strict_guard" = 1 ]; then
            log "Proxy" "Could not load UCI configuration. Scheduled restart aborted to keep the running service."
            return 1
        fi
        log "Proxy" "Could not load UCI configuration. Proceeding with manual restart."
    else
        config_get_bool enabled "config" "enabled" 0
    fi
    if [ "$enabled" = 1 ]; then
        install_restart_guard || guard_status=$?
        if [ "$guard_status" != 0 ]; then
            if [ "$strict_guard" = 1 ]; then
                log "Proxy" "Transition guard could not be installed. Scheduled restart aborted to keep the running service."
                if [ -f "$TEMP_DIR/hijack-guard" ] || [ -f "$TEMP_DIR/hijack-guard-backup.nft" ]; then
                    recover_transition_guard || :
                fi
                return 1
            fi
            log "Proxy" "Transition guard could not be installed. Proceeding with an unguarded manual restart; a brief protection gap may occur."
        elif [ -f "$TEMP_DIR/hijack-guard" ]; then
            guarded=1
        fi
    fi
    trap '' TERM
    ( CONCORD_PRESERVE_TABLE="$guarded"; stop_service_checked "$@" ) || stop_status=$?
    trap - TERM
    if [ "$stop_status" != 0 ]; then
        if [ -f "$TEMP_DIR/hijack-guard" ] || [ -f "$TEMP_DIR/hijack-guard-backup.nft" ]; then
            recover_transition_guard || :
        fi
        return "$stop_status"
    fi
    start "$@" || start_status=$?
    if [ "$start_status" = 0 ]; then
        if [ -f "$TEMP_DIR/hijack-guard" ]; then
            if ! ( CONCORD_PRESERVE_TABLE=0; cleanup_hijack ); then
                log "Proxy" "Could not remove the transition guard table after restart."
                start_status=1
            fi
        else
            rm -f "$TEMP_DIR/hijack-guard-backup.nft"
        fi
    elif [ -f "$TEMP_DIR/hijack-guard" ] || [ -f "$TEMP_DIR/hijack-guard-backup.nft" ]; then
        recover_transition_guard || :
    fi
    return "$start_status"
}

extra_command "scheduled_restart" "Restart the service on schedule with transition guard"

scheduled_restart() {
    restart_service_with_policy 1 "$@"
}

restart() {
    restart_service_with_policy 0 "$@"
}

reload_service() (
    prepare_files
    mkdir -p "$RUN_DIR" || return 1
    config_load concord || return 1
    local enabled upgrade=0
    config_get_bool enabled "config" "enabled" 0
    if [ "${1:-}" = after-upgrade ]; then
        upgrade=1
    fi
    lock_service_profile "$RUN_DIR" || return 1
    local CONCORD_PROFILE_LOCKED=1 failed=0 journal="$RUN_DIR/.profile-reload"
    if [ "$upgrade" = 1 ]; then
        local active_pid upgrade_state=0
        [ "$enabled" = 1 ] || return 0
        service_run_state || upgrade_state=$?
        if [ "$upgrade_state" = 1 ]; then
            return 0
        elif [ "$upgrade_state" != 0 ]; then
            return 1
        fi
        active_pid=$(ubus -t 3 call service list '{"name":"concord"}') || return 1
        active_pid=$(printf '%s' "$active_pid" | jsonfilter -e '@.concord.instances.concord.pid')
        [ -n "$active_pid" ] && [ "$active_pid" = "${2:-}" ] || return 0
    fi
    if [ "$enabled" != 1 ]; then
        stop_service_checked
        return
    fi
    if ! recover_profile_reload "$RUN_DIR"; then
        log "Profile" "Previous reload recovery is still pending."
        return 1
    fi
    local requested=start mode=start mode_file
    if [ "$upgrade" = 1 ]; then
        # The old process must keep its configuration until it has stopped.
        requested=restart
    elif service_run_state; then
        requested=auto
    else
        local reload_run_state=$?
        if [ "$reload_run_state" != 1 ]; then
            log "Profile" "Could not determine whether Concord is running. Aborting reload."
            return 1
        fi
    fi
    mode_file=$(mktemp "$RUN_DIR/.reload-mode.XXXXXX") || return 1
    trap 'rm -f "$mode_file"' EXIT
    prepare_service_profile "" "$requested" "$mode_file" || failed=1
    if [ "$failed" = 0 ]; then
        IFS= read -r mode < "$mode_file" || failed=1
    fi
    if [ "$failed" = 0 ]; then
        local guarded=0
        case "$mode" in
            hot)
                verify_prepared_proxy || failed=1
                if [ "$failed" = 0 ]; then
                    sync_service_crontab || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    wait_running_profile "$RUN_DIR/.profile/core/config.yaml" "$RUN_DIR" || failed=1
                fi
                ;;
            firewall-nft)
                if [ -d "$journal" ]; then
                    touch "$journal/activation" || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    refresh_hijack_table_only || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    sync_service_crontab || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    wait_running_profile "$RUN_DIR/.profile/core/config.yaml" "$RUN_DIR" || failed=1
                fi
                ;;
            firewall-routing)
                if [ -d "$journal" ]; then
                    touch "$journal/activation" || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    apply_firewall_routing_reload || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    sync_service_crontab || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    wait_running_profile "$RUN_DIR/.profile/core/config.yaml" "$RUN_DIR" || failed=1
                fi
                ;;
            restart)
                local prev_snap="" guard_status=0
                if [ -f "$journal/previous" ]; then
                    IFS= read -r prev_snap < "$journal/previous" || :
                fi
                if [ -n "$prev_snap" ] && [ -d "$RUN_DIR/$prev_snap" ]; then
                    install_restart_guard "$RUN_DIR/$prev_snap" || guard_status=$?
                else
                    install_restart_guard || guard_status=$?
                fi
                if [ "$guard_status" != 0 ]; then
                    if [ "$upgrade" = 1 ]; then
                        log "Proxy" "Transition guard could not be installed during post-upgrade restart. Proceeding with an unguarded restart; a brief protection gap may occur."
                    else
                        log "Proxy" "Transition guard could not be installed. Aborting restart and keeping the running service."
                        failed=1
                    fi
                fi
                if [ "$failed" = 0 ]; then
                    [ ! -f "$TEMP_DIR/hijack-guard" ] || guarded=1
                    if [ -d "$journal" ]; then
                        touch "$journal/activation" || failed=1
                    fi
                fi
                if [ "$failed" = 0 ]; then
                    ( CONCORD_PRESERVE_TABLE="$guarded"; stop_service_checked ) || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    start_prepared_profile || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    wait_running_profile "$RUN_DIR/.profile/core/config.yaml" "$RUN_DIR" || failed=1
                fi
                if [ "$failed" = 0 ] && [ -f "$TEMP_DIR/hijack-guard" ]; then
                    ( CONCORD_PRESERVE_TABLE=0; cleanup_hijack ) || failed=1
                fi
                ;;
            *)
                cleanup || failed=1
                if [ "$failed" = 0 ]; then
                    start_prepared_profile || failed=1
                fi
                if [ "$failed" = 0 ]; then
                    wait_running_profile "$RUN_DIR/.profile/core/config.yaml" "$RUN_DIR" || failed=1
                fi
                ;;
        esac
        if [ "$failed" = 0 ] && [ -d "$journal" ]; then
            finish_profile_reload "$journal" || failed=1
        fi
    fi
    if [ "$failed" = 1 ]; then
        local preserve_guard=0 prefer_snapshot=0
        [ ! -f "$TEMP_DIR/hijack-guard" ] || preserve_guard=1
        if ! ( CONCORD_PRESERVE_TABLE="$preserve_guard"; recover_profile_reload "$RUN_DIR" ); then
            log "Profile" "Could not restore the previous activation. Recovery state was retained."
            if [ -f "$journal/previous" ]; then
                local prev_link=""
                IFS= read -r prev_link < "$journal/previous" || :
                [ "$(readlink "$RUN_DIR/.profile" 2>/dev/null || :)" = "$prev_link" ] || prefer_snapshot=1
            fi
        fi
        if [ -f "$TEMP_DIR/hijack-guard" ] || [ -f "$TEMP_DIR/hijack-guard-backup.nft" ]; then
            recover_transition_guard "$prefer_snapshot" || :
        fi
        return 1
    fi
)""",
)
init = replace_once(
    init,
    init[init.index("\t\t# wait for tun device online\n"):init.index("\t\t# fix compatible with dockerd\n", init.index("service_started() {"))],
    """\t\tif [ "$tun_enable" = 1 ]; then
\t\t\ttun_interval=$(printf "%s" "$tun_interval" | sed "s/^0*//")
\t\t\ttun_timeout=$(printf "%s" "$tun_timeout" | sed "s/^0*//")
\t\t\ttun_timeout=${tun_timeout:-0}
\t\t\tcase "$tun_interval" in
\t\t\t\t""|*[!0-9]*) log "Proxy" "TUN interval must be a positive integer."; return 1 ;;
\t\t\tesac
\t\t\tif ! [ "$tun_interval" -gt 0 ] 2>/dev/null; then
\t\t\t\tlog "Proxy" "TUN interval must be a positive integer."
\t\t\t\treturn 1
\t\t\tfi
\t\t\tcase "$tun_timeout" in
\t\t\t\t*[!0-9]*) log "Proxy" "TUN timeout must be a nonnegative integer."; return 1 ;;
\t\t\tesac
\t\t\tif ! [ "$tun_timeout" -ge 0 ] 2>/dev/null; then
\t\t\t\tlog "Proxy" "TUN timeout must be a nonnegative integer."
\t\t\t\treturn 1
\t\t\tfi
\t\t\tlocal wait_interval
\t\t\tlog "Proxy" "Waiting for tun device online within $tun_timeout seconds..."
\t\t\twhile ! ip -j link show dev "$tun_device" 2>/dev/null | jsonfilter -q -e "@[@['flags'][@='UP']]" >/dev/null 2>&1; do
\t\t\t\tif [ "$tun_timeout" -eq 0 ]; then
\t\t\t\t\tlog "Proxy" "Timeout, TUN device is not online."
\t\t\t\t\treturn 1
\t\t\t\tfi
\t\t\t\twait_interval="$tun_interval"
\t\t\t\t[ "$wait_interval" -le "$tun_timeout" ] || wait_interval="$tun_timeout"
\t\t\t\tsleep "$wait_interval" || return 1
\t\t\t\ttun_timeout=$((tun_timeout - wait_interval))
\t\t\tdone
\t\t\tlog "Proxy" "TUN device is online."
\t\tfi
\t\tlocal PROXY_REDIR_PORT="" PROXY_TPROXY_PORT="" PROXY_FAKE_IP6_RANGE=""
\t\twait_prepared_proxy_ready "Concord is not ready for the active profile or required listeners. Interception was not installed." || return 1
\t\tlocal fake_ip6_range="$PROXY_FAKE_IP6_RANGE" redir_port="$PROXY_REDIR_PORT" tproxy_port="$PROXY_TPROXY_PORT"
\t\ttouch "$TEMP_DIR/hijack-owned"
""",
)
init = replace_once(
    init,
    """\tlocal dns_mode; dns_mode=$(yq -M '.dns.enhanced-mode // ""' "$RUN_PROFILE_PATH")
\tlocal fake_ip6_range; fake_ip6_range=$(yq -M '.dns.fake-ip-range6 // ""' "$RUN_PROFILE_PATH")
""",
    "",
)
init = replace_once(init, 'if [ "$dns_mode" = "fake-ip" ] && [ -n "$fake_ip6_range" ]; then',
    'if [ -n "$fake_ip6_range" ]; then')
# Only successful additions belong to this instance. Route tables can be shared with Nikki.
init = replace_once(
    init,
    '\t\ttouch "$TEMP_DIR/hijack-owned"\n',
    '\t\tif [ -f "$TEMP_DIR/hijack-routing" ] && ! remove_legacy_hijack; then\n'
    '\t\t\tlog "Proxy" "Could not reclaim the old routing resources."\n'
    '\t\t\treturn 1\n'
    '\t\tfi\n'
    '\t\t: >> "$TEMP_DIR/hijack-entries" || return 1\n'
    '\t\ttouch "$TEMP_DIR/hijack-owned"\n',
)
for family in ("-4", "-6"):
    for mode, kind, device in (("tproxy", "local", "lo"), ("tun", "unicast", '"$tun_device"')):
        table = f'"${mode}_route_table"'
        pref = f'"${mode}_rule_pref"'
        mark = f'"${mode}_fw_mark/${mode}_fw_mask"'
        init = replace_once(
            init,
            f"ip {family} route add {kind} default dev {device} table {table}",
            f"add_hijack_route {family} {kind} {device} {table} || {{ abort_hijack; return 1; }}",
        )
        init = replace_once(
            init,
            f"ip {family} rule add pref {pref} fwmark {mark} table {table}",
            f"add_hijack_rule {family} {pref} {mark} {table} || {{ abort_hijack; return 1; }}",
        )
init = replace_once(
    init,
    '\t\t\tip link add "$dummy_device" type dummy\n'
    '\t\t\tip link set dev "$dummy_device" up\n'
    '\t\t\tip -6 route add "$fake_ip6_range" dev "$dummy_device"\n',
    '\t\t\tip link add "$dummy_device" type dummy || { abort_hijack; return 1; }\n'
    '\t\t\tif ! printf "dummy\\t%s\\n" "$dummy_device" >> "$TEMP_DIR/hijack-entries"; then\n'
    '\t\t\t\tip link del dev "$dummy_device"\n'
    '\t\t\t\tabort_hijack\n'
    '\t\t\t\treturn 1\n'
    '\t\t\tfi\n'
    '\t\t\tip link set dev "$dummy_device" up && ip -6 route add "$fake_ip6_range" dev "$dummy_device" ||\n'
    '\t\t\t\t{ abort_hijack; return 1; }\n',
)
init = replace_once(init, '\t\t\t$FIREWALL_INCLUDE_SH\n', '')
begin = init.index('\t\t# hijack\n')
end = init.index('\n\tfi\n}', begin)
init = init[:begin] + """\t\tif [ "$tun_enable" = 1 ]; then
\t\t\tprintf '%s\\n' "$tun_device" > "$TEMP_DIR/tun-device" &&
\t\t\t\t"$FIREWALL_INCLUDE_SH" || { abort_hijack; return 1; }
\t\tfi
\t\tlocal cn_bypass_dir
\t\tcn_bypass_dir=$("$SH_DIR/cn-bypass.sh" path) || { abort_hijack; return 1; }
\t\tif ! install_hijack_table "$fake_ip6_range" "$redir_port" "$tproxy_port" "$cn_bypass_dir"; then
\t\t\tabort_hijack
\t\t\treturn 1
\t\tfi
\t\tlog "Proxy" "Hijack successful."\n""" + init[end:]
init = replace_once(
    init,
    """service_started() {
\t# check if started
\tif [ ! -f "$STARTED_FLAG_PATH" ]; then
\t\treturn
\tfi
""",
    """service_started() {
    (
    [ "${CONCORD_START_STATUS:-0}" = 0 ] || return "$CONCORD_START_STATUS"
    [ "${CONCORD_START_REQUESTED:-1}" != 0 ] || return 0
    local journal="$RUN_DIR/.profile-reload"
    [ -f "$STARTED_FLAG_PATH" ] || [ -f "$journal/activation" ] || return 0
    lock_service_profile "$RUN_DIR" || return 1
    if [ ! -f "$STARTED_FLAG_PATH" ]; then
        [ ! -f "$journal/activation" ]
        return
    fi
    if [ "${CONCORD_COLD_RECOVERY:-0}" = 1 ]; then
        wait_running_profile "$journal/core.yaml" "$RUN_DIR" || return 1
        activate_prepared_proxy || return 1
        finish_profile_reload "$journal"
    else
        activate_prepared_proxy
    fi
    )
}

activate_prepared_proxy() {
""",
)
begin = init.index("start_service() {")
anchor = init.index("\tconfig_load concord\n", begin)
init = init[:anchor] + init[anchor:].replace("\tconfig_load concord\n", """\tlocal prepared="${CONCORD_PROFILE_PREPARED:-0}"
\tif [ "$prepared" != 1 ] && [ -d "$RUN_DIR/.profile-reload" ]; then
\t\tlocal enabled
\t\tconfig_load concord || return 1
\t\tconfig_get_bool enabled "config" "enabled" 0
\t\t[ "$enabled" = 1 ] || return 0
\t\tlock_service_profile "$RUN_DIR" || return 1
\t\tCONCORD_PROFILE_LOCKED=1
\t\tif ! recover_profile_reload "$RUN_DIR" 0; then
\t\t\tlog "Profile" "Previous reload recovery is still pending."
\t\t\treturn 1
\t\tfi
\t\tCONCORD_COLD_RECOVERY=1
\t\tprepared=1
\t\tlocal CONCORD_ACTIVATION_UCI_DIR=""
\t\tif [ -f "$RUN_DIR/.profile/uci/concord_activation" ]; then
\t\t\tCONCORD_ACTIVATION_UCI_DIR="$RUN_DIR/.profile/uci"
\t\tfi
\tfi
\tload_activation_uci || return 1
""", 1)
begin = init.index("activate_prepared_proxy() {")
anchor = init.index("\tconfig_load concord\n", begin)
init = init[:anchor] + init[anchor:].replace("\tconfig_load concord\n", """\tlocal CONCORD_ACTIVATION_UCI_DIR=""
\tif [ -f "$RUN_DIR/.profile/uci/concord_activation" ]; then
\t\tCONCORD_ACTIVATION_UCI_DIR="$RUN_DIR/.profile/uci"
\tfi
\tload_activation_uci || return 1
""", 1)
init = replace_once(init, '\t\tlog "App" "Core is not executable."\n\t\tlog "App" "Exit."\n\t\treturn',
    '\t\tlog "App" "Core is not executable."\n\t\tlog "App" "Exit."\n\t\treturn 1')
init = replace_once(init, '\t# set started flag\n\ttouch "$STARTED_FLAG_PATH"',
    '\t# set started flag\n\ttouch "$STARTED_FLAG_PATH" || return 1\n\tCONCORD_START_REQUESTED=1')
begin = init.index('\t\t# delete routing policy\n')
end = init.index('\t\t# delete hijack\n', begin)
init = init[:begin] + """\t\tlocal device shared=0 current=0 routing_failed=0 bridge_failed=0
\t\tdevice=$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)
\t\thost_has_nikki && shared=1
\t\trestore_bridge_filter "$BRIDGE_NF_CALL_IPTABLES_FLAG_PATH" net.bridge.bridge-nf-call-iptables "$shared" || bridge_failed=1
\t\trestore_bridge_filter "$BRIDGE_NF_CALL_IP6TABLES_FLAG_PATH" net.bridge.bridge-nf-call-ip6tables "$shared" || bridge_failed=1
\t\tif [ "$bridge_failed" = 1 ]; then
\t\t\tlog "Proxy" "Could not restore bridge filtering. Keeping its cleanup records."
\t\tfi
\t\tif [ -f "$TEMP_DIR/hijack-entries" ]; then
\t\t\tcurrent=1
\t\t\tif remove_hijack_entries rules "$shared" && remove_hijack_entries routes "$shared"; then
\t\t\t\trm -f "$TEMP_DIR/hijack-entries"
\t\t\telse
\t\t\t\tlog "Proxy" "Could not remove all owned routes. Keeping their cleanup records."
\t\t\t\trouting_failed=1
\t\t\tfi
\t\tfi
\t\tif [ "$shared" = 0 ] && { [ -f "$TEMP_DIR/hijack-routing" ] || [ "$current" = 0 ]; } && ! remove_legacy_hijack; then
\t\t\tlog "Proxy" "Could not remove the old routes. Keeping their cleanup record."
\t\t\trouting_failed=1
\t\tfi
\t\tif [ "$routing_failed" = 0 ] && [ "$bridge_failed" = 0 ] && [ ! -f "$TEMP_DIR/hijack-routing" ] && { [ "$shared" = 0 ] || [ "$current" = 1 ]; }; then
\t\t\tif [ "${CONCORD_PRESERVE_TABLE:-0}" = 1 ]; then
\t\t\t\trm -f "$TEMP_DIR/tun-device"
\t\t\telif [ ! -f "$TEMP_DIR/hijack-entries" ]; then
\t\t\t\trm -f "$TEMP_DIR/tun-device" "$TEMP_DIR/hijack-owned"
\t\t\tfi
\t\tfi
""" + init[end:]
init = replace_once(init, '\tif [ -f "$TEMP_DIR/hijack-owned" ]; then\n',
                    '\tif [ -f "$TEMP_DIR/hijack-owned" ] || [ -f "$TEMP_DIR/hijack-routing" ]; then\n')
init = replace_once(init, '\t\trm -f "$TEMP_DIR/hijack-owned"\n\tfi\n', '\tfi\n')
# Share ownership-aware cleanup between failed activation and normal teardown.
begin = init.index('\tif [ -f "$TEMP_DIR/hijack-owned" ]', init.index('\ncleanup() {'))
end = init.index('\t# delete cron\n', begin)
hijack_cleanup = init[begin:init.index('\t\t# revert fix compatible with dockerd\n', begin)] + '\tfi\n'
init = init[:begin] + '\tcleanup_hijack\n' + init[end:]
init = replace_once(
    init,
    '\ncleanup() {',
    '\nrestore_bridge_filter() {\n'
    '\t[ -f "$1" ] || return 0\n'
    '\t[ "$3" = 1 ] || sysctl -q -w "$2=1" || return 1\n'
    '\trm -f "$1"\n'
    '}\n\n'
    'cleanup_hijack() (\n'
    '\t[ -d "$TEMP_DIR" ] || return 0\n'
    '\texec 8>>"$TEMP_DIR/fw4-include.lock" || return 1\n'
    '\tflock -x 8 || return 1\n'
    + hijack_cleanup + ')\n\n'
    'abort_hijack() {\n'
    '\tlog "Proxy" "Hijack failed. Cleaning up routing and firewall changes."\n'
    '\trm -f "$STARTED_FLAG_PATH"\n'
    '\t( CONCORD_PRESERVE_TABLE=0; cleanup_hijack )\n'
    '}\n\ncleanup() {',
)
init = replace_once(init, '\trm -f "$STARTED_FLAG_PATH"\n\tcleanup_hijack\n\t# delete cron\n', """\t(
\t\tif [ -d "$RUN_DIR" ]; then
\t\t\tlock_service_profile "$RUN_DIR" || exit 1
\t\tfi
\t\trm -f "$STARTED_FLAG_PATH"
\t\tcleanup_hijack
\t) || return 1
\t# delete cron
""")
# The procd instance lives in services/concord even when its UCI defaults match Nikki.
init = replace_once(
    init,
    '\tconfig_get cgroup_name "routing" "cgroup_name" "concord"',
    '\tconfig_get cgroup_name "routing" "cgroup_name" "concord"\n'
    '\t[ "$cgroup_name" != nikki ] || cgroup_name=concord',
)
for path in ("APP_LOG_PATH", "CORE_LOG_PATH"):
    init = init.replace(f'echo -n > "${path}"', f'"$LOG_WRITER" --clear "${path}"')
# Keep the cleanup records until the dedicated firewall table has been removed.
init = replace_once(
    init,
    '\t\t# delete hijack\n\t\tnft delete table inet concord > /dev/null 2>&1\n',
    '',
)
init = replace_once(
    init,
    '\t\tlocal device shared=0 current=0 routing_failed=0 bridge_failed=0\n',
    """\t\tlocal device shared=0 current=0 routing_failed=0 bridge_failed=0 table_failed=0
        if [ "${CONCORD_PRESERVE_TABLE:-0}" != 1 ]; then
            if ! nft delete table inet concord >/dev/null 2>&1; then
                local tables
                if ! tables=$(nft list tables 2>/dev/null) ||
                    printf '%s\\n' "$tables" | grep -Fxq 'table inet concord'; then
                    log "Proxy" "Could not remove the firewall table. Keeping its cleanup records."
                    table_failed=1
                fi
            fi
            if [ "$table_failed" = 0 ]; then
                rm -f "$TEMP_DIR/hijack-guard" "$TEMP_DIR/hijack-guard-backup.nft"
            fi
        fi
""",
)
init = replace_once(
    init,
    '\t\t\t\trm -f "$TEMP_DIR/hijack-entries"\n',
    '\t\t\t\tif [ "$table_failed" = 0 ] && [ "$bridge_failed" = 0 ]; then\n'
    '\t\t\t\t\tif [ "${CONCORD_PRESERVE_TABLE:-0}" = 1 ]; then\n'
    '\t\t\t\t\t\t: > "$TEMP_DIR/hijack-entries" || routing_failed=1\n'
    '\t\t\t\t\telse\n'
    '\t\t\t\t\t\trm -f "$TEMP_DIR/hijack-entries" || routing_failed=1\n'
    '\t\t\t\t\tfi\n'
    '\t\t\t\tfi\n',
)
init = replace_once(
    init,
    '\t\tif [ "$routing_failed" = 0 ] &&',
    '\t\tif [ "$table_failed" = 0 ] && [ "$routing_failed" = 0 ] &&',
)
anchor = '\n\tfi\n)\n\nabort_hijack() {'
init = replace_once(init, anchor, '\n\t\t[ "$table_failed" = 0 ] && [ "$routing_failed" = 0 ] && [ "$bridge_failed" = 0 ]' + anchor)

# Drop the reference cleanup before installing the ownership-aware fw4 cleanup.
start = init.index('\t\tlocal handles handle\n', init.index('cleanup_hijack() ('))
end = init.index('\n\t\t[ "$table_failed" = 0 ] && [ "$routing_failed" = 0 ] && [ "$bridge_failed" = 0 ]\n', start)
init = init[:start] + init[end:]
init = replace_once(
    init,
    '\t\tdevice=$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)\n',
    """        local fw4 chain handles handle
        if fw4=$(nft --json list table inet fw4 2>/dev/null); then
            for chain in input forward; do
                handles=$(printf '%s\\n' "$fw4" |
                    jsonfilter -q -e "@['nftables'][*]['rule']" |
                    jsonfilter -q -a -e "@[@['chain']='$chain']" |
                    jsonfilter -q -a -e "@[@['comment']='concord']" |
                    jsonfilter -q -a -e "@[*]['handle']")
                for handle in $handles; do
                    if ! nft delete rule inet fw4 "$chain" handle "$handle"; then
                        log "Proxy" "Could not remove an owned fw4 rule. Keeping its cleanup records."
                        table_failed=1
                    fi
                done
            done
        elif ! tables=$(nft list tables 2>/dev/null) ||
            printf '%s\\n' "$tables" | grep -Fxq 'table inet fw4'; then
            log "Proxy" "Could not read the fw4 table. Keeping its cleanup records."
            table_failed=1
        fi
""" + '\t\tdevice=$(cat "$TEMP_DIR/tun-device" 2>/dev/null || :)\n',
)

start = init.index('update_subscription() {')
# Give direct subscription downloads a dedicated effective group.
subscription_direct_gid = 9913
init = (init[:start] + f"SUBSCRIPTION_DIRECT_GID={subscription_direct_gid}\n"
        + (project / "files/update-subscription.sh").read_text())
put("etc/concord/ucode/subscription-metadata.uc", project / "files/subscription-metadata.uc")
start = init.index("\t# cron\n") + len("\t# cron\n")
end = init.index("\t# set started flag\n", start)
init = init[:start] + """\t. "$SH_DIR/cron.sh" || return 1
\tconcord_service_crontab "$scheduled_restart" "$scheduled_restart_cron" "$log_scheduled_clear" "$log_scheduled_clear_cron" || return 1
""" + init[end:]
start = init.index("\t# delete cron\n") + len("\t# delete cron\n")
end = init.index("\n}", start)
init = init[:start] + """\t. "$SH_DIR/cron.sh" || return 1
\tconcord_service_crontab || return 1""" + init[end:]
put("etc/init.d/concord", init, 0o755)
put("etc/concord/scripts/cron.sh", project / "files/cron.sh")

for name in ("geoip_cn.nft", "geoip6_cn.nft"):
    put(f"usr/share/concord/cn-bypass/{name}", project / "files/cn-bypass" / name)

for directory in ("scripts", "ucode"):
    for file in (upstream / directory).iterdir():
        content = renamed(file.read_text()).replace('$RUN_DIR/providers', '$RUN_DIR/core/providers')
        if file.name == "include.sh":
            content = replace_once(content, '# log\n', '# log\nLOG_WRITER="/usr/libexec/concord-log"\n')
            content = replace_once(
                content,
                '>> "$APP_LOG_PATH"',
                '| "$LOG_WRITER" "$APP_LOG_PATH"',
            )
        if file.name == "debug.sh":
            content = content.replace("Nikki Debug Info", "Concord Debug Info")
            content = replace_once(
                content,
                '\topkg list-installed "concord"\n\topkg list-installed "luci-app-concord"',
                '\topkg list-installed "luci-app-concord"',
            )
            content = replace_once(
                content,
                '\tapk list -I "concord"\n\tapk list -I "luci-app-concord"\nfi',
                '\tapk list -I "luci-app-concord"\nfi\n/etc/concord/scripts/core.sh -v',
            )
        if file.name == "include.uc":
            content = replace_once(
                content,
                "const process = popen('yq -M -p yaml -o json /etc/concord/run/config.yaml');",
                "const profile_path = getenv('CONCORD_PROFILE_PATH') || '/etc/concord/run/config.yaml';\n"
                "\tconst process = popen(`yq -M -p yaml -o json '${replace(profile_path, \"'\", \"'\\\\''\")}'`);",
            )
        if file.name == "mixin.uc":
            content = replace_once(
                content,
                'size_limit: section.file_size_limit',
                "'size-limit': uci_int(section.file_size_limit)",
            )
            tun_stack = "config['tun']['stack'] = uci.get('concord', 'mixin', 'tun_stack');"
            content = replace_once(content, tun_stack, tun_stack + """
const congestion = uci.get('concord', 'mixin', 'tun_congestion_controller');
if (index(['cubic', 'reno', 'bbr'], congestion) >= 0)
config['tun']['congestion-controller'] = congestion;""")
        if file.name == "hijack.ut":
            content = content.replace("/etc/concord/nftables/", "{{ cn_bypass_dir }}/")
            # Use the actual procd cgroup, independent of the cgroupfs v1 name.
            content = replace_once(
                content,
                "const uci = cursor();",
                "const cn_bypass_dir = getenv('CONCORD_CN_BYPASS_DIR') || '/usr/share/concord/cn-bypass';\n"
                "\tconst activation_dir = getenv('CONCORD_ACTIVATION_UCI_DIR');\n"
                "\tconst uci = activation_dir ? cursor(activation_dir, activation_dir) : cursor();\n"
                "\tconst proxy_config = activation_dir ? 'concord_activation' : 'concord';",
            )
            content = (content.replace("uci.get('concord',", "uci.get(proxy_config,")
                       .replace("uci.foreach('concord',", "uci.foreach(proxy_config,")
                       .replace("uci.load('concord');", "uci.load(proxy_config);"))
            content = replace_once(
                content,
                '\tconst cgroup_name = uci.get(proxy_config, \'routing\', \'cgroup_name\') ?? \'concord\';\n',
                '',
            )
            content = content.replace('services/{{ cgroup_name }}', 'services/concord')
            subscription_socket = f"meta skuid 0 meta skgid {subscription_direct_gid}"
            nat_output = "\t\ttype nat hook output priority filter; policy accept;\n"
            content = replace_once(content, nat_output,
                                   nat_output + f"\t\t{subscription_socket} counter return\n")
            # The socket cgroup is unavailable on some kernel-generated TCP ACKs.
            # Remember the core's outbound connections without changing packet marks.
            mangle_output = "\t\ttype route hook output priority mangle; policy accept;\n"
            content = replace_once(content, mangle_output, mangle_output + """
		{% let core_tcp_bypass = '0x40000000'; %}
		{% if (tcp_mode == 'tproxy' || tcp_mode == 'tun'): %}
		meta nfproto @proxy_nfproto meta l4proto tcp ct mark & {{ core_tcp_bypass }} == {{ core_tcp_bypass }} counter return
		meta nfproto @proxy_nfproto meta l4proto tcp ct direction original SUBSCRIPTION_SOCKET ct mark set ct mark | {{ core_tcp_bypass }} counter return
		{% endif %}
		SUBSCRIPTION_SOCKET counter return
		{% if (tcp_mode == 'tproxy'): %}
		{% if (cgroups_version == 1): %}
		meta nfproto @proxy_nfproto meta l4proto tcp ct direction original meta cgroup {{ cgroup_id }} ct mark set ct mark | {{ core_tcp_bypass }} counter return
		{% elif (cgroups_version == 2): %}
		meta nfproto @proxy_nfproto meta l4proto tcp ct direction original socket cgroupv2 level 2 "services/concord" ct mark set ct mark | {{ core_tcp_bypass }} counter return
		{% endif %}
		{% endif %}
""".lstrip("\n").replace("SUBSCRIPTION_SOCKET", subscription_socket))
            content = content.replace("if (profile['redir-port']) {", "if (getenv('CONCORD_REDIR_PORT')) {\n"
                                      "\t\tredir_port = +getenv('CONCORD_REDIR_PORT');\n"
                                      "\t} else if (profile['redir-port']) {")
            content = content.replace("if (profile['tproxy-port']) {", "if (getenv('CONCORD_TPROXY_PORT')) {\n"
                                      "\t\ttproxy_port = +getenv('CONCORD_TPROXY_PORT');\n"
                                      "\t} else if (profile['tproxy-port']) {")

            content = replace_once(content,
                "fake_ip6_range = profile['dns']['fake-ip-range6'];",
                "fake_ip6_range = getenv('CONCORD_FAKE_IP6_RANGE') || null;")
            for set_block, fixed_block in (
                ("\tset dns_hijack_nfproto {\n\t\ttype nf_proto\n\t\tflags interval\n",
                 "\tset dns_hijack_nfproto {\n\t\ttype nf_proto\n"),
                ("\tset proxy_nfproto {\n\t\ttype nf_proto\n\t\tflags interval\n",
                 "\tset proxy_nfproto {\n\t\ttype nf_proto\n"),
                ("\tset lan_inbound_device {\n\t\ttype ifname\n\t\tflags interval\n\t\tauto-merge\n",
                 "\tset lan_inbound_device {\n\t\ttype ifname\n"),
                ("\tset bypass_dscp {\n\t\ttype dscp\n\t\tflags interval\n\t\tauto-merge\n",
                 "\tset bypass_dscp {\n\t\ttype dscp\n"),
            ):
                content = replace_once(content, set_block, fixed_block)
        put(f"etc/concord/{directory}/{file.name}", content, 0o755)
put("etc/concord/ucode/hijack-guard.ut", project / "files/hijack-guard.ut", 0o755)
put("etc/concord/mixin.yaml", renamed((upstream / "mixin.yaml").read_text()))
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
keep = renamed((upstream / "nikki.upgrade").read_text()).replace("/run/providers/", "/run/core/providers/")
put(
    "lib/upgrade/keep.d/concord",
    keep + "/etc/concord/run/core/rules/\n/etc/concord/run/core/proxies/\n/etc/concord/run/core/fake-ip.cache\n/etc/concord/run/core/fake-ip6.cache\n/etc/concord/run/selections.json\n/etc/concord/tsnet/enabled\n/etc/concord/cn-bypass/\n",
)
put("etc/concord/scripts/core.sh", project / "files/core.sh", 0o755)
put("etc/concord/scripts/health.sh", project / "files/health.sh", 0o755)
put("etc/concord/scripts/update-dashboard.sh", project / "files/update-dashboard.sh", 0o755)
put("etc/concord/scripts/upgrade.sh", project / "files/upgrade.sh", 0o755)
put("etc/concord/scripts/tailscale.sh", project / "files/tailscale.sh", 0o755)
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
if args.tsnet is not None:
    library = args.tsnet.read_bytes()
    if b"concord_openwrt_musl" not in library:
        raise SystemExit("Build the Tailscale download with CONCORD_TSNET_MUSL=1")
    machine = {"aarch64": 183, "x86_64": 62}[args.cpu]
    if (not library.startswith(b"\x7fELF\x02\x01")
            or int.from_bytes(library[16:18], "little") != 3
            or int.from_bytes(library[18:20], "little") != machine):
        raise SystemExit(f"Tailscale library is not a shared ELF for {args.cpu}")
    if (len(binary) < 64 or not binary.startswith(b"\x7fELF\x02\x01")
            or int.from_bytes(binary[18:20], "little") != machine):
        raise SystemExit("The Tailscale library requires a dynamic musl Concord executable")
    phoff, = struct.unpack_from("<Q", binary, 32)
    phsize, phnum = struct.unpack_from("<HH", binary, 54)
    if phsize < 56 or phoff + phsize * phnum > len(binary):
        raise SystemExit("The Tailscale library requires a dynamic musl Concord executable")
    interpreters = []
    for i in range(phnum):
        kind, _, offset, _, _, size = struct.unpack_from("<IIQQQQ", binary, phoff + i * phsize)
        if kind == 3:
            interpreters.append(binary[offset:offset + size])
    expected_interpreter = f"/lib/ld-musl-{args.cpu}.so.1\0".encode("ascii")
    if interpreters != [expected_interpreter]:
        raise SystemExit("The Tailscale library requires a dynamic musl Concord executable")
    digest = hashlib.sha256(library).hexdigest()
    if digest.encode("ascii") not in binary:
        raise SystemExit("Compile Concord with CONCORD_TSNET_SHA256 set to this library's SHA-256")
    if len(library) > 64 * 1024 * 1024:
        raise SystemExit("Tailscale library exceeds the download limit")
    asset = args.tsnet_assets / f"libconcord_tsnet-{args.cpu}-{digest}.so"
    asset.parent.mkdir(parents=True, exist_ok=True)
    if asset.exists():
        if asset.read_bytes() != library:
            raise SystemExit(f"Tailscale asset does not match its digest: {asset}")
    else:
        with tempfile.NamedTemporaryFile(dir=asset.parent, delete=False) as output:
            pending_asset = Path(output.name)
            try:
                output.write(library)
                output.close()
                pending_asset.chmod(0o644)
                os.replace(pending_asset, asset)
            finally:
                pending_asset.unlink(missing_ok=True)
    put(f"{core_dir}/tsnet-manifest", f"v{args.release_version} {args.cpu} {digest} {len(library)}\n")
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
put("usr/share/licenses/luci-app-concord/LICENSE", reference / "LICENSE")


def minify_css(text: str) -> str:
    text = re.sub(r"/\*[\s\S]*?\*/", "", text)
    text = re.sub(r"[ \t\r\n]+", " ", text)
    text = re.sub(r"\s*([{}:;,])\s*", r"\1", text)
    text = text.replace(";}", "}")
    return text.strip() + "\n"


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


for tree, prefix in ((luci / "root", ""), (luci / "htdocs", "www/")):
    for source in tree.rglob("*"):
        if not source.is_file():
            continue
        dest = prefix + renamed(source.relative_to(tree).as_posix())
        text = renamed(source.read_text()).replace("/run/providers/", "/run/core/providers/").replace("${runDir}/providers", "${runDir}/core/providers")
        if source.name == "luci.nikki":
            text = replace_once(
                text,
                'mihomo -v | grep Mihomo | cut -d " " -f 3',
                '/etc/concord/scripts/core.sh -v',
            )
            text = text.replace("opkg list-installed luci-app-concord", "opkg list-installed luci-app-concord")
            text = replace_once(
                text,
                'apk list -I luci-app-concord | cut -d " " -f 1 | cut -d "-" -f 4',
                'apk list -I luci-app-concord | cut -d " " -f 1 | cut -d "-" -f 4-',
            )
            text = text.replace("command -v opkg", "command -v opkg >/dev/null 2>&1")
            text = text.replace("command -v apk", "command -v apk >/dev/null 2>&1")
            text = text.replace("['service', 'concord', 'update_subscription', section_id]", "['/etc/init.d/concord', 'update_subscription', section_id]")
            text = text.replace("import { access", "import { connect } from 'ubus';\nimport { cursor } from 'uci';\nimport { access")
            text = replace_once(text, "popen, writefile", "basename, chmod, chown, dirname, lsdir, lstat, mkdir, open, popen, readfile, realpath, rename, stat, unlink, writefile")
            text = replace_once(text, "const methods = {", """const UI_CACHE_PATH = '/tmp/concord_ui_cache.json';

function load_ui_cache() {
    try {
        const raw = readfile(UI_CACHE_PATH, 512 * 1024);
        if (raw) {
            const parsed = json(raw);
            if (type(parsed) == 'object') return parsed;
        }
    } catch (e) {}
    return {};
}

function save_ui_cache(cache) {
    try {
        writefile(UI_CACHE_PATH, sprintf('%J', cache));
    } catch (e) {}
}

function shell_quote(value) {
    const quote = "'";
    const double_quote = '"';
    return quote + replace(value, /'/g, quote + double_quote + quote + double_quote + quote) + quote;
}

function read_command(command, limit) {
    const pipe = popen(command + ' 2>/dev/null');
    if (!pipe) return null;
    const output = pipe.read(limit + 1);
    return pipe.close() == 0 && output && length(output) <= limit ? output : null;
}

function cn_bypass_command(command) {
    const result = read_command('/etc/concord/scripts/cn-bypass.sh ' + command, 1024);
    try {
        if (result) {
            const info = json(result);
            info.ok = true;
            return info;
        }
    } catch (error) {}
    return { ok: false };
}

function tailscale_command(action) {
    const result = read_command('/etc/concord/scripts/tailscale.sh ' + action, 1024);
    try {
        if (result) return json(result);
    } catch (error) {}
    return { state: 'storage_failed' };
}

function profile_digest(input) {
    const hash = read_command('sha256sum < ' + input, 96);
    return hash ? match(hash, /^([0-9a-f]{64}) /)?.[1] : null;
}

function scan_yaml_meta(path, cache) {
    const st = stat(path);
    if (!st || st.type != 'file') return null;
    const input = shell_quote(path);
    const digest = profile_digest(input);
    if (!digest) return null;
    const hit = cache[path];
    if (hit && hit.v == 6 && hit.digest == digest && hit.mtime == st.mtime)
        return hit;
    const top_map = {
        'log-level': 'log_level', 'mode': 'mode', 'find-process-mode': 'match_process',
        'interface-name': 'outbound_interface', 'ipv6': 'ipv6', 'unified-delay': 'unify_delay',
        'tcp-concurrent': 'tcp_concurrent', 'disable-keep-alive': 'disable_tcp_keep_alive',
        'keep-alive-idle': 'tcp_keep_alive_idle', 'keep-alive-interval': 'tcp_keep_alive_interval',
        'external-ui': 'ui_path', 'external-ui-name': 'ui_name', 'external-ui-url': 'ui_url',
        'external-controller': 'api_listen', 'external-controller-tls': 'api_tls_listen',
        'secret': 'api_secret', 'allow-lan': 'allow_lan', 'port': 'http_port',
        'socks-port': 'socks_port', 'mixed-port': 'mixed_port', 'redir-port': 'redir_port',
        'tproxy-port': 'tproxy_port', 'geo-auto-update': 'geox_auto_update',
        'geo-update-interval': 'geox_update_interval'
    };
    const sub_map = {
        'profile': { 'store-selected': 'selection_cache', 'store-fake-ip': 'fake_ip_cache' },
        'tun': {
            'enable': 'tun_enabled', 'device': 'tun_device', 'mtu': 'tun_mtu',
            'gso': 'tun_gso', 'congestion-controller': 'tun_congestion_controller'
        },
        'dns': {
            'enable': 'dns_enabled', 'cache-algorithm': 'dns_cache_algorithm', 'listen': 'dns_listen',
            'ipv6': 'dns_ipv6', 'enhanced-mode': 'dns_mode', 'fake-ip-range': 'fake_ip_range',
            'fake-ip-range6': 'fake_ip6_range', 'fake-ip-ttl': 'fake_ip_ttl',
            'fake-ip-filter-mode': 'fake_ip_filter_mode', 'respect-rules': 'dns_respect_rules',
            'prefer-h3': 'dns_doh_prefer_http3', 'use-system-hosts': 'dns_system_hosts',
            'use-hosts': 'dns_hosts', 'direct-nameserver-follow-policy': 'dns_direct_nameserver_follow_policy'
        },
        'sniffer': {
            'enable': 'sniffer', 'force-dns-mapping': 'sniffer_sniff_dns_mapping',
            'parse-pure-ip': 'sniffer_sniff_pure_ip'
        },
        'geox-url': {
            'geosite': 'geosite_url', 'mmdb': 'geoip_mmdb_url', 'asn': 'geoip_asn_url'
        },
        'tls': {
            'certificate': 'api_tls_cert', 'private-key': 'api_tls_key'
        }
    };
    const bool_keys = {
        ipv6: 1, unify_delay: 1, tcp_concurrent: 1, disable_tcp_keep_alive: 1,
        selection_cache: 1, allow_lan: 1, tun_enabled: 1, tun_gso: 1,
        dns_enabled: 1, dns_ipv6: 1, fake_ip_cache: 1, dns_respect_rules: 1,
        dns_doh_prefer_http3: 1, dns_system_hosts: 1, dns_hosts: 1,
        dns_direct_nameserver_follow_policy: 1, sniffer: 1,
        sniffer_sniff_dns_mapping: 1, sniffer_sniff_pure_ip: 1, geox_auto_update: 1
    };
    const resolve_alias = '((select(kind == "alias") | explode(.)) // .)';
    const fields = ['"top": (pick(' + sprintf('%J', keys(top_map)) + ') | explode(.))'];
    for (let section in keys(sub_map)) {
        const name = sprintf('%J', section);
        push(fields, name + ': ((.[' + name + '] // {}) | ' + resolve_alias + ' | pick(' +
            sprintf('%J', keys(sub_map[section])) + ') | explode(.))');
    }
    // Project the summary in yq so the RPC never decodes the full subscription as JSON.
    const expression = 'select(tag == "!!map") | {' +
        '"nodes": ((.proxies | ' + resolve_alias + ' | select(tag == "!!seq") | length) // 0), ' +
        '"rulesets": ((.["rule-providers"] | ' + resolve_alias + ' | select(tag == "!!map") | length) // 0), ' +
        '"groups": [.["proxy-groups"] | ' + resolve_alias + ' | select(tag == "!!seq") | .[] | ' +
            resolve_alias + ' | select(tag == "!!map" and ((.type | downcase) == "smart")) | .uselightgbm], ' +
        '"fields": {' + join(', ', fields) + '}}';
    const output = read_command('yq -M -N -p=yaml -o=json -I=0 ' + shell_quote(expression) + ' ' + input, 64 * 1024);
    if (!output || profile_digest(input) != digest) return null;
    let summary;
    try {
        summary = json(output);
    } catch (e) {
        return null;
    }
    if (type(summary?.fields) != 'object') return null;

    const scalars = {};
    for (let section in keys(summary.fields)) {
        const map = section == 'top' ? top_map : sub_map[section];
        const values = summary.fields[section];
        for (let name in keys(values)) {
            const value = values[name];
            if (value == null || value === '' || type(value) == 'object' || type(value) == 'array')
                continue;
            const key = map[name];
            const text = sprintf('%s', value);
            scalars[key] = bool_keys[key] ? (text == 'true' || text == '1' ? '1' : '0') : text;
        }
    }
    let smart = length(summary.groups) ? 'smart' : '';
    for (let lightgbm in summary.groups)
        if (lc(sprintf('%s', lightgbm)) == 'true') smart = 'smart-lgbm';
    const entry = { v: 6, digest, mtime: st.mtime, size: st.size,
        nodes: summary.nodes, rulesets: summary.rulesets, smart, scalars };
    cache[path] = entry;
    return entry;
}

const methods = {
    profile_stats: {
        call: function() {
            const cache = load_ui_cache();
            let dirty = false;
            const files = {};
            const dirs = [
                ['/etc/concord/profiles', 'file:'],
                ['/etc/concord/subscriptions', 'subscription:']
            ];
            for (let d in dirs) {
                const list = lsdir(d[0]) || [];
                for (let name in list) {
                    if (!match(name, /\\.(ya?ml)$/i)) continue;
                    const path = d[0] + '/' + name;
                    const prev = cache[path];
                    const meta = scan_yaml_meta(path, cache);
                    if (meta) {
                        if (prev != meta) dirty = true;
                        const key = d[1] == 'subscription:' ? ('subscription:' + replace(name, /\\.(ya?ml)$/i, '')) : ('file:' + name);
                        files[key] = { nodes: meta.nodes, rulesets: meta.rulesets, smart: meta.smart, size: meta.size, mtime: meta.mtime };
                    }
                }
            }
            let active_smart = '';
            const run_path = '/etc/concord/run/config.yaml';
            const prev_run = cache[run_path];
            const run_meta = scan_yaml_meta(run_path, cache);
            if (run_meta) {
                if (prev_run != run_meta) dirty = true;
                active_smart = run_meta.smart || '';
            }
            if (dirty) save_ui_cache(cache);
            return { files: files, active_smart: active_smart };
        }
    },
    yaml_defaults: {
        args: { profile: 'profile' },
        call: function(req) {
            const prof = req.args?.profile || '';
            let path = '';
            const msub = match(prof, /^subscription:([A-Za-z0-9_.\\-]+)$/);
            const mfile = match(prof, /^file:([A-Za-z0-9_.\\-]+)$/);
            if (msub) path = '/etc/concord/subscriptions/' + msub[1] + '.yaml';
            else if (mfile) path = '/etc/concord/profiles/' + mfile[1];
            if (!path || !access(path, 'r')) path = '/etc/concord/run/config.yaml';
            if (!access(path, 'r')) return {};
            const cache = load_ui_cache();
            const prev = cache[path];
            const meta = scan_yaml_meta(path, cache);
            if (meta && prev != meta)
                save_ui_cache(cache);
            return meta?.scalars || {};
        }
    },
    delete_profile: {
        args: { name: 'name' },
        call: function(req) {
            const name = req.args?.name || '';
            if (!match(name, /^[A-Za-z0-9_.\\-]+\\.(ya?ml)$/i))
                return { ok: false, error: 'Invalid profile name' };
            return { ok: unlink('/etc/concord/profiles/' + name) == true };
        }
    },
    config_warnings: {
        call: function() {
            const config = cursor('/etc/config', null, '');
            const selected = config && config.load('/etc/config/concord') ? config.get('concord', 'config', 'profile') : null;
            const id = type(selected) == 'string' ? match(selected, /^subscription:([A-Za-z0-9_-]+)$/) : null;
            const missing = id && config.get('concord', id[1]) != 'subscription' ?
                [{ path: 'config.profile', code: 'subscription_reference_missing',
                   message: 'The selected subscription no longer exists. Select the intended subscription in App Config and save.' }] : [];
            const limit = 256 * 1024;
            const contents = readfile('/etc/concord/run/config-check.json', limit + 1);
            if (!contents)
                return length(missing) ? { warnings: missing, total: length(missing) } : {};
            if (length(contents) > limit)
                return { warnings: missing, total: length(missing), truncated: true };
            try {
                const report = json(contents);
                if (type(report?.warnings) == 'array') {
                    const actionable = filter(report.warnings, (w) => type(w) == 'object' && w.level != 'info');
                    const combined = [...missing, ...actionable];
                    return length(combined) ? { warnings: slice(combined, 0, 100), total: length(combined) } : {};
                }
                if (type(report?.error) == 'string')
                    return { error: length(missing) ? missing[0].message + ' ' + report.error : report.error };
            } catch (error) {
            }
            return length(missing) ? { warnings: missing, total: length(missing) } : {};
        }
    },
    status: {
        call: function() {
            const bus = connect();
            const service = bus?.call('service', 'list', { name: 'concord' });
            if (type(service) != 'object')
                return { running: null };
            const instances = service?.concord?.instances;
            if (!instances?.concord?.running)
                return { running: false };
            const pid = instances.concord.pid;
            const process = popen('/etc/concord/scripts/health.sh' + (type(pid) == 'int' && pid > 0 ? ' ' + pid : ''));
            if (!process)
                return { running: true, state: 'runtime-unavailable' };
            const response = process.read('all');
            process.close();
            return { running: true, ...(response ? json(response) : { state: 'runtime-unavailable' }) };
        }
    },
    action: {
        args: { action: 'action' },
        call: function(req) {
            const action = req.args?.action;
            if (action == 'clear-app-log' || action == 'clear-core-log') {
                const path = action == 'clear-app-log' ? '/var/log/concord/app.log' : '/var/log/concord/core.log';
                return { ok: system(['/usr/libexec/concord-log', '--clear', path]) == 0 };
            }
            if (index(['start', 'stop', 'restart', 'reload', 'enable', 'disable'], action) < 0)
                return { ok: false };
            return { ok: system(['/etc/init.d/concord', action]) == 0 };
        }
    },
    cn_bypass_status: {
        call: function() { return cn_bypass_command('status'); }
    },
    cn_bypass_schedule: {
        args: { time: 'time' },
        call: function(req) {
            const time = req.args?.time;
            if (type(time) != 'string' || length(time) > 256)
                return { ok: false };
            return cn_bypass_command('schedule ' + shell_quote(time));
        }
    },
    tailscale_status: {
        call: function() { return tailscale_command('status'); }
    },
    tailscale_action: {
        args: { action: 'action' },
        call: function(req) {
            const action = req.args?.action;
            if (index(['download', 'enable', 'disable'], action) < 0)
                return { ok: false };
            return tailscale_command(action);
        }
    },
    check_update: {
        call: function() {
            const process = popen('/etc/concord/scripts/upgrade.sh check');
            if (!process)
                return { ok: false, error: 'Update check failed' };
            const response = process.read('all');
            process.close();
            try {
                return response ? json(response) : { ok: false, error: 'Update check failed' };
            } catch (error) {
                return { ok: false, error: 'Update check failed' };
            }
        }
    },
    upgrade_status: {
        call: function() {
            const process = popen('/etc/concord/scripts/upgrade.sh status');
            if (!process)
                return { state: 'idle' };
            const response = process.read('all');
            process.close();
            try {
                return response ? json(response) : { state: 'idle' };
            } catch (error) {
                return { state: 'idle' };
            }
        }
    },
    upgrade_app: {
        args: { tag: 'tag' },
        call: function(req) {
            const tag = req.args?.tag || '';
            if (tag != '' && !match(tag, /^v[0-9]+\\.[0-9]+\\.[0-9]+(-r[0-9]+)?$/))
                return { ok: false, error: 'Invalid release tag' };
            const cmd = tag != '' ? '/etc/concord/scripts/upgrade.sh start ' + tag : '/etc/concord/scripts/upgrade.sh start';
            const process = popen(cmd);
            if (!process)
                return { ok: false, error: 'Failed to start upgrade' };
            const response = process.read('all');
            process.close();
            try {
                return response ? json(response) : { ok: false, error: 'Failed to start upgrade' };
            } catch (error) {
                return { ok: false, error: 'Failed to start upgrade' };
            }
        }
    },""")
            text = replace_once(
                text,
                "return { 'luci.concord': methods };",
                """methods.overview = {
    args: { flags: 'flags' },
    call: function(req) {
        const flags = req.args?.flags || '';
        const res = {
            status: methods.status.call(),
            warnings: methods.config_warnings.call()
        };
        if (index(flags, 'v') >= 0) res.version = methods.version.call();
        if (index(flags, 's') >= 0) res.stats = methods.profile_stats.call();
        if (index(flags, 'u') >= 0) res.upgrade = methods.upgrade_status.call();
        return res;
    }
};

return { 'luci.concord': methods };""",
            )
            text = replace_once(
                text,
                "return { 'luci.concord': methods };",
                (project / "files/editor-write.uc").read_text() + """
methods.editor_write = {
    args: { op: '', id: '', path: '', data: '', offset: 0 },
    call: editor_write
};

return { 'luci.concord': methods };""",
            )
            profile_start = text.index("\tprofile: {")
            profile_end = text.index("\tupdate_subscription: {", profile_start)
            text = text[:profile_start] + """    profile: {
        args: { defaults: {} },
        call: function(req) {
            if (!access('/etc/concord/run/config.yaml', 'r'))
                return {};
            const requested = req.args?.defaults ?? {};
            const profile = load_profile();
            const output = {};
            for (let key in ['external-ui-name', 'external-controller', 'external-controller-tls', 'secret']) {
                if (key in requested)
                    output[key] = profile[key] ?? requested[key];
            }
            return output;
        }
    },
""" + text[profile_end:]
            first = text.index("\tapi: {")
            last = text.index("\tget_identifiers: {", first)
            text = text[:first] + '''\tapi: {
\t\targs: { method: 'method', path: 'path', query: 'query', body: 'body' },
\t\tcall: function(req) {
\t\t\tif (req.args?.method != 'POST' || req.args?.path != '/upgrade/ui')
\t\t\t\treturn { message: 'unsupported action' };
\t\t\tconst process = popen('/etc/concord/scripts/update-dashboard.sh');
\t\t\tif (!process)
\t\t\t\treturn { message: 'dashboard update failed' };
\t\t\tconst response = process.read('all');
\t\t\tprocess.close();
\t\t\treturn response ? json(response) : { message: 'dashboard update failed' };
\t\t}
\t},
''' + text[last:]
        elif source.name == "nikki.js":
            begin = text.index("const callRCList")
            end = text.index("const callFileWrite", begin)
            text = text[:begin] + """const callStatus = rpc.declare({
    object: 'luci.concord', method: 'status', expect: { '': {} }
});
const callAction = rpc.declare({
    object: 'luci.concord', method: 'action', params: ['action'], expect: { '': {} }
});
const callConfigWarnings = rpc.declare({
    object: 'luci.concord', method: 'config_warnings', expect: { '': {} }
});
const callCnBypassStatus = rpc.declare({
    object: 'luci.concord', method: 'cn_bypass_status', expect: { '': {} }
});
const callCnBypassSchedule = rpc.declare({
    object: 'luci.concord', method: 'cn_bypass_schedule', params: ['time'], expect: { '': {} }
});
const callTailscaleStatus = rpc.declare({
    object: 'luci.concord', method: 'tailscale_status', expect: { '': {} }
});
const callTailscaleAction = rpc.declare({
    object: 'luci.concord', method: 'tailscale_action', params: ['action'], expect: { '': {} }
});
const callCheckUpdate = rpc.declare({
    object: 'luci.concord', method: 'check_update', expect: { '': {} }
});
const callUpgradeStatus = rpc.declare({
    object: 'luci.concord', method: 'upgrade_status', expect: { '': {} }
});
const callUpgradeApp = rpc.declare({
    object: 'luci.concord', method: 'upgrade_app', params: ['tag'], expect: { '': {} }
});
const callOverview = rpc.declare({
    object: 'luci.concord', method: 'overview', params: ['flags'], expect: { '': {} }
});
const callProfileStats = rpc.declare({
    object: 'luci.concord', method: 'profile_stats', expect: { '': {} }
});
const callYamlDefaults = rpc.declare({
    object: 'luci.concord', method: 'yaml_defaults', params: ['profile'], expect: { '': {} }
});
const callDeleteProfile = rpc.declare({
    object: 'luci.concord', method: 'delete_profile', params: ['name'], expect: { '': {} }
});
""" + text[end:]
            start = text.index("    status: async function")
            stop = text.index("    writefile:", start)
            text = text[:start] + """    overview: function(flags) {
        return L.resolveDefault(callOverview(flags || ''), { status: { running: null }, warnings: {} });
    },
    configWarnings: function() {
        return L.resolveDefault(callConfigWarnings(), {});
    },
    profileStats: function() {
        return L.resolveDefault(callProfileStats(), { files: {}, active_smart: '' });
    },
    yamlDefaults: function(profile) {
        return L.resolveDefault(callYamlDefaults(profile || ''), {});
    },
    deleteProfile: function(name) {
        return L.resolveDefault(callDeleteProfile(name || ''), { ok: false });
    },
    cnBypassStatus: function() {
        return callCnBypassStatus();
    },
    cnBypassSchedule: function(time) {
        return callCnBypassSchedule(time);
    },
    tailscaleStatus: function() {
        return callTailscaleStatus();
    },
    tailscaleAction: function(action) {
        return callTailscaleAction(action).then(function (result) {
            if (!result.state) throw new Error(_('Tailscale operation failed. Try again.'));
            return result;
        });
    },
    checkUpdate: function() {
        return L.resolveDefault(callCheckUpdate(), { ok: false, error: _('Update check failed') });
    },
    upgradeStatus: function() {
        return L.resolveDefault(callUpgradeStatus(), { state: 'idle' });
    },
    statusDuringUpgrade: function(status, upgradeSeenAt) {
        if (upgradeSeenAt !== null && Date.now() - upgradeSeenAt < 15_000 &&
            (status.running == null || status.state === 'rules-pending' || status.state === 'runtime-unavailable'))
            return { ...status, state: 'upgrade-checking' };
        return status;
    },
    upgradeApp: function(tag) {
        return L.resolveDefault(callUpgradeApp(tag || ''), { state: 'error', message: _('Failed to start upgrade') });
    },
    status: async function() {
        try {
            const result = await callStatus();
            return typeof result?.running === 'boolean' ? result : { running: null };
        } catch (error) {
            return { running: null };
        }
    },
    action: async function(action) {
        if (!(await callAction(action)).ok)
            throw new Error(_('Service action failed'));
    },
    reload: function() {
        return this.action('reload');
    },
    restart: function() {
        return this.action('restart');
    },
""" + text[stop:]
            first = text.index("const callFileWrite")
            last = text.index("const callNikkiVersion", first)
            text = text[:first] + """const callEditorWrite = rpc.declare({
    object: 'luci.concord', method: 'editor_write', params: ['op', 'id', 'path', 'data', 'offset'], expect: { '': {} }
});
""" + text[last:]
            first = text.index("    writefile:")
            last = text.index("    version:", first)
            text = text[:first] + """    writefile: async function(path, data, create) {
        const started = await callEditorWrite(create ? 'create' : 'begin', '', path, '', 0);
        if (started.exists) throw new Error(_('A profile with this filename already exists.'));
        if (!started.ok || !started.id) throw new Error(_('Could not start saving the file'));
        const id = started.id;
        try {
            const bytes = new TextEncoder().encode(data == null ? '' : String(data));
            const decoder = new TextDecoder();
            const chunkSize = 8 * 1024;
            let offset = 0;
            for (let start = 0; start < bytes.length; start += chunkSize) {
                const end = Math.min(start + chunkSize, bytes.length);
                const chunk = decoder.decode(bytes.subarray(start, end), { stream: end < bytes.length });
                if (!chunk) continue;
                const result = await callEditorWrite('append', id, '', chunk, offset);
                if (!result.ok) throw new Error(_('Could not save the file'));
                offset += new TextEncoder().encode(chunk).length;
            }
            const result = await callEditorWrite('commit', id, '', '', offset);
            if (result.exists) throw new Error(_('A profile with this filename already exists.'));
            if (!result.ok) throw new Error(_('Could not publish the saved file'));
        } catch (error) {
            await callEditorWrite('abort', id, '', '', 0).catch(function () {});
            throw error;
        }
    },

""" + text[last:]
            text = replace_once(
                text,
                "return callNikkiAPI('POST', '/upgrade/ui');",
                """return callNikkiAPI('POST', '/upgrade/ui').then(function(result) {
            if (result.status !== 'success')
                throw new Error(result.message || _('Dashboard update failed'));
            return result;
        });""",
            )
            text = replace_once(text, "return callNikkiVersion();", "return L.resolveDefault(callNikkiVersion(), {});")
            text = replace_once(text, "/ui/${uiName}/?", "/ui/${encodeURIComponent(uiName)}/?")
            text = replace_once(text, "return this.writefile(this.appLogPath, '');", "return this.action('clear-app-log');")
            text = replace_once(text, "return this.writefile(this.coreLogPath, '');", "return this.action('clear-core-log');")
        elif source.name == "luci-app-nikki.json" and "menu.d" in dest:
            menu = json.loads(text)
            menu["admin/services/concord"]["title"] = "Concord"
            menu["admin/services/concord"]["depends"]["acl"] = ["luci-app-concord"]
            dest = dest.replace("luci-app-concord.json", "luci-app-concord.json")
            text = json.dumps(menu, indent=4) + "\n"
        elif source.name == "luci-app-nikki.json" and "acl.d" in dest:
            acl = json.loads(text)["luci-app-concord"]
            acl["read"]["ubus"] = {"luci.concord": ["version", "status", "profile", "get_identifiers", "config_warnings", "check_update", "upgrade_status", "overview", "profile_stats", "yaml_defaults", "tailscale_status", "cn_bypass_status"]}
            acl["write"]["ubus"] = {"luci.concord": ["action", "api", "debug", "update_subscription", "upgrade_app", "delete_profile", "editor_write", "tailscale_action", "cn_bypass_schedule"]}
            del acl["write"]["file"]["/etc/concord/run/config.yaml"]
            text = json.dumps({"luci-app-concord": acl}, indent=4) + "\n"
            dest = dest.replace("luci-app-concord.json", "luci-app-concord.json")
        elif source.name == "profile.js":
            text = replace_once(text, "'require tools.concord as concord';",
                "'require tools.concord as concord';\n'require tools.concord-helpers as concordHelpers';")
            text = replace_once(text, "        s.anonymous = true;", """        s.anonymous = true;
        const addSubscription = s.handleAdd;
        s.handleAdd = function (ev) {
            return addSubscription.call(this, ev, concordHelpers.subscriptionSectionName());
        };""")
            text = replace_once(text, "        o = s.option(form.Value, 'update', _('Update At'));",
                """        o = s.option(form.DummyValue, 'update', _('Update At'));
        o.cfgvalue = function (section_id) {
            return concordHelpers.formatShortStamp(uci.get('concord', section_id, 'update'), true);
        };""")
        elif source.name == "editor.js":
            text = replace_once(text, "o.value(concord.runProfilePath, _('Profile for Startup'));",
                "o.value(concord.runProfilePath, _('Profile for Startup') + ' (' + _('Read only') + ')');")
            text = replace_once(
                text,
                """            return L.resolveDefault(fs.read_direct(value), '').then(function (content) {
                m.lookupOption('_file_content', section_id)[0].getUIElement(section_id).setValue(content);
            });""",
                """            const version = ++loadVersion;
            loadedPath = null;
            const editor = m.lookupOption('_file_content', section_id)[0];
            const field = m.findElement('id', editor.cbid(section_id));
            const textarea = field && (field.matches('textarea') ? field : field.querySelector('textarea'));
            if (textarea) textarea.readOnly = true;
            return fs.read_direct(value).then(function (content) {
                if (version !== loadVersion || picker.formvalue(section_id) !== value) return;
                editor.getUIElement(section_id).setValue(content);
                if (textarea) textarea.readOnly = value === concord.runProfilePath;
                loadedPath = value;
            }, function () {
                if (version !== loadVersion || picker.formvalue(section_id) !== value) return;
                editor.getUIElement(section_id).setValue(_('Could not read the selected file. Reload the page to retry.'));
            });""",
            )
            text = replace_once(text, "        o.onchange = function", """        const picker = o;
        let loadedPath = null;
        let loadVersion = 0;
        o.onchange = function""")
            text = text.replace("return concord.writefile(path", """if (!path || path === concord.runProfilePath) return;
            if (path !== loadedPath) throw new Error(_('Wait for the selected file to load.'));
            return concord.writefile(path""")
            text = replace_once(text, "return m.render();", """return m.render().then(async function (node) {
            const path = picker.formvalue('editor');
            if (path) await picker.onchange(null, 'editor', path);
            return node;
        });""")
        elif source.name == "mixin.js":
            # The outer view owns LuCI's load, render and native Save/Apply lifecycle.
            text = replace_once(text, "'require view';", "'require baseclass as view';")
            text = replace_once(
                text,
                """    load: function () {
        return Promise.all([
            uci.load('concord'),
            network.getNetworks(),
        ]);
    },""",
                """    load: function () {
        return Promise.all([uci.load('concord'), network.getNetworks()]);
    },""",
            )
            unify_delay = "        o = s.taboption('general', form.ListValue, 'unify_delay', _('Unify Delay'));"
            text = replace_once(text, unify_delay, """        o = s.taboption('general', form.Flag, 'proxy_ipv6_prefer', _('Prefer IPv6 for proxy server TCP connections'));
        o.description = _('Prefer IPv6 with IPv4 fallback when opening TCP connections to dual-stack proxy servers. Explicit node IP preferences take precedence. Requires IPv6 and AAAA resolution.');
        o.default = '0';
        o.rmempty = true;

""" + unify_delay)
            tun_mtu = "        o = s.taboption('tun', form.Value, 'tun_mtu', _('MTU'));"
            text = replace_once(text, tun_mtu, """        o = s.taboption('tun', form.ListValue, 'tun_congestion_controller', _('TUN TCP congestion control'));
        o.description = _('Applies to TCP in the Concord TUN stack.');
        o.optional = true;
        o.rmempty = true;
        o.placeholder = _('Unmodified');
        o.value('cubic', 'CUBIC');
        o.value('reno', 'Reno');
        o.value('bbr', 'BBR');

""" + tun_mtu)
            for option in ("api_listen", "api_tls_listen"):
                line = next(line for line in text.splitlines() if f"'{option}'" in line)
                text = replace_once(
                    text,
                    line + "\n        o.datatype = 'ipaddrport(1)';",
                    line + "\n        o.datatype = 'or(ipaddrport(1), hostport)';",
                )
            for unused_block in (
                """        o = s.taboption('external_control', form.Value, 'api_tls_ech_key', _('API TLS ECH Key'));
        o.placeholder = _('Unmodified');

""",
                """        o = s.taboption('tun', form.ListValue, 'tun_stack', _('Stack'));
        o.optional = true;
        o.placeholder = _('Unmodified');
        o.value('system', 'System');
        o.value('gvisor', 'gVisor');
        o.value('mixed', 'Mixed');
        o.value('mips', 'Mips');

""",
                """        o = s.taboption('tun', form.Value, 'tun_gso_max_size', _('GSO Max Size'));
        o.datatype = 'uinteger';
        o.placeholder = _('Unmodified');

""",
                """        o = s.taboption('geox', form.ListValue, 'geoip_format', _('GeoIP Format'));
        o.optional = true;
        o.placeholder = _('Unmodified');
        o.value('dat', 'DAT');
        o.value('mmdb', 'MMDB');

        o = s.taboption('geox', form.ListValue, 'geodata_loader', _('GeoData Loader'));
        o.optional = true;
        o.placeholder = _('Unmodified');
        o.value('standard', _('Standard Loader'));
        o.value('memconservative', _('Memory Conservative Loader'));

""",
                """        o = s.taboption('geox', form.Value, 'geoip_dat_url', _('GeoIP(DAT) Url'));
        o.placeholder = _('Unmodified');

""",
            ):
                text = replace_once(text, unused_block, "")
            line = next(line for line in text.splitlines() if "'tun_gso'" in line)
            text = replace_once(
                text, line, line + "\n        o.description = _('Concord enables Linux TUN GSO when the driver supports it.');"
            )
            text = replace_once(
                text,
                "        return m.render();",
                """        const profile = uci.get('concord', 'config', 'profile') || '';
        let resolveInherited;
        const inheritedValues = new Promise(resolve => { resolveInherited = resolve; });
        const concordDefaults = {
            log_level: 'warning', mode: 'rule', match_process: 'off', ipv6: '1',
            unify_delay: '1', tcp_concurrent: '1', disable_tcp_keep_alive: '0',
            tcp_keep_alive_idle: '600', tcp_keep_alive_interval: '15', ui_path: 'ui',
            api_listen: '[::]:9090', selection_cache: '1', allow_lan: '1',
            http_port: '8080', socks_port: '1080', mixed_port: '7890',
            redir_port: '7891', tproxy_port: '7892', tun_enabled: '1',
            tun_device: 'concord', tun_congestion_controller: 'cubic', tun_mtu: '9000',
            tun_gso: '1', dns_enabled: '1', dns_cache_algorithm: 'lru',
            dns_listen: '[::]:1053', dns_ipv6: '1', dns_mode: 'fake-ip',
            fake_ip_range: '198.18.0.1/16', fake_ip6_range: 'fc00::/18',
            fake_ip_ttl: '1', fake_ip_filter_mode: 'blacklist', fake_ip_cache: '1',
            dns_respect_rules: '0', dns_doh_prefer_http3: '0', dns_system_hosts: '0',
            dns_hosts: '0', dns_direct_nameserver_follow_policy: '0', sniffer: '0',
            sniffer_sniff_dns_mapping: '1', sniffer_sniff_pure_ip: '1',
            geox_auto_update: '1', geox_update_interval: '24'
        };
        function inheritedPlaceholder(opt, yamlVals) {
            const hasYaml = yamlVals?.[opt.option] != null && yamlVals[opt.option] !== '';
            const raw = hasYaml ? String(yamlVals[opt.option]) : (concordDefaults[opt.option] ?? '');
            if (!raw) return _('Unmodified');
            let label = opt.option === 'api_secret' ? _('Configured') : raw;
            if (opt.option !== 'api_secret' && Array.isArray(opt.keylist)) {
                const idx = opt.keylist.indexOf(raw);
                if (idx >= 0 && opt.vallist && opt.vallist[idx]) label = opt.vallist[idx];
            }
            return `${_('Unmodified')} (${hasYaml ? 'YAML' : _('Default')}: ${label})`;
        }
        for (const opt of s.children) {
            if (opt.placeholder !== _('Unmodified')) continue;
            opt.placeholder = inheritedPlaceholder(opt, {});
            const renderWidget = opt.renderWidget;
            opt.renderWidget = function (...args) {
                const widget = renderWidget.apply(this, args);
                inheritedValues.then(function (values) {
                    const placeholder = inheritedPlaceholder(opt, values);
                    opt.placeholder = placeholder;
                    const input = widget.querySelector('input[placeholder]');
                    const empty = widget.querySelector('select option[value=""]');
                    if (input) input.placeholder = placeholder;
                    if (empty) empty.textContent = placeholder;
                });
                return widget;
            };
        }

        return Promise.resolve(m.render()).then(function (node) {
            concord.yamlDefaults(profile).then(resolveInherited, () => resolveInherited({}));
            return node;
        });""",
            )
        elif source.name == "proxy.js":
            text = replace_once(text, "'require tools.concord as concord';",
                "'require tools.concord as concord';\n'require tools.concord-cn-bypass as cnBypass';\n"
                "'require tools.concord-helpers as concordHelpers';")
            bypass = "        s.tab('bypass', _('Bypass'));"
            text = replace_once(text, bypass, bypass + """

        o = s.taboption('bypass', form.DummyValue, '_cn_bypass_sources', _('Mainland IP Lists'));
        o.renderWidget = function () { return cnBypass.render(); };""")
            text = replace_once(text, "        return m.render();", """        s.tab('tailscale', _('Tailscale'));

        o = s.taboption('tailscale', form.DummyValue, '_tailscale', _('Tailscale'));
        o.renderWidget = function () {
            return E('div', { 'data-concord-tailscale': '', 'role': 'status' }, _('Loading…'));
        };

        return m.render().then(function (node) {
            node.addEventListener('cbi-tab-active', function (ev) {
                if (ev.detail?.tab !== 'tailscale') return;
                const panel = ev.target.querySelector('[data-concord-tailscale]');
                if (!panel || panel.hasAttribute('data-loaded')) return;
                panel.setAttribute('data-loaded', '');
                concordHelpers.loadTailscalePanel(panel);
            }, true);
            return node;
        });""")
        elif source.name == "app.js":
            text = text.replace("_('Nikki')", "_('Concord')")
            fast_reload = "        o = s.taboption('general', form.Flag, 'fast_reload', _('Fast Reload'));"
            text = replace_once(text, fast_reload, """        o = s.taboption('general', form.Flag, 'force_restart', _('Always Full Restart'));
        o.description = _('Default reloads automatically choose hot reload, atomic nftables update, or full restart. Enable this to always perform a full restart on every reload.');""")
            text = replace_once(text, "https://github.com/nikkinikki-org/OpenWrt-nikki/wiki",
                                "https://github.com/FateLightX/Concord/releases/latest")
            text = replace_once(text, "            concord.listProfiles()", """            concord.listProfiles(),
            concord.configWarnings(),
            concord.upgradeStatus ? concord.upgradeStatus() : Promise.resolve({ state: 'idle' })""")
            text = replace_once(text, "        const profiles = data[3];", """        const profiles = data[3];
        const warningBox = E('div', { class: 'alert-message warning', hidden: '' });
        const updateBox = E('div', { class: 'alert-message notice', hidden: '' });
        let previousReport;
        let upgradeActive = false;
        let upgradeSeenAt = null;
        let previousUpgrade;
        function showWarnings(report) {
            const serialized = JSON.stringify(report);
            if (serialized === previousReport)
                return;
            previousReport = serialized;
            if (report?.error) {
                warningBox.replaceChildren(E('strong', {}, _('Concord configuration was rejected')),
                    E('div', {}, report.error));
                warningBox.hidden = false;
                return;
            }
            const warnings = report?.warnings ?? [];
            const items = warnings.map(warning => E('li', {},
                [warning.path, warning.code, warning.message].filter(Boolean).join(' · ')));
            const total = report?.total ?? warnings.length;
            const title = _('Concord configuration warnings') + (report?.truncated ? '' : ' (' + total + ')');
            const content = [E('strong', {}, title), E('ul', {}, items)];
            if (report?.truncated || total > warnings.length)
                content.push(E('div', {}, _('See the core log for the full warning report.')));
            warningBox.replaceChildren(...content);
            warningBox.hidden = warnings.length === 0 && !report?.truncated;
        }
        function setUpdateBox(kind, ...content) {
            updateBox.className = 'alert-message ' + kind;
            updateBox.replaceChildren(...content);
            updateBox.hidden = false;
        }
        function dismissUpdateBox() {
            updateBox.hidden = true;
            previousUpgrade = undefined;
        }
        function formatSize(bytes) {
            const size = Number(bytes);
            return size > 0 ? (size / 1048576).toFixed(2) + ' MiB' : '';
        }
        function phaseLabel(state) {
            if (state?.phase === 'starting') return _('Starting upgrade...');
            if (state?.phase === 'checking') return _('Checking release metadata...');
            if (state?.phase === 'downloading') return _('Downloading package and checksums...');
            if (state?.phase === 'verifying') return _('Verifying SHA256 checksum...');
            if (state?.phase === 'installing') return _('Installing package...');
            return state?.message || _('Starting upgrade...');
        }
        function showUpgradeState(state) {
            if (!state || state.state === 'idle')
                return;
            if (state.state === 'running')
                upgradeSeenAt = Date.now();
            const serialized = JSON.stringify(state);
            if (serialized === previousUpgrade)
                return;
            previousUpgrade = serialized;
            if (state.state === 'running') {
                upgradeActive = true;
                const detail = [
                    state.current && state.latest ? state.current + ' → ' + state.latest : (state.tag || ''),
                    state.asset
                ].filter(Boolean).join(' · ');
                const nodes = [E('strong', {}, phaseLabel(state))];
                if (detail)
                    nodes.push(E('div', {}, detail));
                setUpdateBox('notice', ...nodes);
                return;
            }
            upgradeActive = false;
            upgradeSeenAt = state.state === 'done' && state.phase === 'completed' ? Date.now() : null;
            if (state.state === 'done') {
                const version = state.current || state.latest || '';
                const title = state.phase === 'up_to_date' ? _('Already up to date') : _('Upgrade completed');
                setUpdateBox('success',
                    E('strong', {}, title + (version ? ' (' + version + ')' : '')),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', {
                            type: 'button',
                            class: 'btn cbi-button cbi-button-action',
                            click: function () {
                                if (typeof window !== 'undefined' && window.location && window.location.reload)
                                    window.location.reload();
                            }
                        }, _('Reload Page')),
                        ' ',
                        E('button', {
                            type: 'button',
                            class: 'btn cbi-button',
                            click: dismissUpdateBox
                        }, _('Dismiss'))
                    ])
                );
                return;
            }
            if (state.state === 'error' || state.ok === false) {
                const msg = state.message || state.error || _('Upgrade failed');
                setUpdateBox('warning',
                    E('strong', {}, _('Upgrade failed')),
                    E('div', {}, msg),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', { type: 'button', class: 'btn cbi-button', click: dismissUpdateBox }, _('Dismiss'))
                    ])
                );
            }
        }
        function startUpgrade(tag) {
            previousUpgrade = undefined;
            upgradeActive = true;
            upgradeSeenAt = Date.now();
            setUpdateBox('notice', E('strong', {}, _('Starting upgrade...')));
            return concord.upgradeApp(tag).then(function (result) {
                if (result?.ok === false) {
                    showUpgradeState({ state: 'error', message: result.error || _('Failed to start upgrade') });
                } else {
                    showUpgradeState(result);
                }
            });
        }
        function showCheckResult(info) {
            previousUpgrade = undefined;
            if (!info || !info.ok) {
                setUpdateBox('warning',
                    E('strong', {}, _('Update check failed')),
                    E('div', {}, info?.error || _('Update check failed')),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', { type: 'button', class: 'btn cbi-button', click: dismissUpdateBox }, _('Dismiss'))
                    ])
                );
                return;
            }
            if (!info.has_update) {
                const cur = info.current || appVersion || info.latest || '';
                setUpdateBox('notice',
                    E('strong', {}, _('Already up to date') + (cur ? ' (' + cur + ')' : '')),
                    E('div', { style: 'margin-top: 6px;' }, [
                        E('button', { type: 'button', class: 'btn cbi-button', click: dismissUpdateBox }, _('Dismiss'))
                    ])
                );
                return;
            }
            const meta = [
                (info.current || appVersion) + ' → ' + info.latest,
                info.arch,
                formatSize(info.size)
            ].filter(Boolean).join(' · ');
            const actions = [
                E('button', {
                    type: 'button',
                    class: 'btn cbi-button cbi-button-positive',
                    click: function () { return startUpgrade(info.tag); }
                }, _('Upgrade App and Core'))
            ];
            if (info.html_url) {
                actions.push(' ', E('a', {
                    class: 'btn cbi-button',
                    href: info.html_url,
                    target: '_blank',
                    rel: 'noopener noreferrer'
                }, _('View Release')));
            }
            actions.push(' ', E('button', {
                type: 'button',
                class: 'btn cbi-button',
                click: dismissUpdateBox
            }, _('Dismiss')));
            setUpdateBox('notice',
                E('strong', {}, _('App and Concord core update available')),
                E('div', {}, meta),
                E('div', { style: 'margin-top: 6px;' }, actions)
            );
        }
        showWarnings(data[4]);
        if (data[5]?.state === 'running')
            showUpgradeState(data[5]);""")
            text = replace_once(text, "return concord.reload();", "return concord.reload().finally(() => concord.configWarnings().then(showWarnings));")
            text = replace_once(text, "return concord.restart();", "return concord.restart().finally(() => concord.configWarnings().then(showWarnings));")
            text = replace_once(
                text,
                """        o = s.option(form.Button, 'open_dashboard');
        o.inputtitle = _('Open Dashboard');
        o.onclick = function () {
            return concord.openDashboard();
        };""",
                """        o = s.option(form.Button, 'open_dashboard');
        o.inputtitle = _('Open Dashboard');
        o.onclick = function () {
            return concord.openDashboard();
        };

        o = s.option(form.Button, 'check_update');
        o.inputstyle = 'action';
        o.inputtitle = _('Check App & Concord Core Update');
        o.onclick = function () {
            if (upgradeActive)
                return concord.upgradeStatus().then(showUpgradeState);
            setUpdateBox('notice', E('strong', {}, _('Checking for updates...')));
            return concord.checkUpdate().then(showCheckResult);
        };""",
            )
            text = replace_once(text, "        return m.render();", """        return Promise.resolve(m.render()).then(node => [warningBox, updateBox, node]);""")
            text = replace_once(
                text,
                "_('Transparent Proxy with Mihomo on OpenWrt.')",
                "_('Transparent Proxy with Mihomo on OpenWrt.').replace('Mihomo', 'Concord')",
            )
            text = replace_once(
                text,
                """        element.style.color = running ? 'green' : 'red';
        element.value = running ? _('Running') : _('Not Running');""",
                """        element.title = '';
        if (running.state === 'upgrade-checking') {
            element.style.color = '';
            element.value = _('Checking service after update...');
        } else if (running.running && running.state === 'ready') {
            element.style.color = 'green';
            element.value = _('Running');
        } else if (running.running === false) {
            element.style.color = 'red';
            element.value = _('Not Running');
        } else {
            element.style.color = '';
            if (running.state === 'upgrade-restart-required') {
                element.value = _('Update installed. Restart the service to apply it.');
                element.title = element.value;
            } else if (running.state === 'rules-pending') {
                element.value = _('Rule sets pending') + ' (' + running.pending + ')';
                element.title = _('Check the core log if rule sets remain unavailable.');
            } else if (running.state === 'listener-unavailable') {
                element.value = _('A core listener failed to start. Check the core log.');
            } else if (running.running) {
                element.value = _('Core API unavailable');
            } else {
                element.value = _('Status unavailable');
            }
        }""",
            )
            text = replace_once(
                text,
                "return L.resolveDefault(concord.status()).then(function (running) {",
                """const tasks = [concord.status(), concord.configWarnings()];
            if (upgradeActive && concord.upgradeStatus)
                tasks.push(concord.upgradeStatus());
            return Promise.all(tasks).then(function ([running, report, upgrade]) {
                showWarnings(report);
                if (upgrade)
                    showUpgradeState(upgrade);
                running = concord.statusDuringUpgrade(running, upgradeSeenAt);""",
            )
            text = replace_once(text, "return renderStatus(running);",
                                "return renderStatus(concord.statusDuringUpgrade(running, upgradeSeenAt));")
            text = replace_once(
                text,
                """        o = s.option(form.Flag, 'test_profile', _('Test Profile'));
        o.rmempty = false;

""",
                "",
            )
            text = replace_once(
                text,
                """        s.tab('environment_variable', _('Environment Variable Config'));

        o = s.taboption('environment_variable', form.Value, 'env_go_max_procs', 'GOMAXPROCS');
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('environment_variable', form.Value, 'env_go_mem_limit', 'GOMEMLIMIT');
        o.datatype = 'uinteger';
        o.placeholder = _('Unlimited');

        o = s.taboption('environment_variable', form.DynamicList, 'env_safe_paths', _('Safe Paths'));
        o.load = function (section_id) {
            return this.super('load', section_id)?.split(':');
        };
        o.write = function (section_id, formvalue) {
            this.super('write', section_id, formvalue?.join(':'));
        };

        o = s.taboption('environment_variable', form.Flag, 'env_disable_loopback_detector', _('Disable Loopback Detector'));
        o.rmempty = false;

        o = s.taboption('environment_variable', form.Flag, 'env_disable_quic_go_gso', _('Disable GSO of quic-go'));
        o.rmempty = false;

        o = s.taboption('environment_variable', form.Flag, 'env_disable_quic_go_ecn', _('Disable ECN of quic-go'));
        o.rmempty = false;

        o = s.taboption('environment_variable', form.Flag, 'env_skip_system_ipv6_check', _('Skip System IPv6 Check'));
        o.rmempty = false;

""",
                "",
            )
        if source.name == "nikki.js":
            text = text.replace("callNikki", "callConcord")
        if dest.startswith("www/luci-static/resources/view/concord/") and dest.endswith(".js"):
            put(dest, minify_js(text))
        else:
            put(dest, minify_js(text) if dest.endswith(".js") else text)

for name in ("concord-helpers.js", "concord-cn-bypass.js", "concord-tailscale.js"):
    source = project / "files/luci/htdocs/luci-static/resources/tools" / name
    put("www/luci-static/resources/tools/" + name, minify_js(source.read_text()))

po2lmo = shutil.which("po2lmo") or project / "build/po2lmo"
for directory, language in (("zh_Hans", "zh-cn"), ("zh_Hant", "zh-tw")):
    base = luci / "po" / directory / "nikki.po"
    extra = project / "files" / f"{language}.po"
    target = root / f"usr/lib/lua/luci/i18n/concord.{language}.lmo"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "concord.po"
        source.write_text(base.read_text() + "\n" + extra.read_text())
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
put("usr/share/concord/dashboard-patches.json", json.dumps(patches))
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
