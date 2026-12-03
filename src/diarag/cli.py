"""命令行入口：serve / import / search / cache / mcp 等。"""

from __future__ import annotations

import argparse
import json
import sys

from .cache import AnswerCache
from .config import Settings
from .db import Database
from .embedder import get_embedder
from .ingest.importer import Importer
from .memory import MemoryStore
from .retrieve import Retriever


def _print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run(
        "diarag.api.main:app",
        host=args.host or settings.host,
        port=args.port or settings.port,
        reload=args.reload,
    )
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    db = Database(settings.db_path)
    embedder = get_embedder(settings)
    importer = Importer(
        db,
        embedder,
        user_id=args.user or settings.user_id,
        max_json_bytes=settings.max_json_bytes,
    )
    report = importer.import_many(
        args.paths, user_id=args.user or settings.user_id, source=args.source
    )
    _print_json(report.to_dict())
    return 0 if not report.errors else 1


def cmd_search(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    db = Database(settings.db_path)
    embedder = get_embedder(settings)
    retriever = Retriever(db, embedder, user_id=args.user or settings.user_id)
    hits = retriever.search(args.query, limit=args.limit, source=args.source)
    if not hits:
        print("没有找到相关记录。")
        return 0
    for index, hit in enumerate(hits, start=1):
        title = hit.title or "(无标题)"
        print(f"{index}. [{hit.score:.4f}] {title}  {hit.as_of or ''}")
        print("   " + hit.text[:500].replace("\n", "\n   "))
        print()
    return 0


def cmd_stats(args: argparse.Namespace) -> int:  # noqa: ARG001
    settings = Settings.from_env()
    db = Database(settings.db_path)
    embedder = get_embedder(settings)
    memory = MemoryStore(db, embedder, user_id=settings.user_id)
    counts = {}
    with db.connect() as conn:
        for table in ("conversations", "messages", "qa_pairs", "chunks", "sessions"):
            row = conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} WHERE user_id = ?",
                (settings.user_id,),
            ).fetchone()
            counts[table] = row["c"]
    counts["memories"] = memory.stats()
    counts["embedder"] = embedder.name
    _print_json(counts)
    return 0


def _memory(args: argparse.Namespace):  # noqa: ANN202
    settings = Settings.from_env()
    db = Database(settings.db_path)
    embedder = get_embedder(settings)
    return MemoryStore(
        db,
        embedder,
        user_id=args.user or settings.user_id,
        short_term_ttl_hours=settings.short_term_ttl_hours,
    )


def cmd_memory_add(args: argparse.Namespace) -> int:
    memory = _memory(args)
    memory_id, created = memory.add_long_term(
        args.content,
        kind=args.kind,
        importance=args.importance,
        source_ref=args.source_ref,
    )
    _print_json({"memory_id": memory_id, "created": created})
    return 0


def cmd_memory_recall(args: argparse.Namespace) -> int:
    memory = _memory(args)
    hits = memory.recall(args.query, top_k=args.limit)
    _print_json({"count": len(hits), "hits": [hit.__dict__ for hit in hits]})
    return 0


def cmd_memory_decay(args: argparse.Namespace) -> int:
    memory = _memory(args)
    _print_json(memory.decay())
    return 0


def cmd_session_create(args: argparse.Namespace) -> int:
    memory = _memory(args)
    _print_json({"session_id": memory.create_session(client=args.client)})
    return 0


def cmd_consolidate(args: argparse.Namespace) -> int:
    memory = _memory(args)
    _print_json(memory.consolidate_session(args.session_id))
    return 0


def _cache(args: argparse.Namespace) -> AnswerCache:
    settings = Settings.from_env()
    db = Database(settings.db_path)
    embedder = get_embedder(settings)
    return AnswerCache(db, embedder, user_id=args.user or settings.user_id)


def cmd_cache_build(args: argparse.Namespace) -> int:
    cache = _cache(args)

    def progress(done: int, total: int) -> None:
        print(f"已处理 {done}/{total}", file=sys.stderr)

    _print_json(cache.build_from_qa_pairs(progress=progress))
    return 0


