<div align="center">

# Concord

**OpenWrt 上 Rust Concord 内核的实验性移植与资源占用测试 · 基于 OpenWrt Nikki**

**简体中文 · [English](README.en.md)**

</div>

---

## 实验性质与免责声明

> [!IMPORTANT]
> - **实验目的与非长期维护**：本项目仅为个人实验性质的技术尝试，初衷是**研究和验证 Rust 编写的 Concord 内核在 OpenWrt 低内存路由器上的实际运行效果与闪存/内存占用表现**。本项目**不是长期维护项目**，不承诺持续更新、问题修复或技术支持，随时可能停止维护或归档。如有长期使用或定制需求，建议有兴趣的开发者基于源码自行 fork 构建，或关注并等待 [OpenWrt Nikki](https://github.com/nikkinikki-org/OpenWrt-nikki) 等上游官方项目的原生整合。
> - **用途与合规声明**：本仓库仅提供开源项目的适配、构建与打包脚本，**不包含、不提供、也不推荐任何节点、订阅或第三方网络服务**。所有代码与构建产物均按「原样」（AS IS）提供，不附带任何明示或暗示担保；仅限合法合规的技术学习、性能测试与研究用途，使用者须自行评估风险并严格遵守所在地法律法规，相关后果由使用者自行承担。
> - **独立性说明**：本项目与 OpenWrt、OpenWrt Nikki、Concord、Zashboard 等上游项目无官方从属或背书关系，各上游代码的版权与开源许可均归原作者所有。

本包将 [OpenWrt Nikki](https://github.com/nikkinikki-org/OpenWrt-nikki) 的服务脚本和 LuCI 界面移植到独立命名空间（**服务 → Concord**，独立配置与 nftables 表），并集成 [Concord](https://github.com/concord-net/concord) 内核与 [Zashboard](https://github.com/Starfie1d1272/zashboard) 面板，用于隔离对比测试。

OpenWrt 安装包标识为 `luci-app-concord`。

构建脚本、包文件、测试和上游补丁统一放在 [`luci-app-concord/`](luci-app-concord/) 目录中。发布包使用仓库内的多文件面板更新补丁。进入该目录后运行 `python3 update-assets.py`，再按目标运行 `./build-core.sh aarch64-unknown-linux-musl` 或 `./build-core.sh x86_64-unknown-linux-musl`。两个目标的产物分别位于 `build/` 和 `build/x86_64/`。

Concord 的服务脚本、LuCI 页面、RPC 和翻译源码直接维护在 `luci-app-concord/files/`。准备好核心与内置资源后，可从源码快照离线生成安装树。

### 构建与校验

以下示例生成 x86_64 安装包。构建 aarch64 时使用 `--cpu aarch64`、`build/concord.gz` 和 `aarch64_cortex-a53`。

```sh
cd luci-app-concord
python3 update-assets.py
./build-core.sh x86_64-unknown-linux-musl
root=$(mktemp -d)
python3 build-root.py "$root" --cpu x86_64 --core build/x86_64/concord.gz
python3 pack.py "$root" luci-app-concord-0.1.0-r59_x86_64.ipk
node check-luci.mjs "$root"
```

`build-root.py` 生成离线安装树，`pack.py` 生成 IPK 或 APK，`check-luci.mjs` 检查 LuCI、RPC、资源和配置接线。安装包版本写在输出文件名中，发布新版本时应同步更新这个版本号。

核心更新通过 LuCI 检查新版应用包并一并升级核心。
「检查应用及 Concord 核心更新」会通过现有升级器安装新版 `luci-app-concord` 包，包内附带匹配的 Concord 核心，所以核心随包更新。

---

## 实验关注点

这个实验想了解，在闪存和内存有限的 OpenWrt 路由器上，运行 Rust 编写的 Concord 核心会怎样影响整套服务的资源占用和运行表现。以 Linksys E8450 为例，观察解包后的文件大小，以及服务在空载、短时并发和停压后的内存占用。

下方对比采用相同的隔离负载，记录两套部署的 RSS、请求完成情况和吞吐。结果反映这两套部署在该条件下的表现，包含核心实现和内存分配器设置的影响。本次对比未覆盖长期稳定性、CPU 开销和极限吞吐。

---

## 闪存与内存对比

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/benchmark-zh-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/benchmark-zh-light.svg" />
  <img alt="Concord 闪存与内存占用对比" src="assets/benchmark-zh-light.svg" width="100%" />
</picture>

**E8450 日常观察**：Concord r27 约 **28–34 MiB RSS**；上图空载与峰值数据来自 Linksys E8450（OpenWrt 25.12.6）约 50 秒的隔离网络压测。

<details>
<summary>查看详细对比数据与测试条件</summary>

| 对比项 | 原版 Nikki 1.26.2 + Mihomo v1.19.34 | Concord (r27) | 差异 |
| :--- | ---: | ---: | ---: |
| **闪存占用**（解压后文件合计） | **54.82 MiB** | **29.51 MiB** | **-25.31 MiB（-46.2%）** |
| **内存占用**（服务进程 RSS 合计） | 空载 **46.58 MiB** · 峰值 **79.49 MiB** | 空载 **16.23 MiB** · 峰值 **18.58 MiB** | 空载 **-30.35 MiB** · 峰值 **-60.91 MiB** |

- **测试条件**：隔离网络、48 个本地 SOCKS5 测试节点与 8 个规则集（120,290 条规则），开启 DNS Fake-IP、Fake-IP 持久化与 TUN；每秒约 20 个新建 HTTPS 请求（最高 32 并发，持续约 50 秒，共 1,000 请求均零失败，吞吐约 2.54 MiB/s）。停压 30 秒后原版为 79.50 MiB，Concord 为 18.55 MiB。

</details>

---

## 注意事项

完整协议与字段差异见 [Concord 上游兼容性说明](https://github.com/concord-net/concord/blob/62ba5f98e7de41dc517dc0166fa4b15f241a26c4/docs/compatibility.md)。

### 上传配置与 LuCI 设置

LuCI 的上传 profile 和订阅允许完整的 Clash 配置。普通 LuCI 模式会在合并前移除端口、监听器、外部控制器、TLS、路由标记和设备级 mesh 等会干扰服务编排的字段，再由 LuCI 和 Mixin Config 接管。认证、`dns`、`tun`、`sniffer` 等其他设置仍参与合并，并可通过对应的 Overwrite 选项覆盖。启用 Core Only 时会跳过 LuCI 与 Mixin，所选配置原样交给 Concord。

服务级参数由 LuCI 的 Mixin Config 管理。DNS Config 中的 **Overwrite Fallback Filter** 默认关闭。启用后可以显式配置 GeoIP、国家代码、GeoSite、IP CIDR 和域名过滤，并覆盖上传 profile 中的 `dns.fallback-filter`。这样使用 fallback DNS 时可以明确设置 Concord 与 Mihomo 之间的默认差异。

最小的上传 profile 可以只包含节点、策略组和规则。

```yaml
proxies:
  # 节点列表
proxy-groups:
  # 策略组
rules:
  - MATCH,DIRECT
```

安装包默认关闭 Concord 服务，默认 profile 指向示例订阅地址。首次使用时请在 LuCI 中填写真实订阅地址，或上传本地 profile 后选择对应文件。

- **绕过大陆 IP**：LuCI「代理配置 → 绕过」显示 CNIP 和 CNIPv6 来源，可按路由器本地时间设定每日更新。两份规则来自同一清单，分别按地址族载入。
- **本机代理与自定义防火墙**。Concord 保留 `ct mark` 的 `0x40000000` 位，用于本机 TCP TPROXY 下 Concord 出站连接的旁路，以及本机 TCP TPROXY 或 TUN 下订阅直连重试的旁路。订阅直连下载进程使用组 ID `9913`。共存的防火墙规则应保留该连接标记位，在连接标记和数据包标记之间仅复制自己使用的位。其他服务应使用自己的组 ID。
- **面板与自动分级重载**：对外监听控制器须配置 API 密钥。更新 Zashboard 时会校验 Concord 适配，不兼容的更新会保留现有面板。重载默认按变更范围自动选择热重载（节点/订阅/策略组/分流规则）、原子更新 nftables（防火墙规则）、重建路由（策略路由）或带过渡守护表的完整重启（TUN/控制器/procd 关键变更）；此前关闭旧版 `fast_reload` 的用户在升级后也会默认进入自动模式，如需每次重载都强制完整重启，可在界面开启「始终完整重启」（`option force_restart '1'`）。
- **内置 GeoX 和 Zashboard GeoIP 数据**：`update-assets.py` 刷新时会下载并校验 MetaCubeX 最新 GeoSite、GeoIP、ASN 数据，以及 Zashboard 最新版、GeoLite2 Country 和 DB-IP City 数据。构建包会携带这些快照，Concord 首次准备核心目录时校验并安装 GeoSite、GeoIP 和 ASN 数据，默认每 24 小时自动检查 GeoX 更新。Zashboard 默认从面板本地数据文件读取国家、ASN 和城市库。完整快照约 **85 MB**，其中 DB-IP City 压缩文件约 **57 MB**。

安装包元数据记录核心版本、二进制 SHA-256 和上游源码提交。核心基线和 OpenWrt 补丁位于 `luci-app-concord/core/`。

---

## 上游项目与许可

| 项目 | 作用 | 说明 |
| :--- | :--- | :--- |
| [**OpenWrt Nikki**](https://github.com/nikkinikki-org/OpenWrt-nikki) | 服务脚本与 LuCI 基础实现 | 以 v1.26.2 为移植基线，适配合入 v1.27.0 的 TUN 重建路由恢复 hotplug、nftables set flags 与 sysupgrade 缓存保留修复；运行时配置和服务命名空间为 Concord |
| [**Concord**](https://github.com/concord-net/concord) | Rust 网络内核 | 固定上游提交与本项目补丁位于 `luci-app-concord/core/`，第三方许可随源码保留 |
| [**Starfie1d1272/Zashboard v3.31.0**](https://github.com/Starfie1d1272/zashboard/releases/tag/v3.31.0) | 内置网页面板 | 使用其 `dist.zip`，保留 MIT 许可与第三方声明 |
