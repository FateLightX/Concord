#!/bin/sh
# Build the OpenWrt-patched, musl Concord core embedded in luci-app-concord.
set -eu
umask 077

project=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target=${1:-aarch64-unknown-linux-musl}
case "$target" in
    aarch64-unknown-linux-musl) zig_target=aarch64-linux-musl; cpu=aarch64; jemalloc_page=12 ;;
    x86_64-unknown-linux-musl) zig_target=x86_64-linux-musl; cpu=x86_64; jemalloc_page='' ;;
    *) echo "Usage: $0 {aarch64-unknown-linux-musl|x86_64-unknown-linux-musl}" >&2; exit 2 ;;
esac

for tool in git cargo rustup python3 zig; do
    command -v "$tool" >/dev/null 2>&1 || { echo "$0: missing build tool $tool" >&2; exit 1; }
done

revision=$(tr -d ' \t\r\n' < "$project/core/upstream-revision")
case "$revision" in *[!a-fA-F0-9]*|'') echo "$0: invalid core/upstream-revision" >&2; exit 1 ;; esac
[ "${#revision}" = 40 ] || { echo "$0: expected a full 40-character source revision" >&2; exit 1; }
core_version=$(tr -d ' \t\r\n' < "$project/core/version")
case "$core_version" in ''|*[!0-9A-Za-z.+-]*) echo "$0: invalid core/version" >&2; exit 1 ;; esac

rustup target list --installed | grep -qx "$target" || {
    echo "Install the Rust target first with rustup target add $target" >&2
    exit 1
}

go_bin=${GO:-go}
command -v "$go_bin" >/dev/null 2>&1 || { echo "$0: install the Go toolchain required by crates/tsnet/go/go.mod" >&2; exit 1; }

build="$project/build"
mkdir -p "$build"
work=$(mktemp -d "${TMPDIR:-/tmp}/concord-core-build.XXXXXX")
cleanup() { rm -rf "$work"; }
trap cleanup EXIT HUP INT TERM
source="$work/source"
git clone --quiet --filter=blob:none --no-checkout https://github.com/concord-net/concord.git "$source"
git -C "$source" checkout --quiet --detach "$revision"
actual_revision=$(git -C "$source" rev-parse HEAD)
[ "$actual_revision" = "$revision" ] || { echo "$0: checked out unexpected source revision $actual_revision" >&2; exit 1; }
git -C "$source" apply --check "$project/core/concord.patch"
git -C "$source" apply "$project/core/concord.patch"
git -C "$source" apply --check "$project/core/concord-openwrt-controller.patch"
git -C "$source" apply "$project/core/concord-openwrt-controller.patch"

workspace_version=$(sed -n '/^\[workspace\.package\]/,/^\[/s/^version = "\([^"]*\)"/\1/p' "$source/Cargo.toml" | head -n 1)
requested_base=${core_version%%+*}
[ -n "$workspace_version" ] && [ "$workspace_version" = "$requested_base" ] || {
    echo "$0: core/version $core_version does not match upstream Cargo version $workspace_version" >&2
    exit 1
}

required_go=$(sed -n 's/^toolchain //p' "$source/crates/tsnet/go/go.mod")
actual_go=$(GOTOOLCHAIN=local "$go_bin" env GOVERSION)
[ "$actual_go" = "$required_go" ] || {
    echo "$0: Tailscale needs $required_go, but $go_bin is $actual_go" >&2
    exit 1
}

wrapper_dir="$work/toolchain"
mkdir -p "$wrapper_dir"
zig_binary=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$(command -v zig)")
zig_lib="$(dirname "$zig_binary")/lib"
libclang=$(find "${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}/Toolchains" -name libclang.dylib -print -quit 2>/dev/null || true)
if [ -z "$libclang" ]; then libclang=$(find "${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}/Toolchains" -name 'libclang*.dylib' -print -quit 2>/dev/null || true); fi
if [ -n "$libclang" ]; then export LIBCLANG_PATH="$libclang"; fi
cc="$wrapper_dir/$cpu-linux-musl-cc"
cxx="$wrapper_dir/$cpu-linux-musl-cxx"
cat > "$wrapper_dir/zig-cc-wrapper.py" <<'PY'
#!/usr/bin/env python3
import os
import sys

