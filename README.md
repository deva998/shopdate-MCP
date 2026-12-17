<div align="center">

# shopdate-MCP

**让 AI 直接读懂你的京东商智、生意参谋、万相台与生意经**

[![Release](https://img.shields.io/github/v/release/deva998/shopdate-MCP?style=flat-square&color=0ea5e9)](https://github.com/deva998/shopdate-MCP/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-10b981?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11+-3776ab?style=flat-square)](https://www.python.org/)
[![Chrome](https://img.shields.io/badge/Chrome-116+-f59e0b?style=flat-square)](https://www.google.com/chrome/)

面向电商运营与数据分析的**本地只读 MCP 工具集 + 多维诊断 Skill**。  
通过本机 Chrome 数据桥复用本人已登录后台，一句话让 AI 完成取数、精确归因与商业诊断报告。

[3 分钟极速上手](#-3-分钟极速上手) · [能直接怎么问 AI](#-你能直接这样问-ai) · [工作原理](#-工作原理) · [完整功能清单](功能清单.md)

</div>

---

## ✨ 为什么用 shopdate-MCP？

- **四大电商后台一站直连**：同时覆盖 **京东商智**（`shopdate-jd`）与 **生意参谋 / 万相台 / 生意经**（`shopdate-symc`）。
- **自然语言即分析**：内置 [`shopdate-analysis`](skills/shopdate-analysis/) 多维经营诊断 Skill 与本机精确计算脚本，无需记任何命令。
- **纯只读 · 数据不出本机**：复用本人 Chrome 登录态，绝不提供下单、改价、关停广告等写操作；原始数据全程留在本地处理。
- **多客户端接入**：提供安装脚本和 MCP 配置，适配 Antigravity、Claude Code / Desktop、Cursor、Codex、TRAE、WorkBuddy。实机和业务验证范围见[兼容性说明](docs/VALIDATION.md)。

---

## 💬 你能直接这样问 AI

装好后无需记忆任何参数或命令名，像和资深运营对话一样直接提问即可：

| 业务场景 | 直接对 AI 说 |
| :--- | :--- |
| **每日经营体检** | `京东日体检` / `帮我看下天猫昨日销售表现，从流量-转化-客单多维归因` |
| **今日实时盘中快报** | `看下京东今日实时销售` / `天猫今天卖得怎么样，盘中诊断一下` |
| **万相台投放诊断** | `结合昨天销售，诊断下天猫万相台投放 ROI，该加预算还是控费？` |
| **行业大盘与品类对标** | `对比行业大盘，看看昨天哪些品类跑赢了、哪些在拖后腿？` |
| **售后退款与风控排查** | `排查昨天退款为什么飙升，定位高风险商品` |
| **人群与会员资产分析** | `看下店铺人群资产和会员转化情况，核心短板在哪里？` |

---

## 🔄 工作原理

```mermaid
flowchart LR
    A("💬 自然语言提问<br/>AI + shopdate-analysis") --> B("📦 本地只读 MCP<br/>shopdate-jd · shopdate-symc")
    B --> C("🌐 Chrome 数据桥<br/>同一扩展 · 复用登录态")
    C --> D1("🏪 京东商智<br/>店铺 · 流量 · 行业")
    C --> D2("🏪 阿里后台<br/>生意参谋 · 万相台 · 生意经")
    D1 --> E("📊 本机归因与报告<br/>数据不出本机 · 缺失不补零")
    D2 --> E

    classDef primary fill:#F8FAFC,stroke:#64748B,stroke-width:1.5px,color:#0F172A
    classDef accent fill:#EFF6FF,stroke:#3B82F6,stroke-width:1.5px,color:#1E3A8A
    classDef output fill:#ECFDF5,stroke:#10B981,stroke-width:1.8px,color:#065F46

    class A,B,C accent
    class D1,D2 primary
    class E output
```

**安全与数据口径原则：**
- **严格只读、不绕风控**：不使用 Computer Use 模拟点击；遇到验证码或风控立即停止，由用户本人处理后再查询。
- **口径严谨、绝不编造**：接口缺失时明确标注缺口，不补零、不跨口径混算、不用本店类目替代行业排名。
- **环境要求**：64 位 Python 3.11+、Chrome 116+（Windows 已完整实测；macOS 及部分客户端兼容性见 [验证说明](docs/VALIDATION.md)）。

---

## 🚀 3 分钟极速上手

### 方式一：一句话让 AI Agent 自动安装（推荐）

将下面这段话直接发给具备本地终端权限的 AI Agent（如 Antigravity / Claude Code / Codex / Cursor）：

> 请从 https://github.com/deva998/shopdate-MCP/releases/latest 下载最新正式版 ZIP，校验同名 SHA256 文件后解压，按 `AGENT_INSTALL.md` 安装 MCP 与内置 `shopdate-analysis` Skill 并接入当前客户端（保留我原有的其他 MCP 配置）；检查京东、阿里和复盘摘要三个服务能否启动，确认内置 Skill 已加载，提示我完成插件加载、后台登录及客户端授权，最后汇报安装结果。

按 Agent 引导完成 **Chrome 加载插件 → 登录店铺后台 → 客户端授权** 即可开始使用（详见 [Agent 安装说明](AGENT_INSTALL.md)）。

<details>
<summary><b>方式二：手动安装（展开查看 Windows / macOS 完整步骤）</b></summary>

#### 1. 获取项目
推荐下载 [最新正式版 v1.4.0 ZIP](https://github.com/deva998/shopdate-MCP/releases/download/v1.4.0/shopdate-MCP-v1.4.0.zip)（附 [SHA256 校验文件](https://github.com/deva998/shopdate-MCP/releases/download/v1.4.0/shopdate-MCP-v1.4.0.zip.sha256)），或直接克隆仓库：

```sh
git clone https://github.com/deva998/shopdate-MCP.git
cd shopdate-MCP
```

<details>
<summary>可选：SHA256 校验命令</summary>

```powershell
# Windows PowerShell（核对 Hash 与 .sha256 第一列一致）
Get-FileHash .\shopdate-MCP-v1.4.0.zip -Algorithm SHA256
Get-Content .\shopdate-MCP-v1.4.0.zip.sha256
```

```sh
# macOS
shasum -a 256 -c shopdate-MCP-v1.4.0.zip.sha256
```

</details>

#### 2. 运行安装脚本

```powershell
# Windows PowerShell（如网络慢可在末尾加 -IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple）
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

```sh
# macOS（如网络慢可在末尾加 --index-url https://pypi.tuna.tsinghua.edu.cn/simple）
sh ./install.sh
```

国内网络如遇 PyPI 无法解析 `curl-cffi`，Windows 在安装命令后加 `-IndexUrl https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple`，macOS 加 `--index-url https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple`。

脚本会输出 `CHROME_EXTENSION`（插件目录）、`MCP_CONFIG_EXPORT`（各客户端配置目录）和 `ANALYSIS_SKILL_SOURCE`（分析 Skill 源目录）。

#### 3. 加载 Chrome 数据桥并登录后台
1. 打开 `chrome://extensions`，开启右上角**开发者模式**。
2. 点击**加载已解压的扩展程序**，选择 `CHROME_EXTENSION` 目录（请勿移动或删除该目录）。
3. 在同一 Chrome 中登录需要使用的京东商智、生意参谋或万相台后台。

> v1.4.0 配套 **0.9.72.4** 数据桥（修复京东 SPU 空指标）。升级指南见 [extension/README.md](extension/README.md)。

#### 4. 合并配置到 AI 客户端
在 `MCP_CONFIG_EXPORT` 中找到对应客户端配置并合并（保留原有其他服务），完成后重启或刷新 MCP：

| 客户端 | 配置文件路径 |
| :--- | :--- |
| Antigravity | `antigravity/mcp.json`，按客户端配置位置合并 `mcpServers` |
| Codex | `codex/config.toml` |
| Claude Code | `claude-code/.mcp.json` |
| Claude Desktop | `claude-desktop/mcp.json` |
| Cursor | `cursor/mcp.json` |
| TRAE | `trae/mcp.json` |
| WorkBuddy | `workbuddy/` 下三个服务分别导入 |

</details>

### 安装配套分析 Skill

将同一个安装包的 `ANALYSIS_SKILL_SOURCE` 完整安装到客户端支持的 Skill 目录。使用 GitHub 当前分支的同版代码时，也可以用下列命令安装：

```sh
npx skills add deva998/shopdate-MCP -g
```

也可将 `ANALYSIS_SKILL_SOURCE` 目录按客户端说明安装（MCP 启动检查只覆盖服务，Skill 需在客户端另行确认加载，详见 [安装验收](AGENT_INSTALL.md#3-检查是否可用)）。

### 验证是否安装成功

对 AI 发送这句话进行自检：

> 请检查 `shopdate-jd` 和 `shopdate-symc` 的 `commands`，确认 `shopdate-review-brief` 列出两个只读复盘工具，核对配套 Skill 已加载。用所需平台的 `doctor` 检查数据桥和登录状态，不查询经营报表。

<details>
<summary>客户端未识别时：本地命令行自检</summary>

```powershell
# Windows
.\.venv\Scripts\python.exe -B scripts/check_mcp.py
```

```sh
# macOS
./.venv/bin/python -B scripts/check_mcp.py
```

输出 `"status": "passed"` 说明本地 MCP 正常，只需排查客户端配置路径。

</details>

---

## 📦 核心能力一览

| 模块 | 覆盖能力 | 平台参数 |
| :--- | :--- | :--- |
| **京东商智** | 店铺概况、实时盘中、流量渠道、商品/库存、交易退款、行业大盘 | `jd` |
| **生意参谋 & 生意经** | 店铺核心看板、流量来源、品类/商品排行、交易退款、人群会员、部分市场榜单与竞品 | `sycm` |
| **万相台无界** | 推广总览、场景/计划/活动报表、投放 ROI 诊断与复盘 | `alimama` |
| **诊断与数据核验** | 内置 `guide` / `workflow_catalog` 方法论，自动校验店铺身份、统计周期与数据完整性 | 通用 |

同一客户端可同时提交京东和天猫查询。单个 MCP 服务进程内，同店、同口径的并发基础概况查询会复用已核验的重叠日期。需要全量重取时使用 `refresh=true`。各模块可独立返回，界面显示顺序由客户端决定。

天猫仅需分析销售变化时，使用 `workflow` 的 `task=sales`，传入精确店铺标识和完整历史日。它同时计算当日对前日、最近七日对前七日的访客数、转化率和客单价贡献。退款、推广和增长因子仍需使用对应的完整查询。万相台分页不完整时会停止全量归因。

👉 查看全部已接入接口：[完整功能清单（京东 / 阿里）](功能清单.md)

---

## ❓ 常见问题

| 问题 | 解决方式 |
| :--- | :--- |
| **找不到 Python** | 安装 64 位 Python 3.11+ 并重开终端 |
| **依赖安装超时** | 追加清华镜像参数（见上方手动安装第 2 步） |
| **客户端看不到工具** | 核对 MCP 配置路径，刷新服务或重启客户端 |
| **数据桥连不上** | 保持 Chrome 运行，确认扩展已启用且目录未被移动 |
| **提示未登录或安全验证** | 在本人 Chrome 后台手动完成登录/验证后重新发起查询 |

---

## 📚 更多文档

- [完整功能清单](功能清单.md) · [Agent 安装指南](AGENT_INSTALL.md) · [仓库文件说明](docs/仓库文件说明.md)
- [兼容性与验证范围](docs/VALIDATION.md) · [Windows 安装实测记录](docs/WINDOWS_INSTALL_VERIFICATION.md) · [更新日志](docs/CHANGELOG.md)

---

## 🤝 交流与支持

有想法、定制需求或安装问题，欢迎随时联系交流：

- **Email**：vikk328327@gmail.com
- **X (Twitter)**：[@Amber0880](https://x.com/Amber0880)

如果这个项目帮你省下了每天拉表、做复盘的时间，欢迎点一个 ⭐️ **Star** 或 **Fork** 支持一下！

---

## 📄 License

基于 [MIT License](LICENSE) 开源。请仅用于查询本人拥有合法权限的店铺后台数据，并严格遵守各平台服务协议。
