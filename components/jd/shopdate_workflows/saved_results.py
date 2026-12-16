"""Read back results issued by this MCP process, without querying the store again."""
import json
from pathlib import Path
from uuid import uuid4

from mcp.server.mcpserver.exceptions import ToolError
from .review_views import VIEWS

PAGE_CHARS = 10000
MAX_FILE_BYTES = 32 * 1024 * 1024


class SavedResults:
    def __init__(self):
        self.files = {}

    def register(self, path, kind=""):
        try:
            path = Path(path).resolve(strict=True)
            stat = path.stat()
        except (OSError, ValueError):
            return ""
        if not path.is_file() or stat.st_size > MAX_FILE_BYTES:
            return ""
        token = uuid4().hex
        if len(self.files) >= 512:
            del self.files[next(iter(self.files))]
        self.files[token] = (path, stat.st_size, stat.st_mtime_ns, kind)
        return token

    def review_hint(self, result_id):
        path, _, _, kind = self.files[result_id]
        if path.suffix != ".json":
            return ""
        views = VIEWS.get(kind, ())
        if not views:
            return ""
        return (f"\n复盘按需直接回读 read_result(result_id='{result_id}', review_view=视图名)"
                f"。可用视图：{'、'.join(views)}。同一视图只读一次，next_offset 非空时续页。"
                "已知视图可直接读取，无需先浏览根节点。")

    def read_review(self, result_id, name, offset=None, limit=None):
        if result_id not in self.files:
            raise ToolError("结果编号无效或已失效，请使用本次服务返回的 result_id。")
        path, _, _, kind = self.files[result_id]
        if path.suffix != ".json":
            raise ToolError("文本结果仅支持字符偏移。")
        view = VIEWS.get(kind, {}).get(name)
        if view is None:
            raise ToolError("该结果没有这个复盘视图，请使用它返回的视图名或显式 JSON 路径。")
        start = view.offset if offset is None else offset
        if type(start) is int and 0 <= start < view.offset:
            raise ToolError("偏移不能早于该复盘视图起点。")
        page = self.read(result_id, view.path, start, view.limit if limit is None else limit,
                         view.fields, end_offset=view.end_offset)
        return {"review_view": name, **page}

    def read(self, result_id, key_path, offset, limit, fields, *, end_offset=None):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ToolError("offset 须为非负整数，limit 须为 1 至 100。")
        if len(key_path) > 20 or len(fields) > 30:
            raise ToolError("路径最多 20 层，投影字段最多 30 个。")
        if result_id not in self.files:
            raise ToolError("结果编号无效或已失效，请使用本次服务返回的 result_id。")
        path, size, mtime, _kind = self.files[result_id]
        try:
            stat = path.stat()
            if path.resolve(strict=True) != path or (stat.st_size, stat.st_mtime_ns) != (size, mtime):
                raise ToolError("保存结果已变更，请使用最新结果编号。")
            with path.open("rb") as stream:
                raw = stream.read(MAX_FILE_BYTES + 1)
            if len(raw) != size:
                raise ToolError("保存结果已变更，请使用最新结果编号。")
            text = raw.decode("utf-8")
        except (OSError, UnicodeError) as error:
            raise ToolError("保存结果已不可读。") from error
        if path.suffix != ".json":
            if key_path or fields:
                raise ToolError("文本结果仅支持字符偏移。")
            chunk = text[offset:offset + min(PAGE_CHARS // 2, limit * 100)]
            end = offset + len(chunk)
            return self.pack(offset, len(text), end, chunk)
        try:
            value = json.loads(text)
            for key in key_path:
                if isinstance(value, dict):
                    value = value[key]
                elif isinstance(value, list) and key.isascii() and key.isdigit():
                    value = value[int(key)]
                else:
                    raise KeyError(key)
        except (ValueError, KeyError, IndexError) as error:
            raise ToolError("结果中不存在该 JSON 路径。") from error

        def project(row):
            if not fields:
                return row
            return {key: row[key] for key in fields if key in row} if isinstance(row, dict) else row

        if isinstance(value, (dict, list)):
            pairs = list(value.items()) if isinstance(value, dict) else value
            if end_offset is not None:
                pairs = pairs[:end_offset]
            page = {} if isinstance(value, dict) else []
            count = 0
            encoded_chars = 0
            omitted = []
            for item in pairs[offset:offset + limit]:
                key, row = item if isinstance(value, dict) else (None, item)
                row = project(row)
                chars = len(json.dumps(row, ensure_ascii=False)) + (len(json.dumps(key, ensure_ascii=False)) if key is not None else 0) + 4
                if chars > PAGE_CHARS:
                    segment = key if key is not None else str(offset + count)
                    preview = list(row)[:12] if isinstance(row, dict) else []
                    info = {"key_path": [*key_path, segment], "keys": preview}
                    note_chars = len(json.dumps(info, ensure_ascii=False)) + 4
                    if encoded_chars + note_chars > PAGE_CHARS:
                        if count == 0:
                            raise ToolError("该项过大，请缩短路径或继续选择子字段。")
                        break
                    omitted.append(info)
                    encoded_chars += note_chars
                    count += 1
                    continue
                if encoded_chars + chars > PAGE_CHARS:
                    break
                if key is None:
                    page.append(row)
                else:
                    page[key] = row
                encoded_chars += chars
                count += 1
            result = self.pack(offset, len(pairs), offset + count, page)
            if omitted:
                result["oversized_items"] = omitted
            return result
        if isinstance(value, str) and len(value) > PAGE_CHARS // 2:
            chunk = value[offset:offset + PAGE_CHARS // 2]
            return self.pack(offset, len(value), offset + len(chunk), chunk)
        return self.pack(offset, 1, 1, value if offset == 0 else None)

    @staticmethod
    def pack(offset, total, end, data):
        return {"offset": offset, "total": total, "next_offset": end if end < total else None, "data": data}
