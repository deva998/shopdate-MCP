# 店铺数据工具 · 作者 Rakel · https://rakel.top · MIT 协议
"""tb mcp：把这个包里的平台做成一个本地 MCP 服务（stdio），交给 AI 客户端（Claude Code、Codex、Cursor……）用。

薄壳：每次调用工具都在子进程里跑现成的命令行（python -m tb <平台> <命令> …），把输出交回去。
- 取数、护栏、报错都在命令行里，这里不重写；
- 命令行往 stdout 打字，放在子进程里不会弄坏 MCP 的协议通道；
- 每次调用自己开桥、用完释放，几个 AI 客户端同时开着也不抢端口；
- MCP 服务由 AI 客户端直接拉起，不在它的命令沙箱里（Codex 的沙箱会拦本机端口），它的子进程也一样。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .core import modules

ROOT = Path(__file__).resolve().parent.parent          # 包根目录：tb/ 的上一层
GUIDES = ROOT / "references"                           # 各包的分析方法（打包时从 delivery/<产品>/references 拷来）
TIMEOUT = float(os.environ.get("TB_MCP_TIMEOUT") or 540)   # 一条命令最长跑多久（秒）；Codex 的工具超时由 tb mcp install 调到 600
INLINE = 20000                                          # 输出超过这么多字就存成文件，只交回开头和文件位置
HEAD = 6000
# MCP 里不让跑的：任何带 --execute 的写操作（修改店铺的命令都要 --execute 才真执行）
DENY = {"mcp": "不能在 MCP 里再起 MCP。"}

INSTRUCTIONS = ("店铺数据（只读）：借用户浏览器里已登录的后台读取店铺数据，不能修改店铺。"
                "本MCP只处理京东商智，platform=jd；天猫、淘宝、生意参谋必须调用独立shopdate-symc（基于sycm-cli）MCP。共用浏览器插件不等于共用业务入口。"
                "先调用 stores 列出京东身份并指定store_key。京东商城链接是页面身份锚点。今日实时用shop-realtime，完整历史日用shop-overview；不要跨平台混用指标。"
                "京东概况、官方商品导出、官方打标新品SKU/SPU及APP四层当日有数据来源已通过实测。新品取数用new-products-sku/new-products-spu，两日对照用new-products-review，固定日历窗测款用product-test；非APP来源不在接入范围；库存仅需当前SKU；订单全量按需抓取并核验分页；广告和客服暂缓接入，其他缺口以guide为准。"
                "连接或店铺身份不明确、变化或发生故障时使用 doctor；命令或参数不明时用 commands；已确认环境和参数后直接用 run；"
                "凡涉及店铺经营分析、日检、复盘、诊断、对比或排查（含口语化询问生意或销售情况），优先加载并遵循 shopdate-analysis Skill；Skill 文件读取失败或未安装时，直接用 guide(topic='shopdate-analysis') 从同一发行包读取规范；接口细节再按需查 guide，纯单项查数直接用 run。独立查询允许并批，复用同店同口径已验证的数据，仅补缺口。category-analysis 不接收二三级类目编号，需要类目走势时用 category-trend。专项重任务按返回状态续跑。")


INSTRUCTIONS += '任何时候取数不使用 Computer Use，只调用对应 shopdate MCP；现有 MCP 无法提供的明确列为缺口，不用其他浏览器或直接请求接口补取。'


def instructions() -> str:
    """还没打开的工具也告诉 AI：用户的问题正好要用到时，推荐打开（征得同意后用 modules 工具打开，没装的会自动下载）。"""
    return INSTRUCTIONS


def available() -> list[str]:
    """用户打开了的模块。"""
    return ['jd']


def display(name: str) -> str:
    return modules.display(name)


def server_key() -> str:
    """写进 AI 客户端配置的名字：只能用英文（Claude Code 的工具名要求 ^[a-zA-Z0-9_-]+$）。
    每个包都带着全部工具，名字固定，打开新模块不会变出第二个服务。"""
    return "shopdate-jd"


def pick(platform: str) -> str:
    if platform not in ('','jd'):raise ToolError('shopdate-jd仅处理京东；天猫、淘宝、生意参谋请调用独立shopdate-symc（sycm-cli）MCP。')
    names = available()
    if not platform:
        if len(names) == 1:
            return names[0]
        raise ToolError(f"这个服务里有几个平台，请指定 platform：{'、'.join(names)}")
    if platform not in names:
        if platform in modules.disabled():
            raise ToolError(modules.not_enabled_hint(platform) + "先问用户要不要打开，同意后用 modules 工具打开。")
        raise ToolError(f"没有这个平台：{platform}。已打开的：{'、'.join(names)}")
    return platform


def state_root() -> Path:
    root = os.environ.get("TB_STATE_ROOT")
    if root:
        return Path(root).expanduser()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "taobao-cli"
    return Path.home() / ".taobao-cli"


async def execute(argv: list[str], timeout: float = TIMEOUT) -> tuple[int, str, str]:
    """在子进程里跑命令行。超时或调用被取消时把子进程杀掉，不留后台进程。"""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    proc = await asyncio.create_subprocess_exec(*argv, cwd=ROOT, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"命令跑了 {timeout:.0f} 秒还没完，已停止。可以缩小日期范围或分几次运行。"
    except asyncio.CancelledError:
        proc.kill()
        raise
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def tb_argv(*args: str) -> list[str]:
    return [sys.executable, "-m", "tb", *args]


async def doctor_diagnostics(platform, store, *, execute_fn=None, identity_budget=25, plugin_budget=3):
    """Short diagnostic budgets include subprocess startup, not just its pipe read.

    Plugin inventory is independent of live identity. Never hold a successful
    identity result behind a slow inventory scan or retry a data request here.
    """
    execute_fn = execute_fn or execute
    started = time.monotonic()
    async def phase(name, argv, budget):
        tick = time.monotonic()
        try:
            result = await asyncio.wait_for(execute_fn(argv, timeout=budget), timeout=budget)
        except asyncio.TimeoutError:
            result = (124, '', f'{name} 阶段超过 {budget:g} 秒，诊断超时；不据此判定登录失效。')
        return result, round((time.monotonic() - tick) * 1000)
    params = ['--store', store] if platform == 'jd' and store else []
    identity, plugin = await asyncio.gather(
        phase('identity', tb_argv(platform, 'doctor', *params), identity_budget),
        phase('plugin', tb_argv('plugin'), plugin_budget))
    (code, out, err), identity_ms = identity
    (pc, pout, perr), plugin_ms = plugin
    timing = {'identity_ms': identity_ms, 'plugin_ms': plugin_ms,
              'total_ms': round((time.monotonic() - started) * 1000),
              'identity_budget_ms': round(identity_budget * 1000),
              'plugin_budget_ms': round(plugin_budget * 1000)}
    try:
        reported = json.loads(out) if code == 0 else {}
    except ValueError:
        reported = {}
    if isinstance(reported,dict) and reported.get('connected') is True and reported.get('loaded_extension_version'):
        pout = 'Chrome 已握手，运行中扩展版本 '+reported['loaded_extension_version']+'。'
    elif pc:
        pout += '\n插件安装扫描未完成；以实际浏览器身份握手结果为准。'
    release = os.environ.get("SHOPDATE_PACKAGE_VERSION")
    if release:
        release_header = f"本机 MCP 版本：{release}；配套扩展版本：{os.environ['SHOPDATE_BUNDLED_EXTENSION_VERSION']}。"
        out = release_header + "\n" + out
    output = out + '\n\n【插件安装情况】\n' + pout.strip() + '\n\n【诊断耗时】\n' + json.dumps(timing, ensure_ascii=False)
    return code, output, err + ('\n' if err and perr else '') + perr


def _json_summary(raw: str) -> tuple[str, str] | None:
    """若输出为合法 JSON（object/array），返回 (完整JSON原文, 精简结构化摘要)。"""
    stripped = raw.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        data = json.loads(stripped)
    except ValueError:
        return None
    if not isinstance(data, (dict, list)):
        return None
    lines = ["【结构化 JSON 摘要】"]
    if isinstance(data, dict):
        keys = list(data.keys())
        lines.append(f"顶层类型：object，共 {len(keys)} 个字段：{', '.join(keys[:20])}" + (" …" if len(keys) > 20 else ""))
        scalars: list[str] = []
        collections: list[str] = []
        for k, v in data.items():
            if isinstance(v, list):
                sample_keys = ""
                if v and isinstance(v[0], dict):
                    ks = list(v[0].keys())[:10]
                    sample_keys = f"（首项字段：{', '.join(ks)}{' …' if len(v[0]) > 10 else ''}）"
                collections.append(f"  - {k}: list[{len(v)}]{sample_keys}")
            elif isinstance(v, dict):
                ks = list(v.keys())[:10]
                collections.append(f"  - {k}: dict({len(v)} 键：{', '.join(ks)}{' …' if len(v) > 10 else ''})")
            elif len(scalars) < 12:
                val = json.dumps(v, ensure_ascii=False)
                if len(val) > 120:
                    val = val[:117] + "…"
                scalars.append(f"  - {k}: {val}")
        if scalars:
            lines.append("关键字段：\n" + "\n".join(scalars))
        if collections:
            lines.append("集合字段：\n" + "\n".join(collections[:15]))
    else:
        lines.append(f"顶层类型：array，共 {len(data)} 条记录")
        if data and isinstance(data[0], dict):
            ks = list(data[0].keys())[:15]
            lines.append(f"首项字段：{', '.join(ks)}" + (" …" if len(data[0]) > 15 else ""))
        preview = json.dumps(data[:3], ensure_ascii=False, indent=2)
        if len(preview) > HEAD // 2:
            preview = preview[:HEAD // 2] + "\n…"
        lines.append("前 3 条样本：\n" + preview)
    summary = "\n".join(lines)
    if len(summary) > HEAD:
        summary = summary[:HEAD] + "\n…"
    return stripped, summary


async def resolve_unique_jd_store(execute_fn=None) -> tuple[str, str]:
    """当未传 store 时尝试自动识别当前浏览器唯一已登录的京东店铺；非唯一或失败立即报错，绝不猜测。"""
    execute_fn = execute_fn or execute
    code, listing, err = await execute_fn(tb_argv("stores", "list", "--platform", "jd"), timeout=15)
    if code != 0:
        raise ToolError("京东取数未指定 store，且自动识别当前店铺失败；请先调用 stores 列出 store_key。\n" + (err or listing).strip())
    try:
        payload = json.loads(listing)
        items = [s for s in (payload.get("stores") or []) if isinstance(s, dict) and s.get("store_key")]
    except (ValueError, AttributeError, TypeError) as ex:
        raise ToolError("京东取数未指定 store，且无法解析当前店铺身份；请先调用 stores 列出 store_key。") from ex
    unique = {s["store_key"]: s for s in items}
    if len(unique) == 1:
        only = next(iter(unique.values()))
        raw_label = only.get("shop_name") or only.get("name") or only.get("store_name") or only["store_key"]
        label = " ".join(str(raw_label).split())
        return only["store_key"], f"{label} ({only['store_key']})"
    if not unique:
        raise ToolError("当前浏览器未检测到已登录的京东商智店铺，无法自动绑定 store；请先登录京东商智并调用 stores 核对。")
    choices = "、".join(f"{(s.get('shop_name') or s.get('name') or s['store_key'])}[{s['store_key']}]" for s in unique.values())
    raise ToolError(f"当前检测到多个京东店铺（{choices}），必须明确指定 store 参数以防串店。")


def deliver(title: str, code: int, out: str, err: str, *, slug: str, save_result=None) -> str:
    """拼出交回给 AI 的文字；太长就整份存文件（合法 JSON 存 .json 并返回结构摘要），退出码不是 0 时按出错交回。"""
    text = out.strip()
    err_text = err.strip()
    if err_text:
        text += ("\n\n" if text else "") + "【过程信息】\n" + err_text
    if len(text) > INLINE:
        folder = state_root() / "mcp-output"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{re.sub(r'[^0-9A-Za-z._-]+', '_', slug)[:60]}-{uuid4().hex}"
        parsed = _json_summary(out)
        if parsed is not None:
            raw_json, summary = parsed
            path = folder / f"{stamp}.json"
            path.write_text(raw_json, encoding="utf-8")
            text = summary + f"\n\n……原始 JSON 共 {len(raw_json)} 字，已完整保存为合法 JSON：{path}"
            if err_text:
                text += "\n\n【过程信息】\n" + (err_text[:1500] + ("…" if len(err_text) > 1500 else ""))
        else:
            path = folder / f"{stamp}.txt"
            path.write_text(text, encoding="utf-8")
            text = text[:HEAD] + f"\n\n……输出共 {len(text)} 字，太长，只给了开头。完整内容在：{path}"
        if code == 0 and save_result is not None:
            result_id = save_result(path)
            if result_id:
                if path.suffix == ".txt":
                    text += (f"\n用同一 MCP 的 read_result(result_id='{result_id}', offset=0) 按字符分页回读，"
                             "下一页使用返回的 next_offset，无需再次取数。")
                else:
                    text += f"\n用同一 MCP 的 read_result(result_id='{result_id}') 分页回读，无需再次取数。"
    text = f"$ {title}\n" + (text or "（没有输出）")
    if code != 0:
        raise ToolError(text + f"\n\n（退出码 {code}）")
    return text


def guides() -> dict[str, tuple[str, str]]:
    """分析方法（各包 references/*.md）。带「## 通用规则」的是工作流合集：除「目录」「通用规则」外每个二级标题是一个主题
    （「模块 N：」前缀去掉），通用规则每个主题都带上；别的文件整份是一个主题，用它的一级标题当名字。
    几个工具合在一个包里时主题可能重名（生意参谋和 1688 都有「周复盘」），重名的后面带上所在文件的标题。"""
    found: list[tuple[str, str, tuple[str, str]]] = []
    for md in sorted(GUIDES.glob("*.md")):
        text = md.read_text(encoding="utf-8")
        h1 = re.search(r"(?m)^# (.+)$", text)
        title = h1.group(1).strip() if h1 else md.stem
        parts = re.split(r"(?m)^## ", text)[1:]   # 第一段是「# 大标题」
        common = next(("## " + p.strip() for p in parts if p.startswith("通用规则")), "")
        if not common:
            found.append((title, title, ("", text.strip())))
            continue
        for p in parts:
            head = p.split("\n", 1)[0].strip()
            if head not in ("目录", "通用规则"):
                found.append((re.sub(r"^模块\s*\d+\s*[：:]\s*", "", head), title, (common, "## " + p.strip())))
    seen = Counter(name for name, _, _ in found)
    return {(f"{name}（{title}）" if seen[name] > 1 else name): body for name, title, body in found}


def build(*, render=deliver) -> MCPServer:
    # 工具里给 AI 看的错误一律用 ToolError：别的异常 SDK 只回「Error executing tool」，原因会被藏起来
    names = available()
    label = "、".join(display(n) for n in names)
    mcp = MCPServer(name=server_key(), title=f"shopdate-cli · 京东（{label}）", instructions=instructions(),
                    version=os.environ.get('SHOPDATE_PACKAGE_VERSION',''))
    ro = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)
    plat_doc = f"平台：{'、'.join(f'{n}（{display(n)}）' for n in names)}" + ("，只有一个时可以不填。" if len(names) == 1 else "。")
    from shopdate_workflows.concurrent_reads import ConcurrentReads
    reads = ConcurrentReads()
    help_cache: dict[tuple[str, str], str] = {}

    @mcp.tool(description="检查能不能取数：浏览器插件装没装、连不连得上、平台登录状态。出问题时先跑它，按提示处理。" + plat_doc,
              annotations=ro)
    async def doctor(platform: str = "", store: str = "") -> str:
        p = pick(platform)
        code, out, err = await doctor_diagnostics(p, store)
        return render(f"tb {p} doctor", code, out, err, slug=f"{p}-doctor")

    @mcp.tool(description="命令目录：不带 command 时列出这个平台能读的全部数据（每条命令一句说明）；"
                          "带上 command 时给出这条命令的参数说明。运行命令前不确定参数就先看这里。" + plat_doc,
              annotations=ro)
    async def commands(platform: str = "", command: str = "") -> str:
        p = pick(platform)
        key = (p, command.strip())
        if key in help_cache:
            return help_cache[key]
        argv = [p, command, "--help"] if command else [p, "--help"]
        code, out, err = await execute(tb_argv(*argv), timeout=60)
        rendered = render("tb " + " ".join(argv), code, out, err, slug=f"{p}-help")
        help_cache[key] = rendered
        return rendered

    @mcp.tool(description="运行一条只读命令。必须明确 platform=jd；推荐指定 store（stores 返回的 store_key），若当前浏览器仅登录唯一京东店铺且未传 store 将自动核验绑定，多店铺时必须显式指定。京东示例：platform=jd, command=shop-overview, store=jd:mall:123, args=[--date,2026-10-17]；日期项需为字符串。"
                          "after-sales-list 全日新取用 --all-pages，按 next_call 查看进度；仅在接受历史状态时用 --verified-snapshot 重验整日快照，须标出采集时间和缺口。参数照 commands 给出的写，一个参数一项。输出太长时会存成文件（合法 JSON 存为 .json 并返回结构摘要）；"
                          "要整份明细时可以加 --out 文件名。修改店铺的操作（如带 --execute 的）不能在这里运行。" + plat_doc,
              annotations=ro)
    async def run(command: str, args: list[str] | None = None, platform: str = "", store: str = "") -> str:
        p, args = pick(platform), list(args or [])
        if command in DENY:
            raise ToolError(DENY[command])
        if "--execute" in args:
            raise ToolError("带 --execute 的是修改店铺的操作，不能通过 AI 运行。请在终端里自己确认后运行。")
        auto_bound_label = ""
        if p == "jd":
            if "--store" in args:
                raise ToolError("请使用 MCP 的 store 参数绑定店铺，不在 args 中重复传 --store。")
            needs_store = command in (
                "panorama", "refund-review", "refund-cohort", "refund-enrich", "after-sales-list",
                "order-list", "order-review", "product-diagnosis", "inventory-sku", "shop-overview",
                "shop-realtime", "daily-check", "weekly-review", "product-items", "product-full",
                "traffic-sources", "traffic-tree", "traffic-channels", "new-products-sku",
                "new-products-spu", "new-products-review", "product-test", "product-compare-files",
            )
            if needs_store and not store:
                store, auto_bound_label = await resolve_unique_jd_store()
            if store:
                args = [*args, "--store", store]
        argv = tb_argv(p, command, *args)
        # Coalesce matching store-bound reads, including the same verified export request.
        if (store and "--date" in args and command in {
                "shop-overview", "traffic-sources", "category-analysis", "user-overview",
                "industry-overview", "industry-products", "industry-shops", "after-sales-list",
                "traffic-channels", "traffic-tree", "business-analysis", "user-analysis",
                "category-trend", "product-items", "product-full", "new-products-sku", "new-products-spu"}
                and all(arg in {"--date", "--store", "--period", "--compare", "--dimension",
                                "--page", "--source-level", "--category", "--channel", "--business",
                                "--report", "--module", "--section", "--category-type", "--second-id",
                                "--third-id", "--limit", "--transport"} for arg in args if arg.startswith("-"))):
            code, out, err = await reads.run(execute, argv)
        else:
            code, out, err = await execute(argv)
        rendered = render(" ".join(["tb", p, command, *args]), code, out, err, slug=f"{p}-{command}")
        if auto_bound_label:
            return f"（已自动绑定当前唯一京东店铺：{auto_bound_label}）\n" + rendered
        return rendered

    @mcp.tool(description="只列出当前京东商智身份。platform只支持jd，省略也只查京东。返回store_key供run绑定；淘宝/天猫身份请调用独立shopdate-symc（sycm-cli）MCP。", annotations=ro)
    async def stores(platform: str = "") -> str:
        platform=pick(platform)
        params=['stores','list','--platform',platform]
        code,out,err=await execute(tb_argv(*params),timeout=30)
        return render('tb '+' '.join(params),code,out,err,slug='stores-'+platform)

    @mcp.tool(description="分析方法：做整份报告（日检、周复盘、单品诊断、测款、退货归因等）时优先用 shopdate-analysis；缺少 Skill 或需核对接口细节时查本指南。不带 topic 列出全部主题；"
                          "带 topic 给出这个主题的取数步骤、计算方法、报告格式和已验证范围/剩余缺口；topic=完整指南返回全文。",
              annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
    async def guide(topic: str = "", platform: str = "jd") -> str:
        if topic == 'shopdate-analysis':
            skill = Path(__file__).resolve().parents[3] / 'skills/shopdate-analysis/SKILL.md'
            try:
                return skill.read_text(encoding='utf-8')
            except OSError as error:
                raise ToolError('发行包未提供可读的分析规范。') from error
        platform=pick(platform)
        if platform=='jd':
            from .platforms.jd.analysis_guide import guide as jd_guide
            try:
                return json.dumps(jd_guide(topic), ensure_ascii=False, indent=2)
            except (ValueError, OSError, KeyError) as ex:
                raise ToolError('京东指南读取失败：' + str(ex)) from ex
        if platform!='sycm':raise ToolError('未知平台。')
        topics = guides()
        if not topics:
            return "这个包没有附带分析方法。"
        if not topic:
            return "分析方法主题：\n" + "\n".join(f"· {t}" for t in topics)
        hit = topics.get(topic) or next((v for k, v in topics.items() if topic in k), None)
        if not hit:
            raise ToolError(f"没有这个主题：{topic}。可用：{'、'.join(topics)}")
        return "\n\n".join(x for x in hit if x)

    return mcp


def main(argv: list[str]) -> int:
    """tb mcp：起 stdio 服务。tb mcp --check：只检查依赖和工具能不能加载（配置客户端前预热用），不起服务。
    tb mcp install / uninstall：写进或移出 AI 客户端的配置（见 mcp_install）。"""
    if argv[:1] in (["install"], ["uninstall"]):
        from . import mcp_install
        return mcp_install.main(argv)
    if argv[:1] == ["--check"]:
        server = build()
        print(f"MCP 服务可以启动：{server_key()}（{'、'.join(display(n) for n in available())}），分析方法 {len(guides())} 个主题。")
        return 0
    build().run()
    return 0

