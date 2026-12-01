from __future__ import annotations

import hashlib
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Iterator

import ijson

from ..models import ParsedConversation, ParsedMessage, ParsedQAPair

try:  # ijson 不同版本导出位置略有差异
    from ijson.common import JSONError as _JSONError
except Exception:  # noqa: BLE001
    _JSONError = ValueError  # type: ignore[assignment,misc]

CONVERSATIONS_JSON = "conversations.json"
MAX_ZIP_MEMBERS = 50_000


class ExportFormatError(ValueError):
    """导出文件格式不符合预期。"""


class _LimitedReader:
    """边读边计数，防止 zip 声明的 file_size 造假。"""

    def __init__(self, raw: BinaryIO, limit: int, budget: list[int] | None = None):
        self._raw = raw
        self._limit = limit
        self._budget = budget
        self._total = 0

    def read(self, size: int = -1) -> bytes:
        data = self._raw.read(size)
        self._total += len(data)
        if self._budget is not None:
            self._budget[0] -= len(data)
            if self._budget[0] < 0:
                raise ExportFormatError(
                    f"conversations 数据解压后超过大小限制（{self._limit} bytes）"
                )
        elif self._total > self._limit:
            raise ExportFormatError(
                f"conversations 数据解压后超过大小限制（{self._limit} bytes）"
            )
        return data


_SHARD_RE = re.compile(r"^conversations-(\d+)\.json$")


def _find_conversation_members(infos: list[zipfile.ZipInfo]) -> list[str]:
    """兼容旧版单文件 conversations.json 和新版分片 conversations-NNN.json。"""
    names = [info.filename for info in infos if not info.is_dir()]

    if CONVERSATIONS_JSON in names:
        return [CONVERSATIONS_JSON]

    exact = [n for n in names if n.rsplit("/", 1)[-1] == CONVERSATIONS_JSON]
    if exact:
        exact.sort(key=lambda n: (n.count("/"), len(n)))
        return [exact[0]]

    shards: list[tuple[int, int, str]] = []
    for name in names:
        base = name.rsplit("/", 1)[-1]
        match = _SHARD_RE.match(base)
        if match:
            shards.append((int(match.group(1)), name.count("/"), name))
    if shards:
        shards.sort()
        return [name for _, _, name in shards]

    raise ExportFormatError(
        "压缩包中既没有 conversations.json，也没有 conversations-*.json，"
        "请确认是 ChatGPT 导出的 zip"
    )


