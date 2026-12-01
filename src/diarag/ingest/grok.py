from __future__ import annotations

import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Iterator

import ijson

from ..models import ParsedConversation, ParsedMessage
from .chatgpt import (
    MAX_ZIP_MEMBERS,
    ExportFormatError,
    _LimitedReader,
    _build_qa_pairs,
    _hash_json,
)

try:  # ijson 不同版本导出位置略有差异
    from ijson.common import JSONError as _JSONError
except Exception:  # noqa: BLE001
    _JSONError = ValueError  # type: ignore[assignment,misc]

GROK_BACKEND_JSON = "prod-grok-backend.json"


def _from_epoch(value: float, *, millis: bool) -> str | None:
    try:
        seconds = value / 1000.0 if millis else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _to_iso(value: Any) -> str | None:
    """兼容 ISO 字符串、Unix 时间戳和 Mongo 的 {"$date": {"$numberLong": ...}}。"""
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        date = value.get("$date", value)
        if isinstance(date, dict):
            raw = date.get("$numberLong") or date.get("$numberInt")
            if raw is not None:
                try:
                    return _from_epoch(float(raw), millis=True)
                except (TypeError, ValueError):
                    return None
        return None
    if isinstance(value, (int, float)):
        return _from_epoch(float(value), millis=float(value) > 1e12)
    if isinstance(value, str):
        text = value.strip()
        candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError:
            try:
                number = float(text)
            except ValueError:
                return None
            return _from_epoch(number, millis=number > 1e12)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    return None


def _extract_text(response: dict[str, Any]) -> str:
    message = response.get("message")
    if isinstance(message, str):
        return message.strip()
    if isinstance(message, dict):
        text = message.get("text")
        if isinstance(text, str):
            return text.strip()
    return ""


def _response_list(raw: dict[str, Any]) -> list[dict[str, Any]]:
    responses: list[dict[str, Any]] = []
    for item in raw.get("responses") or []:
        response = item.get("response") if isinstance(item, dict) else None
        if isinstance(response, dict) and response.get("_id"):
            responses.append(response)
    return responses


def _terminal_id(responses: list[dict[str, Any]]) -> str | None:
    if not responses:
        return None
    parent_ids = {
        response.get("parent_response_id")
        for response in responses
        if response.get("parent_response_id")
    }
    terminals = [
        response for response in responses if response["_id"] not in parent_ids
    ]
    if not terminals:
        return responses[-1]["_id"]
    order = {response["_id"]: index for index, response in enumerate(responses)}
    return max(
        terminals,
        key=lambda response: (
            _to_iso(response.get("create_time")) or "",
            order[response["_id"]],
        ),
    )["_id"]


def _active_responses(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """沿 leaf_response_id / parent 回溯，只保留当前激活分支。

    Grok 导出里重新生成会产生兄弟 response；部分会话的 leaf_response_id
    为空或不在导出中，此时退化为“没有子节点的终端 response”。
    """
    responses = _response_list(raw)
    by_id = {response["_id"]: response for response in responses}
    leaf = (raw.get("conversation") or {}).get("leaf_response_id")
    if leaf not in by_id:
        leaf = _terminal_id(responses)

    path: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = leaf
    while cursor and cursor in by_id and cursor not in seen:
        seen.add(cursor)
        response = by_id[cursor]
        path.append(response)
        parent = response.get("parent_response_id")
        cursor = parent if isinstance(parent, str) else None
    path.reverse()
    return path


def parse_grok_conversation(
    raw: dict[str, Any], *, source: str = "grok"
) -> ParsedConversation:
    conversation = raw.get("conversation")
    if not isinstance(conversation, dict):
        raise ExportFormatError("Grok 会话缺少 conversation 结构")

    messages: list[ParsedMessage] = []
    for response in _active_responses(raw):
        sender = str(response.get("sender") or "").lower()
        if sender in ("human", "user"):
            role = "user"
        elif sender in ("assistant", "bot", "grok"):
            role = "assistant"
        else:
            continue
        text = _extract_text(response)
        if not text:
            continue
        response_id = str(response.get("_id"))
        parent = response.get("parent_response_id")
        messages.append(
            ParsedMessage(
                node_id=response_id,
                parent_id=parent if isinstance(parent, str) else None,
                role=role,
                text=text,
                created_at=_to_iso(response.get("create_time")),
                model=response.get("model") or None,
            )
        )

    conversation_id = conversation.get("id")
    if not conversation_id:
        conversation_id = _hash_json(
            {
                "title": conversation.get("title"),
                "create_time": conversation.get("create_time"),
            }
        )[:24]

    model = next((message.model for message in messages if message.model), None)
    title = (conversation.get("title") or "").strip() or None
    if not title and messages:
        title = messages[0].text[:60]

    metadata = {
        key: conversation[key]
        for key in ("temporary", "starred", "creation_source")
        if conversation.get(key) is not None
    }

    return ParsedConversation(
        source=source,
        source_conv_id=str(conversation_id),
        title=title,
        model=model,
        created_at=_to_iso(conversation.get("create_time")),
        updated_at=_to_iso(conversation.get("modify_time")),
        messages=messages,
        qa_pairs=_build_qa_pairs(messages),
        raw_hash=_hash_json(raw),
        metadata=metadata,
    )


def _find_backend_member(infos: list[zipfile.ZipInfo]) -> str:
    names = [info.filename for info in infos if not info.is_dir()]
    exact = [
        name
        for name in names
        if name.rsplit("/", 1)[-1] == GROK_BACKEND_JSON
    ]
    if not exact:
        raise ExportFormatError(
            f"压缩包中没有 {GROK_BACKEND_JSON}，请确认是 Grok 导出的 zip"
        )
    exact.sort(key=lambda name: (name.count("/"), len(name)))
    return exact[0]


def _iter_stream(stream: BinaryIO) -> Iterator[dict[str, Any]]:
    try:
        yield from ijson.items(stream, "conversations.item")
    except _JSONError as exc:  # type: ignore[misc]
        raise ExportFormatError(f"{GROK_BACKEND_JSON} 解析失败: {exc}") from exc


def iter_grok_conversations(
    path: str | Path, *, max_json_bytes: int
) -> Iterator[dict[str, Any]]:
    """流式遍历 Grok 导出中的 conversations 数组。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))

    suffix = p.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(p) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_MEMBERS:
                raise ExportFormatError("压缩包内文件数量异常，已拒绝导入")
            member = _find_backend_member(infos)
            info = zf.getinfo(member)
            if info.file_size > max_json_bytes:
                raise ExportFormatError(
                    f"导出数据超过大小限制（{max_json_bytes} bytes）"
                )
            with zf.open(member) as raw:
                yield from _iter_stream(
                    _LimitedReader(raw, max_json_bytes, [max_json_bytes])
                )
        return

    if suffix == ".json":
        if p.stat().st_size > max_json_bytes:
            raise ExportFormatError(f"{GROK_BACKEND_JSON} 超过大小限制")
        with p.open("rb") as raw:
            yield from _iter_stream(
                _LimitedReader(raw, max_json_bytes, [max_json_bytes])
            )
        return

    raise ExportFormatError("仅支持 Grok 导出的 .zip 或 .json 文件")
