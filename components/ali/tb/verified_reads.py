"""Store-bound historical CLI reads used exclusively by the MCP run entry."""
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from io import StringIO
import re
import sys

COMMANDS = {
    "sycm": {"home-table", "item-list", "cate-list", "grow-factor", "refund-item-list", "shop-source-overview"},
    "alimama": {"scene-summary"},
}

# These fixed, read-only commands can bind to a store but never share results.
BOUND_ONLY = {
    "sycm": {
        "business-query", "shop-source-tree", "module-query", "market-query",
        "market-deep", "item-detail", "item-flow-source", "item-sku-list",
        "traffic-overview", "traffic-trend",
    },
    "alimama": {"scene-daily"},
}


def bound_read(platform, command, args):
    if command not in BOUND_ONLY.get(platform, ()) and command not in COMMANDS.get(platform, ()):
        return False
    return not any(
        arg.split("=", 1)[0] in {"--out", "--output", "--execute", "--mode", "-o", "-h", "--help"}
        for arg in args
    )


def historical_read(platform, command, args):
    if command not in COMMANDS.get(platform, ()):
        return False
    if any(a in {"--out", "--execute", "-h", "--help", "--output"} or
           a.startswith(("--out=", "--output=")) for a in args):
        return False
    dates = {}
    for index, arg in enumerate(args):
        if arg in ("--date", "--end-date"):
            if arg in dates or index + 1 == len(args):
                return False
            dates[arg] = args[index + 1]
    if "--date" not in dates or (command in {"home-table", "scene-summary"} and "--end-date" not in dates):
        return False
    today = datetime.now(timezone(timedelta(hours=8))).date()
    try:
        return all(date.fromisoformat(value).isoformat() == value and
                   date.fromisoformat(value) < today for value in dates.values())
    except ValueError:
        return False


def main(argv):
    platform, store, command, *args = argv
    if not re.fullmatch(r"sycm:account:[0-9]+", store) or not bound_read(platform, command, args):
        print("该命令不支持指定天猫店铺键或请求参数。", file=sys.stderr)
        return 1
    from .core import accounts, modules, transport
    if platform not in modules.enabled():
        print(modules.not_enabled_hint(platform), file=sys.stderr)
        return 1
    cli = import_module(f"tb.platforms.{platform}.cli")
    try:
        parsed = cli.build_parser().parse_args([command, *args])
    except SystemExit as error:
        return int(error.code or 1)
    if getattr(parsed, "out", None) or getattr(parsed, "mode", None):
        print("共用取数不接受文件写入或连接模式参数。", file=sys.stderr)
        return 1
    load = cli.load_taobao_cookies if platform == "sycm" else cli.load_alimama_cookies

    def verify(server):
        current = accounts._ask(server, "list")["current"].get("taobao", {})
        if not current.get("loggedIn") or "sycm:account:" + str(current.get("uid", "")) != store:
            raise ValueError("当前登录身份与指定 store_key 不符。")

    client = None
    try:
        client = load().client
        server = getattr(client, "_bridge_server", None)
        if server is None:
            raise ValueError("核验店铺身份需要运行中的 Chrome 数据桥。")
        verify(server)
        client._defer_release = True
        with redirect_stdout(StringIO()) as output:
            parsed.func(parsed)
        verify(server)
        sys.stdout.write(output.getvalue())
        return 0
    except (ValueError, KeyError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client._defer_release = False
            transport.release(client)