def iter_export_conversations(
    path: str | Path, *, max_json_bytes: int
) -> Iterator[dict[str, Any]]:
    """流式遍历导出文件中的所有会话（支持旧版单文件与新版分片）。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))

    suffix = p.suffix.lower()
    if suffix == ".zip":
        with zipfile.ZipFile(p) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_MEMBERS:
                raise ExportFormatError("压缩包内文件数量异常，已拒绝导入")
            members = _find_conversation_members(infos)
            budget = [max_json_bytes]
            for name in members:
                info = zf.getinfo(name)
                if info.file_size > budget[0]:
                    raise ExportFormatError(
                        f"导出数据超过大小限制（{max_json_bytes} bytes）"
                    )
                with zf.open(name) as raw:
                    yield from iter_raw_conversations(
                        _LimitedReader(raw, max_json_bytes, budget)
                    )
        return

    if suffix == ".json":
        if p.stat().st_size > max_json_bytes:
            raise ExportFormatError("conversations.json 超过大小限制")
        with p.open("rb") as raw:
            yield from iter_raw_conversations(
                _LimitedReader(raw, max_json_bytes, [max_json_bytes])
            )
        return

    raise ExportFormatError("仅支持 ChatGPT 导出的 .zip 或 .json 文件")


def iter_raw_conversations(stream: BinaryIO) -> Iterator[dict[str, Any]]:
    try:
        yield from ijson.items(stream, "item", use_float=True)
    except _JSONError as exc:  # type: ignore[misc]
        raise ExportFormatError(f"conversations.json 解析失败: {exc}") from exc


def _to_iso(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _extract_text(content: Any) -> str:
    if not isinstance(content, dict):
        return ""
    if content.get("content_type") not in ("text", "multimodal_text"):
        return ""
    parts = content.get("parts") or []
    pieces: list[str] = []
    for part in parts:
        if isinstance(part, str):
            pieces.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            pieces.append(part["text"])
    return "\n".join(pieces).strip()


def _guess_leaf(mapping: dict[str, Any]) -> str | None:
    # 旧版有 children 字段
    for node_id, node in mapping.items():
        if "children" in node and not node.get("children"):
            return node_id
    # 新版导出可能没有 children，用 parent 关系反推叶子
    parents = {
        node.get("parent")
        for node in mapping.values()
        if isinstance(node.get("parent"), str)
    }
    leaves = [node_id for node_id in mapping if node_id not in parents]
    if leaves:
        return leaves[-1]
    return next(reversed(mapping), None) if mapping else None


def _active_path(mapping: dict[str, Any], current_node: str | None) -> list[dict[str, Any]]:
    """从 current_node 回溯到根，只保留当前激活分支。

    ChatGPT 的 mapping 是树，重新生成会产生兄弟分支；如果全部导入，
    会把废弃回答也当成历史，污染检索和缓存。
    """
    if current_node not in mapping:
        current_node = _guess_leaf(mapping)

    nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = current_node
    while cursor and cursor in mapping and cursor not in seen:
        seen.add(cursor)
        node = mapping[cursor]
        nodes.append(node)
        parent = node.get("parent")
        cursor = parent if isinstance(parent, str) else None
    nodes.reverse()
    return nodes


def _extract_message(node: dict[str, Any], default_model: str | None) -> ParsedMessage | None:
    message = node.get("message") or {}
    author = message.get("author") or {}
    role = author.get("role")
    if role not in ("user", "assistant"):
        return None
    # 工具调用 / 代码解释器中间消息的 recipient 不是 all，跳过
    recipient = message.get("recipient")
    if recipient not in (None, "", "all"):
        return None
    metadata = message.get("metadata") or {}
    if metadata.get("is_visually_hidden_from_conversation"):
        return None

    text = _extract_text(message.get("content"))
    if not text:
        return None

    node_id = node.get("id") or message.get("id")
    if not node_id:
        return None
    return ParsedMessage(
        node_id=str(node_id),
        parent_id=node.get("parent"),
        role=role,
        text=text,
        created_at=_to_iso(message.get("create_time")),
        model=metadata.get("model_slug") or default_model,
    )


def _build_qa_pairs(messages: list[ParsedMessage]) -> list[ParsedQAPair]:
    """把消息序列按「用户发问 → 助手回答」配对。

    连续多条用户消息会合并成一个问题；连续多条助手消息会合并成一个回答。
    """
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for message in messages:
        if message.role == "user":
            current = {
                "question_parts": [message.text],
                "question_id": message.node_id,
                "question_ts": message.created_at,
                "answer_parts": [],
                "answer_id": None,
                "answer_ts": None,
            }
            turns.append(current)
        elif message.role == "assistant" and current is not None:
            if current["answer_id"] is None:
                current["answer_id"] = message.node_id
            current["answer_parts"].append(message.text)
            current["answer_ts"] = message.created_at

    pairs: list[ParsedQAPair] = []
    for turn in turns:
        answer = "\n\n".join(turn["answer_parts"]).strip()
        if not answer:
            continue
        pairs.append(
            ParsedQAPair(
                question="\n\n".join(turn["question_parts"]).strip(),
                answer=answer,
                question_msg_id=turn["question_id"],
                answer_msg_id=turn["answer_id"],
                as_of=turn["answer_ts"],
                created_at=turn["question_ts"],
            )
        )
    return pairs


def _hash_json(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_conversation(raw: dict[str, Any], *, source: str = "chatgpt") -> ParsedConversation:
    mapping = raw.get("mapping")
    if not isinstance(mapping, dict):
        raise ExportFormatError("会话缺少 mapping 结构")

    default_model = raw.get("default_model_slug")
    active_nodes = _active_path(mapping, raw.get("current_node"))

    messages: list[ParsedMessage] = []
    for node in active_nodes:
        parsed = _extract_message(node, default_model)
        if parsed is not None:
            messages.append(parsed)

    conversation_id = raw.get("conversation_id") or raw.get("id")
    if not conversation_id:
        conversation_id = _hash_json(
            {"title": raw.get("title"), "create_time": raw.get("create_time")}
        )[:24]

    metadata = {
        key: raw[key]
        for key in ("default_model_slug", "conversation_template_id", "is_archived")
        if raw.get(key) is not None
    }

    model = default_model
    for message in messages:
        if message.model:
            model = message.model
            break

    return ParsedConversation(
        source=source,
        source_conv_id=str(conversation_id),
        title=raw.get("title"),
        model=model,
        created_at=_to_iso(raw.get("create_time")),
        updated_at=_to_iso(raw.get("update_time")),
        messages=messages,
        qa_pairs=_build_qa_pairs(messages),
        raw_hash=_hash_json(raw),
        metadata=metadata,
    )
