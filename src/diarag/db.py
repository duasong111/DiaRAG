"""SQLite schema、连接管理和索引版本号。"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id              TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL DEFAULT 'local',
    source          TEXT NOT NULL,
    source_conv_id  TEXT NOT NULL,
    title           TEXT,
    model           TEXT,
    created_at      TEXT,
    updated_at      TEXT,
    imported_at     TEXT NOT NULL,
    content_hash    TEXT,
    metadata_json   TEXT,
    UNIQUE (user_id, source, source_conv_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT NOT NULL DEFAULT 'local',
    source_msg_id   TEXT,
    parent_id       TEXT,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    created_at      TEXT,
    model           TEXT,
    on_active_path  INTEGER NOT NULL DEFAULT 1,
    content_hash    TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);

CREATE TABLE IF NOT EXISTS qa_pairs (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id         TEXT NOT NULL DEFAULT 'local',
    question_msg_id TEXT,
    answer_msg_id   TEXT,
    question        TEXT NOT NULL,
    answer          TEXT NOT NULL,
    as_of           TEXT,
    created_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_qa_conv ON qa_pairs(conversation_id);

CREATE TABLE IF NOT EXISTS chunks (
    id              TEXT PRIMARY KEY,
    qa_pair_id      TEXT NOT NULL REFERENCES qa_pairs(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL,
    user_id         TEXT NOT NULL DEFAULT 'local',
    ordinal         INTEGER NOT NULL,
    text            TEXT NOT NULL,
    embedding       BLOB,
    embedding_dim   INTEGER,
    embedding_model TEXT,
    char_count      INTEGER,
    created_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_chunks_user ON chunks(user_id);
CREATE INDEX IF NOT EXISTS idx_chunks_conv ON chunks(conversation_id);

-- trigram 分词对中文子串检索友好（SQLite >= 3.34）
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    text,
    tokenize = 'trigram'
);

CREATE TABLE IF NOT EXISTS sessions (
    id             TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL DEFAULT 'local',
    client         TEXT,
    created_at     TEXT NOT NULL,
    last_active_at TEXT NOT NULL,
    metadata_json  TEXT
);

CREATE TABLE IF NOT EXISTS session_turns (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON session_turns(session_id, created_at);

CREATE TABLE IF NOT EXISTS memories (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL DEFAULT 'local',
    scope            TEXT NOT NULL DEFAULT 'long_term',
    kind             TEXT NOT NULL DEFAULT 'note',
    content          TEXT NOT NULL,
    content_hash     TEXT,
    embedding        BLOB,
    embedding_dim    INTEGER,
    embedding_model  TEXT,
    importance       REAL NOT NULL DEFAULT 0.5,
    strength         REAL NOT NULL DEFAULT 1.0,
    access_count     INTEGER NOT NULL DEFAULT 0,
    last_accessed_at TEXT,
    created_at       TEXT NOT NULL,
    expires_at       TEXT,
    source_ref       TEXT,
    session_id       TEXT,
    status           TEXT NOT NULL DEFAULT 'active',
    subject          TEXT,
    value            TEXT,
    confidence       REAL NOT NULL DEFAULT 0.5,
    superseded_by    TEXT,
    merged_from      TEXT,
    updated_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_mem_user ON memories(user_id, scope, status);

CREATE TABLE IF NOT EXISTS import_jobs (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL DEFAULT 'local',
    filename    TEXT,
    source      TEXT,
    status      TEXT NOT NULL,
    message     TEXT,
    report_json TEXT,
    created_at  TEXT NOT NULL,
    finished_at TEXT
);

-- 答案缓存：同一问题（含近义问题）直接命中，免掉一次 LLM 调用
CREATE TABLE IF NOT EXISTS answer_cache (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL DEFAULT 'local',
    canonical_question TEXT NOT NULL,
    question_hash    TEXT NOT NULL,
    question_embedding BLOB,
    embedding_dim    INTEGER,
    embedding_model  TEXT,
    answer           TEXT NOT NULL,
    answer_hash      TEXT,
    source_kind      TEXT NOT NULL DEFAULT 'imported',  -- imported | chat
    source_ref       TEXT,
    sources_json     TEXT,
    status           TEXT NOT NULL DEFAULT 'candidate', -- active | candidate | stale | rejected
    confidence       REAL NOT NULL DEFAULT 0.5,
    hit_count        INTEGER NOT NULL DEFAULT 0,
    positive_feedback INTEGER NOT NULL DEFAULT 0,
    negative_feedback INTEGER NOT NULL DEFAULT 0,
    as_of            TEXT,
    last_hit_at      TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    UNIQUE (user_id, question_hash)
);
CREATE INDEX IF NOT EXISTS idx_cache_user_status ON answer_cache(user_id, status);
"""


# 记忆引擎新增的列：老库用 ALTER TABLE 补齐，避免要求用户重建数据库。
_MEMORY_MIGRATIONS = {
    "subject": "TEXT",
    "value": "TEXT",
    "confidence": "REAL NOT NULL DEFAULT 0.5",
    "superseded_by": "TEXT",
    "merged_from": "TEXT",
    "updated_at": "TEXT",
}


def _migrate(conn: sqlite3.Connection) -> None:
    """向后兼容的轻量迁移：只加列/索引，不删改已有数据。"""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(memories)")}
    for name, decl in _MEMORY_MIGRATIONS.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE memories ADD COLUMN {name} {decl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_subject ON memories(user_id, subject)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mem_source ON memories(user_id, source_ref)")
    # 记录哪些消息已经跑过记忆提取，避免每次导入重复扫描
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memory_seen ("
        "  user_id    TEXT NOT NULL DEFAULT 'local', "
        "  source_ref TEXT NOT NULL, "
        "  created_at TEXT NOT NULL, "
        "  PRIMARY KEY (user_id, source_ref)"
        ")"
    )


class Database:
    """轻量封装：每次操作独立连接（WAL），对 FastAPI 多线程友好。"""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._memory_conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()
        if self.path == ":memory:":
            conn = sqlite3.connect(self.path, check_same_thread=False)
            self._configure(conn)
            conn.executescript(SCHEMA)
            _migrate(conn)
            conn.commit()
            self._memory_conn = conn
        else:
            p = Path(self.path)
            p.parent.mkdir(parents=True, exist_ok=True)
            with self.connect() as conn:
                conn.executescript(SCHEMA)
                _migrate(conn)

    @staticmethod
    def _configure(conn: sqlite3.Connection) -> None:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self._memory_conn is not None:
            with self._lock:
                try:
                    yield self._memory_conn
                    self._memory_conn.commit()
                except BaseException:
                    self._memory_conn.rollback()
                    raise
            return

        conn = sqlite3.connect(self.path, timeout=30)
        try:
            self._configure(conn)
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _bump_version(conn: sqlite3.Connection, key: str) -> None:
    current = get_meta(conn, key, "0") or "0"
    try:
        version = int(current) + 1
    except ValueError:
        version = 1
    set_meta(conn, key, str(version))


def bump_chunks_version(conn: sqlite3.Connection) -> None:
    """让检索层知道索引变了，需要重载内存中的向量矩阵。"""
    _bump_version(conn, "chunks_version")


def bump_cache_version(conn: sqlite3.Connection) -> None:
    """让答案缓存层重载缓存问题的向量矩阵。"""
    _bump_version(conn, "cache_version")
