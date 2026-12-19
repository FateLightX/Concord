<div align="center">

# Concord

**Experimental OpenWrt port evaluating the Rust Concord core · Based on OpenWrt Nikki**

**[简体中文](README.md) · English**

</div>

---

## Experimental Notice & Disclaimer

> [!IMPORTANT]
> - **Experimental purpose & no long-term maintenance**: This repository is a personal, experimental project created to **evaluate the real-world runtime behavior and flash/memory footprint of the Rust-based Concord core on resource-constrained OpenWrt routers**. It is **not** a long-term maintained project, carries no guarantee of future updates, bug fixes, or support, and may be discontinued or archived at any time. Interested users are encouraged to fork and build from source, or wait for potential official integration in upstream [OpenWrt Nikki](https://github.com/nikkinikki-org/OpenWrt-nikki).
> - **Intended use & compliance**: This repository only contains open-source integration, build, and packaging scripts. It **does not** include, provide, host, or endorse any proxy nodes, subscriptions, or third-party network services. All code and prebuilt artifacts are provided **"AS IS"** without warranty of any kind, strictly for lawful technical learning, benchmarking, and research. Users assume all risks and responsibility for complying with applicable local laws and regulations.
> - **No affiliation**: This project is independent and not affiliated with or endorsed by OpenWrt, OpenWrt Nikki, Concord, or Zashboard. All upstream copyrights and licenses remain with their respective authors.

This package ports [OpenWrt Nikki](https://github.com/nikkinikki-org/OpenWrt-nikki)'s service scripts and LuCI UI into a separate namespace (**Services → Concord**, isolated UCI config and nftables table) bundled with the [Concord](https://github.com/concord-net/concord) core and [Zashboard](https://github.com/Starfie1d1272/zashboard) for side-by-side evaluation.

The OpenWrt package identifier is `luci-app-concord`.

Build scripts, package files, tests, and upstream patches are grouped under [`luci-app-concord/`](luci-app-concord/). Run `python3 update-assets.py` there, then `./build-core.sh aarch64-unknown-linux-musl` or `./build-core.sh x86_64-unknown-linux-musl` to build the core with the multi-file dashboard updater. Outputs are in `build/` and `build/x86_64/`, respectively.

The Concord service scripts, LuCI views, RPC module, and translations are maintained in `luci-app-concord/files/`. With the core and bundled assets available, the install tree can be staged offline from a source snapshot.

### Build and verify

The following example builds an x86_64 package. For aarch64, use `--cpu aarch64`, `build/concord.gz`, and `aarch64_cortex-a53`.

```sh
cd luci-app-concord
python3 update-assets.py
./build-core.sh x86_64-unknown-linux-musl
root=$(mktemp -d)
python3 build-root.py "$root" --cpu x86_64 --core build/x86_64/concord.gz
python3 pack.py "$root" luci-app-concord-0.1.0-r59_x86_64.ipk
node check-luci.mjs "$root"
```

`build-root.py` stages an offline install tree, `pack.py` creates an IPK or APK, and `check-luci.mjs` checks the LuCI views, RPC module, bundled resources, and configuration wiring. The package version comes from the output filename and should be updated for each release.

LuCI checks for a new app package and upgrades the bundled core with it.
**Check App & Concord Core Update** uses the existing updater to install a new `luci-app-concord` package, which carries the matching Concord core. The core therefore updates with the package.

---

## What the experiment measures

This experiment explores how running the Rust-based Concord core affects resource usage and runtime behavior on OpenWrt routers with limited flash and RAM. On a Linksys E8450, it tracks unpacked file size and service memory use at idle, during a short concurrent workload, and after the load stops.

The comparison below records RSS, request completion, and throughput for both deployments under the same isolated workload. The figures reflect how each full deployment behaves under those conditions, including the effects of the core implementation and allocator settings. Long-term stability, CPU overhead, and maximum throughput are still untested in this comparison.

---

## Flash and memory usage

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/benchmark-en-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/benchmark-en-light.svg" />
  <img alt="Concord flash and memory footprint comparison" src="assets/benchmark-en-light.svg" width="100%" />
</picture>

**Daily observation on Linksys E8450**: Concord r27 used roughly **28–34 MiB RSS**; the chart's idle and peak figures come from an isolated ~50-second load test on OpenWrt 25.12.6.

<details>
<summary>View detailed numbers and benchmark conditions</summary>

| Metric | Original Nikki 1.26.2 + Mihomo v1.19.34 | Concord (r27) | Difference |
| :--- | ---: | ---: | ---: |
| **Flash** (uncompressed installed files) | **54.82 MiB** | **29.51 MiB** | **-25.31 MiB (-46.2%)** |
| **Memory** (combined service RSS) | Idle **46.58 MiB** · Peak **79.49 MiB** | Idle **16.23 MiB** · Peak **18.58 MiB** | Idle **-30.35 MiB** · Peak **-60.91 MiB** |

- **Setup**: Isolated network, 48 local SOCKS5 test nodes, 8 rule sets (120,290 rules), DNS Fake-IP + persistence + TUN enabled; ~20 new HTTPS requests/s (up to 32 concurrent, ~50 s, 1,000 requests with 0 failures at ~2.54 MiB/s). After 30 s idle: 79.50 MiB vs 18.55 MiB.

</details>

---

## Notes

Full protocol and field list are described in [Concord compatibility](https://github.com/concord-net/concord/blob/62ba5f98e7de41dc517dc0166fa4b15f241a26c4/docs/compatibility.md).

### Uploaded profiles and LuCI settings

LuCI uploads and subscriptions accept complete Clash profiles. Normal LuCI mode removes ports, listeners, external controllers, TLS, routing marks, and device-level mesh settings before merging, so LuCI and Mixin Config keep control of service orchestration. Other settings such as authentication, `dns`, `tun`, and `sniffer` remain available for merging and can be replaced with their Overwrite options. Core Only skips LuCI and Mixin and passes the selected profile to Concord unchanged.

Service-level parameters are managed by LuCI's Mixin Config. **Overwrite Fallback Filter** is disabled by default under DNS Config. When enabled, it exposes GeoIP, country code, GeoSite, IP CIDR, and domain filters, and replaces `dns.fallback-filter` from the uploaded profile. This makes the Concord and Mihomo fallback DNS defaults explicit.

A minimal uploaded profile can contain only nodes, proxy groups, and rules.

```yaml
proxies:
  # node list
proxy-groups:
  # proxy groups
rules:
  - MATCH,DIRECT
```

The package disables the Concord service by default and points the default profile at a placeholder subscription URL. Enter a real subscription URL in LuCI, or upload and select a local profile before first use.

- **Mainland China IP bypass**: LuCI shows the CNIP and CNIPv6 sources under Proxy Config → Bypass and can refresh the lists daily at a chosen router-local time. Both sets use the same upstream list, split by address family.
- **Router-local proxying with custom firewall rules**. Concord reserves bit `0x40000000` of `ct mark` to bypass its own outbound connections under local TCP TPROXY and direct subscription retries under local TCP TPROXY or TUN. Direct subscription download processes use group ID `9913`. Other firewall rules should preserve this connection-mark bit and copy only their own bits between connection and packet marks. Other services should use their own group IDs.
- **Dashboard & Automatic Tiered Reload**: Non-loopback controllers require an API secret. Zashboard updates are checked for Concord compatibility, and a rejected update leaves the current dashboard in place. Reloads now automatically choose hot reload (nodes/subscriptions/groups/rules), atomic nftables update (firewall rules), route refresh (routing options), or a guarded full restart (TUN/controller/procd changes). Upgrading users who previously left legacy `fast_reload` disabled will also enter automatic mode by default; enable **Always Full Restart** (`option force_restart '1'`) if you want every reload to perform a full restart.
- **Bundled GeoX and Zashboard GeoIP data**: `update-assets.py` refreshes and verifies the latest MetaCubeX GeoSite, GeoIP and ASN files, the latest Zashboard release, and its GeoLite2 Country and DB-IP City databases. Packages include these snapshots. Concord seeds its persistent core data directory on first use and checks GeoX updates every 24 hours by default. Zashboard reads its default country, ASN and city databases from local dashboard assets. The full snapshot is about **85 MB**, including roughly **57 MB** for compressed DB-IP City data.

The package records the core version, binary SHA-256, and upstream source revision. The source baseline and OpenWrt patches live under `luci-app-concord/core/`.

---

## Upstream projects and licenses

| Project | Role | Notes |
| :--- | :--- | :--- |
| [**OpenWrt Nikki**](https://github.com/nikkinikki-org/OpenWrt-nikki) | Service scripts and LuCI base | Port based on v1.26.2, with v1.27.0's TUN route-restore hotplug, nftables set flags, and sysupgrade cache-retention fixes adapted; runtime configuration and service namespaces use Concord |
| [**Concord**](https://github.com/concord-net/concord) | Rust network core | Pinned revision and patches under `luci-app-concord/core/`; third-party licenses retained |
| [**Starfie1d1272/Zashboard v3.31.0**](https://github.com/Starfie1d1272/zashboard/releases/tag/v3.31.0) | Bundled web dashboard | Uses `dist.zip`; MIT license and third-party notices retained |