zig, mode, target = sys.argv[1:4]
args = []
incoming = sys.argv[4:]
index = 0
while index < len(incoming):
    value = incoming[index]
    if value in ("-Wl,--fix-cortex-a53-843419", "--fix-cortex-a53-843419"):
        # Rust's GNU target spec adds this binutils-only flag; Zig uses LLVM LLD, which rejects it.
        index += 1
        continue
    if value.startswith("--target=") or value.startswith("-target="):
        value = "--target=" + target
    elif value in ("--target", "-target") and index + 1 < len(incoming):
        index += 1
        value = "--target=" + target
    args.append(value)
    index += 1
os.execv(zig, [zig, mode, "-target", target, *args])
PY
chmod 700 "$wrapper_dir/zig-cc-wrapper.py"
printf '#!/bin/sh\nexec "%s" "%s" "%s" cc "%s" "$@"\n' "$(command -v python3)" "$wrapper_dir/zig-cc-wrapper.py" "$(command -v zig)" "$zig_target" > "$cc"
printf '#!/bin/sh\nexec "%s" "%s" "%s" c++ "%s" "$@"\n' "$(command -v python3)" "$wrapper_dir/zig-cc-wrapper.py" "$(command -v zig)" "$zig_target" > "$cxx"
chmod 700 "$cc" "$cxx"
upper_target=$(printf '%s' "$target" | tr '[:lower:]-' '[:upper:]_')
cc_target="CC_$(printf '%s' "$target" | tr '-' '_')"
cxx_target="CXX_$(printf '%s' "$target" | tr '-' '_')"
linker_target="CARGO_TARGET_${upper_target}_LINKER"
rustflags_target="CARGO_TARGET_${upper_target}_RUSTFLAGS"
bindgen_target="BINDGEN_EXTRA_CLANG_ARGS_$(printf '%s' "$target" | tr '-' '_')"
export "$cc_target=$cc" "$cxx_target=$cxx" "$linker_target=$cc"
export "$rustflags_target=-C target-feature=-crt-static"
bindgen_args="-isystem $zig_lib/include -isystem $zig_lib/libc/include/$zig_target -isystem $zig_lib/libc/include/generic-musl -isystem $zig_lib/libc/include/$cpu-linux-any -isystem $zig_lib/libc/include/any-linux-any"
export BINDGEN_EXTRA_CLANG_ARGS="$bindgen_args"
export "$bindgen_target=$bindgen_args"
export CARGO_TARGET_DIR="$work/target"
export ZIG_GLOBAL_CACHE_DIR="$work/zig-global-cache"
export ZIG_LOCAL_CACHE_DIR="$work/zig-local-cache"
export BORING_BSSL_SYSROOT="$zig_lib/libc"
export GO="$go_bin" CONCORD_TSNET_REQUIRED=1
if [ -n "$jemalloc_page" ]; then
    export JEMALLOC_SYS_WITH_LG_PAGE="$jemalloc_page"
else
    unset JEMALLOC_SYS_WITH_LG_PAGE
fi

cd "$source"
cargo build --locked --release --target "$target" -p concord-desktop --features jemalloc
binary="$CARGO_TARGET_DIR/$target/release/concord"
[ -x "$binary" ] || { echo "$0: Concord binary not found at $binary" >&2; exit 1; }
mkdir -p "$build"
for name in concord concord.gz concord.version concord.source-revision concord-source.json concord-log concord.tsnet-manifest libconcord_tsnet.so; do
    rm -f "$build/$name"
done
cp "$binary" "$build/concord"
gzip -n -9 -c "$binary" > "$build/concord.gz.tmp"
mv -f "$build/concord.gz.tmp" "$build/concord.gz"
printf '%s\n' "$core_version" > "$build/concord.version"
printf '%s\n' "$revision" > "$build/concord.source-revision"
libraries=$(find "$CARGO_TARGET_DIR/$target/release/build" -type f -path '*/out/libconcord_tsnet.so' -print)
[ -n "$libraries" ] || { echo "$0: the pinned Tailscale library was not emitted" >&2; exit 1; }
set -- $libraries
[ "$#" = 1 ] || { echo "$0: expected one Tailscale library, found $#" >&2; exit 1; }
cp "$1" "$build/libconcord_tsnet.so"
printf 'Built Concord %s (%s), source %s, and pinned Tailscale library.\n' "$core_version" "$target" "$revision"