def cmd_cache_stats(args: argparse.Namespace) -> int:
    _print_json(_cache(args).stats())
    return 0


def cmd_cache_lookup(args: argparse.Namespace) -> int:
    result = _cache(args).lookup(args.query)
    data = result.to_dict()
    if result.entry is not None:
        data["question"] = result.entry.question
        data["answer_preview"] = result.entry.answer[:300]
    _print_json(data)
    return 0


def cmd_cache_list(args: argparse.Namespace) -> int:
    entries = _cache(args).list_entries(status=args.status, limit=args.limit)
    _print_json({"count": len(entries), "entries": entries})
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:  # noqa: ARG001
    from .mcp_server import run

    run(Settings.from_env())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="diarag", description="个人 AI 对话记忆库")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="启动 Web 服务")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=cmd_serve)

    imp = sub.add_parser("import", help="导入 ChatGPT 导出（zip 或 conversations.json）")
    imp.add_argument("paths", nargs="+")
    imp.add_argument("--user")
    imp.add_argument("--source", default="auto", help="chatgpt / grok / auto")
    imp.set_defaults(func=cmd_import)

    search = sub.add_parser("search", help="检索历史对话")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--source")
    search.add_argument("--user")
    search.set_defaults(func=cmd_search)

    stats = sub.add_parser("stats", help="统计")
    stats.set_defaults(func=cmd_stats)

    mem = sub.add_parser("memory", help="长期记忆操作")
    mem_sub = mem.add_subparsers(dest="memory_command", required=True)

    mem_add = mem_sub.add_parser("add")
    mem_add.add_argument("content")
    mem_add.add_argument("--kind", default="note")
    mem_add.add_argument("--importance", type=float, default=0.5)
    mem_add.add_argument("--source-ref")
    mem_add.add_argument("--user")
    mem_add.set_defaults(func=cmd_memory_add)

    mem_recall = mem_sub.add_parser("recall")
    mem_recall.add_argument("query")
    mem_recall.add_argument("--limit", type=int, default=5)
    mem_recall.add_argument("--user")
    mem_recall.set_defaults(func=cmd_memory_recall)

    mem_decay = mem_sub.add_parser("decay", help="执行遗忘")
    mem_decay.add_argument("--user")
    mem_decay.set_defaults(func=cmd_memory_decay)

    session = sub.add_parser("session", help="短期记忆会话")
    session_sub = session.add_subparsers(dest="session_command", required=True)
    session_create = session_sub.add_parser("create")
    session_create.add_argument("--client")
    session_create.add_argument("--user")
    session_create.set_defaults(func=cmd_session_create)

    consolidate = sub.add_parser("consolidate", help="把会话整合为长期记忆")
    consolidate.add_argument("session_id")
    consolidate.add_argument("--user")
    consolidate.set_defaults(func=cmd_consolidate)

    cache = sub.add_parser("cache", help="答案缓存")
    cache_sub = cache.add_subparsers(dest="cache_command", required=True)

    cache_build = cache_sub.add_parser("build", help="从已有问答回填缓存（幂等）")
    cache_build.add_argument("--user")
    cache_build.set_defaults(func=cmd_cache_build)

    cache_stats = cache_sub.add_parser("stats")
    cache_stats.add_argument("--user")
    cache_stats.set_defaults(func=cmd_cache_stats)

    cache_lookup = cache_sub.add_parser("lookup")
    cache_lookup.add_argument("query")
    cache_lookup.add_argument("--user")
    cache_lookup.set_defaults(func=cmd_cache_lookup)

    cache_list = cache_sub.add_parser("list")
    cache_list.add_argument("--status")
    cache_list.add_argument("--limit", type=int, default=50)
    cache_list.add_argument("--user")
    cache_list.set_defaults(func=cmd_cache_list)

    mcp = sub.add_parser(
        "mcp", help="启动 MCP server（stdio，供 Claude Code / Cursor 等客户端调用）"
    )
    mcp.set_defaults(func=cmd_mcp)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
