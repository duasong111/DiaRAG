"""FastAPI 应用：页面、导入、问答、记忆、缓存和 LLM 配置。"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import __version__
from ..cache import AnswerCache
from ..chat import RAGChat
from ..config import Settings, find_static_dir
from ..db import Database
from ..demo import DailyCounter, SlidingWindowLimiter
from ..embedder import get_embedder
from ..ingest.importer import Importer
from ..llm import ChatLLM, LLMError
from ..llm_config import (
    PROVIDERS,
    LLMConfig,
    LLMConfigStore,
    build_chat_llm,
    infer_provider,
    merge_config,
    validate_config,
)
from ..memory import MemoryStore
from ..memory_engine import MemoryEngine
from ..retrieve import Retriever

# 源码在仓库 index/，wheel 安装在 site-packages/index
STATIC_DIR = find_static_dir()
ALLOWED_SUFFIXES = {".zip", ".json"}

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _ensure_not_demo(settings: Settings) -> None:
    if settings.demo_mode:
        raise HTTPException(
            status_code=403,
            detail="体验版不会在服务器保存 API Key；页面会把设置保存在你的浏览器里。",
        )


# ---------------------------------------------------------------- schemas


class SessionCreate(BaseModel):
    client: str | None = None
    metadata: dict | None = None


class TurnCreate(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1)
    kind: str = "note"
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    source_ref: str | None = None
    scope: Literal["long_term", "short_term"] = "long_term"
    ttl_hours: float | None = Field(default=None, gt=0)


class MemoryEngineRun(BaseModel):
    source: Literal["imported", "session", "all"] = "imported"
    session_id: str | None = None
    use_llm: bool = False
    limit: int = Field(default=200, ge=1, le=2000)
    actions: list[Literal["extract", "conflicts", "dedupe", "consolidate"]] | None = None
    reprocess: bool = False


class LLMOverride(BaseModel):
    """单次请求携带的模型设置（体验版用户自带 key），服务端不保存。"""

    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class ChatRequest(BaseModel):
    question: str = Field(min_length=1)
    session_id: str | None = None
    top_k: int = Field(default=6, ge=1, le=20)
    use_memory: bool = True
    use_cache: bool = True
    llm: LLMOverride | None = None


class CacheFeedback(BaseModel):
    helpful: bool


class LLMConfigPayload(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    timeout_sec: float | None = Field(default=None, gt=0, le=600)
    max_tokens: int | None = Field(default=None, ge=64, le=32000)


# ---------------------------------------------------------------- jobs


def _create_job(db: Database, user_id: str, filename: str | None, source: str) -> str:
    job_id = uuid.uuid4().hex
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO import_jobs "
            "(id, user_id, filename, source, status, message, report_json, created_at) "
            "VALUES (?, ?, ?, ?, 'queued', ?, NULL, ?)",
            (job_id, user_id, filename, source, "排队中…", _now_iso()),
        )
    return job_id


def _update_job(
    db: Database,
    job_id: str,
    *,
    status: str | None = None,
    message: str | None = None,
    report: dict | None = None,
    source: str | None = None,
    finished: bool = False,
) -> None:
    assignments: list[str] = []
    params: list = []
    if status is not None:
        assignments.append("status = ?")
        params.append(status)
    if message is not None:
        assignments.append("message = ?")
        params.append(message)
    if report is not None:
        assignments.append("report_json = ?")
        params.append(json.dumps(report, ensure_ascii=False))
    if source is not None:
        assignments.append("source = ?")
        params.append(source)
    if finished:
        assignments.append("finished_at = ?")
        params.append(_now_iso())
    if not assignments:
        return
    params.append(job_id)
    with db.connect() as conn:
        conn.execute(f"UPDATE import_jobs SET {', '.join(assignments)} WHERE id = ?", params)


def _run_import_job(settings: Settings, job_id: str, path: str, user_id: str, source: str) -> None:
    db = Database(settings.db_path)
    try:
        _update_job(db, job_id, status="running", message="解析导出文件…")
        embedder = get_embedder(settings)
        importer = Importer(
            db,
            embedder,
            user_id=user_id,
            max_json_bytes=settings.max_json_bytes,
        )
        last_update = [0.0]

        def progress(report) -> None:  # noqa: ANN001
            now = time.monotonic()
            if now - last_update[0] >= 1.0:
                last_update[0] = now
                _update_job(
                    db,
                    job_id,
                    status="running",
                    message=(
                        f"已处理 {report.conversations_seen} 个会话，"
                        f"已导入 {report.conversations_imported} 个，"
                        f"{report.chunks} 个片段"
                    ),
                )

        report = importer.import_path(path, user_id=user_id, source=source, progress=progress)
        if settings.memory_engine_auto and report.conversations_imported:
            try:
                engine = MemoryEngine(db, embedder, user_id=user_id)
                engine_stats = engine.run(
                    source="imported",
                    limit=settings.memory_engine_limit,
                )
                report.memories_added = int(engine_stats["extract"]["added"])
            except Exception:  # noqa: BLE001 - 记忆引擎失败不应让导入任务失败
                logger.warning("自动记忆提取失败", exc_info=True)
        message = (
            f"导入完成（{report.source or source}）："
            f"新增 {report.conversations_imported} 个会话，"
            f"跳过 {report.conversations_skipped} 个，"
            f"{report.qa_pairs} 轮问答，{report.chunks} 个片段"
        )
        if report.memories_added:
            message += f"，自动提取 {report.memories_added} 条记忆"
        if report.errors:
            message += f"，{len(report.errors)} 个会话失败"
        _update_job(
            db,
            job_id,
            status="success",
            message=message,
            report=report.to_dict(),
            source=report.source,
            finished=True,
        )
    except Exception as exc:  # noqa: BLE001 - 后台任务必须把错误写回任务记录
        _update_job(db, job_id, status="failed", message=str(exc), finished=True)
    finally:
        Path(path).unlink(missing_ok=True)


# ---------------------------------------------------------------- app


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        settings.model_cache_dir.mkdir(parents=True, exist_ok=True)
        app.state.settings = settings
        app.state.db = Database(settings.db_path)
        app.state.embedder = get_embedder(settings)
        app.state.retriever = Retriever(app.state.db, app.state.embedder, user_id=settings.user_id)
        app.state.memory = MemoryStore(
            app.state.db,
            app.state.embedder,
            user_id=settings.user_id,
            short_term_ttl_hours=settings.short_term_ttl_hours,
        )
        env_config = LLMConfig(
            provider=infer_provider(settings.llm_base_url),
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            api_key=settings.llm_api_key,
            timeout_sec=settings.llm_timeout_sec,
            max_tokens=settings.llm_max_tokens,
        )
        app.state.llm_config_store = LLMConfigStore(
            settings.data_dir / "llm_config.json", fallback=env_config
        )
        app.state.llm = build_chat_llm(
            app.state.llm_config_store.load(), backend=settings.chat_backend
        )
        app.state.cache = AnswerCache(app.state.db, app.state.embedder, user_id=settings.user_id)
        app.state.chat = RAGChat(
            app.state.retriever,
            app.state.memory,
            app.state.llm,
            cache=app.state.cache,
        )
        app.state.memory_engine = MemoryEngine(
            app.state.db,
            app.state.embedder,
            app.state.memory,
            llm=app.state.llm,
            user_id=settings.user_id,
        )
        app.state.demo_chat_limiter = SlidingWindowLimiter(settings.demo_chat_per_hour, 3600)
        app.state.demo_import_limiter = SlidingWindowLimiter(settings.demo_import_per_hour, 3600)
        app.state.demo_llm_daily = DailyCounter(settings.demo_llm_daily_calls)
        yield

    app = FastAPI(title="DiaRAG", version=__version__, lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ------------------------------------------------------------- pages

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/import", include_in_schema=False)
    def import_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "import.html")

    @app.get("/api/health")
    def health(request: Request) -> dict:
        embedder = request.app.state.embedder
        return {
            "status": "ok",
            "embedder": embedder.name,
            "dim": embedder.dim,
            "demo": request.app.state.settings.demo_mode,
        }

    # ------------------------------------------------------------- import

    @app.post("/api/import")
    async def upload_export(
        request: Request,
        file: UploadFile = File(...),
        source: str = Form("auto"),
        user_id: str | None = Form(None),
    ) -> dict:
        state = request.app.state
        settings: Settings = state.settings
        if settings.demo_mode:
            if not state.demo_import_limiter.allow(_client_ip(request)):
                raise HTTPException(
                    status_code=429,
                    detail="体验版导入次数已用完，请稍后再试。",
                )
            with state.db.connect() as conn:
                running = conn.execute(
                    "SELECT COUNT(*) AS c FROM import_jobs WHERE status IN ('queued', 'running')"
                ).fetchone()["c"]
            if running:
                raise HTTPException(
                    status_code=429,
                    detail="已有导入任务在运行，请等它完成后再试。",
                )
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise HTTPException(
                status_code=400, detail="仅支持 .zip 或 .json（ChatGPT / Grok 导出）"
            )

        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        dest = settings.upload_dir / f"{uuid.uuid4().hex}{suffix}"
        total = 0
        try:
            with dest.open("wb") as out:
                while chunk := await file.read(1024 * 1024):
                    total += len(chunk)
                    if total > settings.max_upload_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=f"文件超过上传上限（{settings.max_upload_bytes} bytes）",
                        )
                    out.write(chunk)
        except HTTPException:
            dest.unlink(missing_ok=True)
            raise
        except Exception as exc:  # noqa: BLE001
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail=f"保存上传文件失败: {exc}") from exc

        effective_user = user_id or settings.user_id
        job_id = _create_job(state.db, effective_user, file.filename, source)
        thread = threading.Thread(
            target=_run_import_job,
            args=(settings, job_id, str(dest), effective_user, source),
            daemon=True,
        )
        thread.start()
        return {
            "job_id": job_id,
            "status": "queued",
            "filename": file.filename,
            "bytes": total,
        }

    @app.get("/api/imports/{job_id}")
    def get_job(request: Request, job_id: str) -> dict:
        with request.app.state.db.connect() as conn:
            row = conn.execute(
                "SELECT id, filename, source, status, message, report_json, "
                "       created_at, finished_at FROM import_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        result = dict(row)
        result["report"] = json.loads(row["report_json"]) if row["report_json"] else None
        result.pop("report_json", None)
        return result

    @app.get("/api/imports")
    def list_jobs(request: Request, limit: int = Query(10, ge=1, le=100)) -> dict:
        user_id = request.app.state.settings.user_id
        with request.app.state.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, filename, source, status, message, created_at, finished_at "
                "FROM import_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return {"jobs": [dict(row) for row in rows]}

    # ------------------------------------------------------------- search

    @app.get("/api/search")
    def search(
        request: Request,
        q: str = Query(..., min_length=1),
        limit: int = Query(10, ge=1, le=50),
        source: str | None = Query(None),
    ) -> dict:
        hits = request.app.state.retriever.search(q, limit=limit, source=source)
        return {"query": q, "count": len(hits), "hits": [asdict(hit) for hit in hits]}

    # --------------------------------------------------------------- llm

    @app.get("/api/llm/providers")
    def llm_providers() -> dict:
        return {"providers": PROVIDERS}

    @app.get("/api/llm/config")
    def llm_config_get(request: Request) -> dict:
        return request.app.state.llm_config_store.public()

    @app.post("/api/llm/test")
    def llm_config_test(request: Request, payload: LLMConfigPayload) -> dict:
        store: LLMConfigStore = request.app.state.llm_config_store
        try:
            config = merge_config(store.load(), **payload.model_dump())
            validate_config(config)
            result = build_chat_llm(config).test_connection()
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        result["config"] = store.public(config)
        if request.app.state.settings.demo_mode:
            # 体验版只做连通性测试，不保存；key 由浏览器自己保管。
            result["persisted"] = False
        return result

    @app.post("/api/llm/config")
    def llm_config_save(request: Request, payload: LLMConfigPayload) -> dict:
        state = request.app.state
        _ensure_not_demo(state.settings)
        store: LLMConfigStore = state.llm_config_store
        try:
            config = merge_config(store.load(), **payload.model_dump())
            saved = store.save(config)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        llm = build_chat_llm(saved, backend=state.settings.chat_backend)
        state.llm = llm
        state.chat.llm = llm
        return store.public(saved)

    # --------------------------------------------------------------- chat

    @app.get("/api/chat/config")
    def chat_config(request: Request) -> dict:
        llm: ChatLLM = request.app.state.llm
        public = request.app.state.llm_config_store.public()
        return {
            "configured": llm.configured,
            "provider": public["provider"],
            "provider_name": public["provider_name"],
            "model": llm.model,
            "base_url": llm.base_url,
            "source": public["source"],
            "api_key_set": public["api_key_set"],
            "demo": request.app.state.settings.demo_mode,
        }

    @app.post("/api/chat")
    def chat(request: Request, payload: ChatRequest) -> dict:
        state = request.app.state
        if state.settings.demo_mode:
            if not state.demo_chat_limiter.allow(_client_ip(request)):
                raise HTTPException(
                    status_code=429,
                    detail="体验版每小时提问次数已用完，请稍后再试。",
                )
            if not state.demo_llm_daily.allow():
                raise HTTPException(
                    status_code=429,
                    detail="今日体验额度已用完，请明天再来。",
                )
        # 体验版允许用户带自己的模型设置；只用于本次请求，不写入服务器。
        llm: ChatLLM = state.chat.llm
        override = payload.llm
        if override is not None and (override.api_key or override.base_url or override.model):
            try:
                config = merge_config(state.llm_config_store.load(), **override.model_dump())
                validate_config(config)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            llm = build_chat_llm(config, backend=state.settings.chat_backend)
        try:
            result = state.chat.answer(
                payload.question,
                session_id=payload.session_id,
                top_k=payload.top_k,
                use_memory=payload.use_memory,
                use_cache=payload.use_cache,
                llm=llm,
            )
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # 本地使用：每轮问答后自动提取一次记忆；公开 demo 不写额外记忆。
        if state.settings.memory_engine_auto and not state.settings.demo_mode:
            session_id = result.get("session_id")
            if session_id:
                try:
                    state.memory_engine.extract(source="session", session_id=session_id, limit=10)
                except Exception:  # noqa: BLE001 - 记忆提取失败不影响回答
                    logger.warning("会话记忆提取失败", exc_info=True)
        return result

    # -------------------------------------------------------------- cache

    @app.get("/api/cache/stats")
    def cache_stats(request: Request) -> dict:
        return request.app.state.cache.stats()

    @app.post("/api/cache/build")
    def cache_build(request: Request) -> dict:
        if request.app.state.settings.demo_mode:
            raise HTTPException(status_code=403, detail="演示模式不允许手动构建缓存。")
        return request.app.state.cache.build_from_qa_pairs()

    @app.get("/api/cache")
    def cache_list(
        request: Request,
        status: str | None = Query(None),
        limit: int = Query(100, ge=1, le=500),
    ) -> dict:
        entries = request.app.state.cache.list_entries(status=status, limit=limit)
        return {"count": len(entries), "entries": entries}

    @app.get("/api/cache/lookup")
    def cache_lookup(request: Request, q: str = Query(..., min_length=1)) -> dict:
        result = request.app.state.cache.lookup(q)
        data = result.to_dict()
        if result.entry is not None:
            data["question"] = result.entry.question
            data["answer_preview"] = result.entry.answer[:300]
        return data

    @app.post("/api/cache/{cache_id}/feedback")
    def cache_feedback(request: Request, cache_id: str, payload: CacheFeedback) -> dict:
        result = request.app.state.cache.feedback(cache_id, payload.helpful)
        if result is None:
            raise HTTPException(status_code=404, detail="缓存条目不存在")
        return result

    # ----------------------------------------------------------- sessions

    @app.get("/api/sessions")
    def list_sessions(request: Request, limit: int = Query(50, ge=1, le=200)) -> dict:
        sessions = request.app.state.memory.list_sessions(limit=limit)
        return {"count": len(sessions), "sessions": sessions}

    @app.post("/api/sessions")
    def create_session(request: Request, payload: SessionCreate) -> dict:
        session_id = request.app.state.memory.create_session(
            client=payload.client, metadata=payload.metadata
        )
        return {"session_id": session_id}

    @app.post("/api/sessions/{session_id}/turns")
    def append_turn(request: Request, session_id: str, payload: TurnCreate) -> dict:
        try:
            return request.app.state.memory.append_turn(session_id, payload.role, payload.content)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="会话不存在") from exc

    @app.get("/api/sessions/{session_id}/turns")
    def get_turns(
        request: Request,
        session_id: str,
        limit: int = Query(50, ge=1, le=200),
        include_expired: bool = Query(False),
    ) -> dict:
        memory = request.app.state.memory
        turns = (
            memory.get_turns(session_id, limit=limit)
            if include_expired
            else memory.get_short_term(session_id, limit=limit)
        )
        return {"session_id": session_id, "count": len(turns), "turns": turns}

    @app.post("/api/sessions/{session_id}/consolidate")
    def consolidate(request: Request, session_id: str) -> dict:
        return request.app.state.memory.consolidate_session(session_id)

    @app.post("/api/sessions/prune")
    def prune_sessions(request: Request) -> dict:
        return request.app.state.memory.prune_short_term()

    # ----------------------------------------------------------- memories

    @app.post("/api/memories")
    def add_memory(request: Request, payload: MemoryCreate) -> dict:
        memory_id, created = request.app.state.memory.add_long_term(
            payload.content,
            kind=payload.kind,
            importance=payload.importance,
            source_ref=payload.source_ref,
            scope=payload.scope,
            ttl_hours=payload.ttl_hours,
        )
        return {"memory_id": memory_id, "created": created}

    @app.get("/api/memories/recall")
    def recall_memory(
        request: Request,
        q: str = Query(..., min_length=1),
        limit: int = Query(5, ge=1, le=50),
    ) -> dict:
        hits = request.app.state.memory.recall(q, top_k=limit)
        return {"query": q, "count": len(hits), "hits": [asdict(hit) for hit in hits]}

    @app.get("/api/memories")
    def list_memories(
        request: Request,
        status: str = Query("active"),
        kind: str | None = Query(None),
        limit: int = Query(100, ge=1, le=500),
    ) -> dict:
        memories = request.app.state.memory.list_memories(status=status, kind=kind, limit=limit)
        return {"count": len(memories), "memories": memories}

    @app.post("/api/memories/{memory_id}/reinforce")
    def reinforce_memory(request: Request, memory_id: str) -> dict:
        ok = request.app.state.memory.reinforce(memory_id)
        if not ok:
            raise HTTPException(status_code=404, detail="记忆不存在")
        return {"memory_id": memory_id, "reinforced": True}

    @app.post("/api/memories/decay")
    def decay_memories(request: Request) -> dict:
        return request.app.state.memory.decay()

    @app.post("/api/memories/engine/run")
    def run_memory_engine(request: Request, payload: MemoryEngineRun) -> dict:
        """手动触发记忆引擎：提取 → 冲突消解 → 去重 → 整合。

        `use_llm=true` 时，如果服务端没有配置模型（体验版）会自动退回规则提取。
        """
        try:
            return request.app.state.memory_engine.run(
                source=payload.source,
                session_id=payload.session_id,
                use_llm=payload.use_llm,
                limit=payload.limit,
                actions=payload.actions,
                reprocess=payload.reprocess,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # -------------------------------------------------------------- stats

    @app.get("/api/stats")
    def stats(request: Request) -> dict:
        db: Database = request.app.state.db
        user_id = request.app.state.settings.user_id
        counts: dict = {}
        with db.connect() as conn:
            for table in ("conversations", "messages", "qa_pairs", "chunks", "sessions"):
                row = conn.execute(
                    f"SELECT COUNT(*) AS c FROM {table} WHERE user_id = ?", (user_id,)
                ).fetchone()
                counts[table] = row["c"]
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM session_turns t "
                "JOIN sessions s ON s.id = t.session_id WHERE s.user_id = ?",
                (user_id,),
            ).fetchone()
            counts["session_turns"] = row["c"]
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM import_jobs WHERE user_id = ?", (user_id,)
            ).fetchone()
            counts["import_jobs"] = row["c"]
        counts["memories"] = request.app.state.memory.stats()
        counts["cache"] = request.app.state.cache.stats()
        return {
            "counts": counts,
            "embedder": request.app.state.embedder.name,
            "demo": request.app.state.settings.demo_mode,
        }

    return app


app = create_app()
