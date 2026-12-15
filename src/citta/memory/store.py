"""Embedded SQLite memory store with FTS5, sqlite-vec/NumPy hybrid RRF, and Markdown/JSON export."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from citta.memory.embeddings import EMBEDDING_DIM, EmbeddingEngine, pack_vector, unpack_vector
from citta.memory.german_fts import normalize_german, sanitize_fts5_query

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class CittaStore:
    """Zero-config default local memory store for a Citta Node.

    Combines SQLite WAL, FTS5 full-text search, German umlaut-folded FTS,
    384-dim semantic vector search (`sqlite-vec` when available with transparent
    NumPy cosine fallback), temporal validity (`invalid_at_utc`), and 4-way RRF.
    """

    def __init__(
        self,
        db_path: Path | str,
        *,
        embedder: EmbeddingEngine | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder or EmbeddingEngine()
        self._lock = threading.Lock()
        self.sqlite_vec_enabled = False
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        self._try_load_sqlite_vec(conn)
        return conn

    def _try_load_sqlite_vec(self, conn: sqlite3.Connection) -> None:
        try:
            import sqlite_vec

            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            self.sqlite_vec_enabled = True
        except Exception as exc:
            # Graceful fallback to NumPy cosine scoring over stored BLOB vectors
            logger.debug("sqlite-vec extension unavailable (%s); using NumPy fallback", exc)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS episodes (
                    id TEXT PRIMARY KEY,
                    created_at_utc TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    ended_at REAL NOT NULL,
                    source TEXT NOT NULL DEFAULT 'omi_ble',
                    language TEXT NOT NULL DEFAULT 'en',
                    transcript TEXT NOT NULL,
                    english_reading TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    speakers_json TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    episode_id TEXT,
                    created_at_utc TEXT NOT NULL,
                    content TEXT NOT NULL,
                    normalized_de TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'fact',
                    speaker TEXT NOT NULL DEFAULT 'Owner',
                    confidence REAL NOT NULL DEFAULT 1.0,
                    invalid_at_utc TEXT,
                    embedding BLOB NOT NULL,
                    FOREIGN KEY(episode_id) REFERENCES episodes(id) ON DELETE SET NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    memory_id UNINDEXED,
                    content,
                    normalized_de,
                    tokenize='unicode61'
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                    episode_id UNINDEXED,
                    transcript,
                    english_reading,
                    summary,
                    tokenize='unicode61'
                );

                CREATE TABLE IF NOT EXISTS todos (
                    id TEXT PRIMARY KEY,
                    episode_id TEXT,
                    title TEXT NOT NULL,
                    owner_name TEXT NOT NULL DEFAULT 'Owner',
                    due_hint TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'open',
                    source_quote TEXT NOT NULL DEFAULT '',
                    created_at_utc TEXT NOT NULL,
                    completed_at_utc TEXT,
                    FOREIGN KEY(episode_id) REFERENCES episodes(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS waiting_on (
                    id TEXT PRIMARY KEY,
                    episode_id TEXT,
                    person TEXT NOT NULL,
                    item TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    source_quote TEXT NOT NULL DEFAULT '',
                    created_at_utc TEXT NOT NULL,
                    resolved_at_utc TEXT,
                    FOREIGN KEY(episode_id) REFERENCES episodes(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS voiceprints (
                    speaker_name TEXT PRIMARY KEY,
                    embedding BLOB NOT NULL,
                    sample_seconds REAL NOT NULL,
                    updated_at_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ring_batches (
                    ring_id INTEGER NOT NULL,
                    start_seq INTEGER NOT NULL,
                    end_seq INTEGER NOT NULL,
                    device_id TEXT NOT NULL DEFAULT '',
                    episode_id TEXT,
                    frame_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'processing',
                    created_at_utc TEXT NOT NULL,
                    PRIMARY KEY (ring_id, start_seq, end_seq),
                    FOREIGN KEY(episode_id) REFERENCES episodes(id) ON DELETE SET NULL
                );
                """
            )
            if self.sqlite_vec_enabled:
                try:
                    conn.execute(
                        f"""
                        CREATE VIRTUAL TABLE IF NOT EXISTS memories_vec USING vec0(
                            memory_id TEXT PRIMARY KEY,
                            embedding float[{EMBEDDING_DIM}]
                        )
                        """
                    )
                except sqlite3.OperationalError:
                    self.sqlite_vec_enabled = False

    # ------------------------------------------------------------------
    # Episodes
    # ------------------------------------------------------------------
    def add_episode(
        self,
        *,
        transcript: str,
        summary: str = "",
        english_reading: str = "",
        language: str = "en",
        source: str = "omi_ble",
        speakers: list[str] | None = None,
        started_at: float | None = None,
        ended_at: float | None = None,
        metadata: dict[str, Any] | None = None,
        episode_id: str | None = None,
    ) -> dict[str, Any]:
        eid = episode_id or f"ep_{uuid.uuid4().hex[:12]}"
        now = time.time()
        created = _utc_now_iso()
        s_at = started_at if started_at is not None else now
        e_at = ended_at if ended_at is not None else now
        speakers_list = speakers or []
        meta = metadata or {}

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO episodes (
                    id, created_at_utc, started_at, ended_at, source, language,
                    transcript, english_reading, summary, speakers_json, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    created,
                    s_at,
                    e_at,
                    source,
                    language,
                    transcript,
                    english_reading,
                    summary,
                    json.dumps(speakers_list),
                    json.dumps(meta),
                ),
            )
            conn.execute(
                "INSERT INTO episodes_fts (episode_id, transcript, english_reading, summary) VALUES (?, ?, ?, ?)",
                (eid, transcript, english_reading, summary),
            )
        return {
            "id": eid,
            "created_at_utc": created,
            "started_at": s_at,
            "ended_at": e_at,
            "source": source,
            "language": language,
            "transcript": transcript,
            "english_reading": english_reading,
            "summary": summary,
            "speakers": speakers_list,
            "metadata": meta,
        }

    def list_episodes(self, *, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM episodes ORDER BY started_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "created_at_utc": r["created_at_utc"],
                "started_at": r["started_at"],
                "ended_at": r["ended_at"],
                "source": r["source"],
                "language": r["language"],
                "transcript": r["transcript"],
                "english_reading": r["english_reading"],
                "summary": r["summary"],
                "speakers": json.loads(r["speakers_json"]),
                "metadata": json.loads(r["metadata_json"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Memories & Hybrid 4-Way RRF Search
    # ------------------------------------------------------------------
    def add_memory_with_embedding(
        self,
        *,
        content: str,
        category: str = "fact",
        speaker: str = "Owner",
        episode_id: str | None = None,
        confidence: float = 1.0,
        memory_id: str | None = None,
    ) -> tuple[dict[str, Any], list[float]]:
        """Persist a memory and return `(memory_dict, embedding_floats)` using a single embedding pass."""
        clean = (content or "").strip()
        if not clean:
            raise ValueError("Memory content cannot be empty.")
        mid = memory_id or f"mem_{uuid.uuid4().hex[:12]}"
        created = _utc_now_iso()
        norm_de = normalize_german(clean)
        vec = self.embedder.embed(clean, is_query=False)
        blob = pack_vector(vec)

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (
                    id, episode_id, created_at_utc, content, normalized_de,
                    category, speaker, confidence, invalid_at_utc, embedding
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (mid, episode_id, created, clean, norm_de, category, speaker, confidence, blob),
            )
            conn.execute(
                "INSERT INTO memories_fts (memory_id, content, normalized_de) VALUES (?, ?, ?)",
                (mid, clean, norm_de),
            )
            if self.sqlite_vec_enabled:
                try:
                    conn.execute(
                        "INSERT OR REPLACE INTO memories_vec (memory_id, embedding) VALUES (?, ?)",
                        (mid, blob),
                    )
                except sqlite3.OperationalError:
                    pass
        mem = {
            "id": mid,
            "episode_id": episode_id,
            "created_at_utc": created,
            "content": clean,
            "category": category,
            "speaker": speaker,
            "confidence": confidence,
            "invalid_at_utc": None,
        }
        return mem, [float(x) for x in vec]

    def add_memory(
        self,
        *,
        content: str,
        category: str = "fact",
        speaker: str = "Owner",
        episode_id: str | None = None,
        confidence: float = 1.0,
        memory_id: str | None = None,
    ) -> dict[str, Any]:
        mem, _ = self.add_memory_with_embedding(
            content=content,
            category=category,
            speaker=speaker,
            episode_id=episode_id,
            confidence=confidence,
            memory_id=memory_id,
        )
        return mem

    def invalidate_memory(self, memory_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE memories SET invalid_at_utc = ? WHERE id = ? AND invalid_at_utc IS NULL",
                (_utc_now_iso(), memory_id),
            )
            return cur.rowcount > 0

    def list_memories(self, *, limit: int = 50, include_invalid: bool = False) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        where = "" if include_invalid else "WHERE invalid_at_utc IS NULL"
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, episode_id, created_at_utc, content, category, speaker, confidence, invalid_at_utc
                FROM memories {where}
                ORDER BY created_at_utc DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def search_memories(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Hybrid 4-way RRF search: FTS5 + German-folded FTS + Semantic Vector + Recency."""
        limit = max(1, min(limit, 50))
        q = (query or "").strip()
        if not q:
            return self.list_memories(limit=limit)

        scores: dict[str, float] = {}
        k_rrf = 60.0

        def add_rank(ids: list[str], weight: float = 1.0) -> None:
            for rank, mid in enumerate(ids, start=1):
                scores[mid] = scores.get(mid, 0.0) + weight / (k_rrf + rank)

        safe_fts = sanitize_fts5_query(q)
        safe_de = sanitize_fts5_query(normalize_german(q))
        q_vec = self.embedder.embed(q, is_query=True)

        with self._connect() as conn:
            # 1. Exact/Unicode FTS5
            if safe_fts:
                rows = conn.execute(
                    """
                    SELECT f.memory_id
                    FROM memories_fts f
                    JOIN memories m ON m.id = f.memory_id
                    WHERE memories_fts MATCH ? AND m.invalid_at_utc IS NULL
                    ORDER BY bm25(memories_fts)
                    LIMIT 30
                    """,
                    (safe_fts,),
                ).fetchall()
                add_rank([r["memory_id"] for r in rows], weight=1.2)

            # 2. German-folded FTS5
            if safe_de and safe_de != safe_fts:
                rows_de = conn.execute(
                    """
                    SELECT f.memory_id
                    FROM memories_fts f
                    JOIN memories m ON m.id = f.memory_id
                    WHERE memories_fts MATCH ? AND m.invalid_at_utc IS NULL
                    ORDER BY bm25(memories_fts)
                    LIMIT 30
                    """,
                    (safe_de,),
                ).fetchall()
                add_rank([r["memory_id"] for r in rows_de], weight=1.0)

            # 3. Semantic Vector Search (sqlite-vec fast path or NumPy cosine fallback)
            vec_ids: list[str] = []
            if self.sqlite_vec_enabled:
                try:
                    vrows = conn.execute(
                        """
                        SELECT v.memory_id, distance
                        FROM memories_vec v
                        JOIN memories m ON m.id = v.memory_id
                        WHERE v.embedding MATCH ? AND k = 30 AND m.invalid_at_utc IS NULL
                        ORDER BY distance
                        """,
                        (pack_vector(q_vec),),
                    ).fetchall()
                    vec_ids = [r["memory_id"] for r in vrows]
                except sqlite3.OperationalError:
                    vec_ids = []

            if not vec_ids:
                all_rows = conn.execute(
                    "SELECT id, embedding FROM memories WHERE invalid_at_utc IS NULL ORDER BY created_at_utc DESC LIMIT 1000"
                ).fetchall()
                scored_vecs: list[tuple[float, str]] = []
                for r in all_rows:
                    emb = unpack_vector(r["embedding"])
                    sim = float(np.dot(q_vec, emb))
                    if sim > 0.05:
                        scored_vecs.append((sim, r["id"]))
                scored_vecs.sort(key=lambda item: item[0], reverse=True)
                vec_ids = [mid for _, mid in scored_vecs[:30]]

            add_rank(vec_ids, weight=1.1)

            # 4. Recency boost among matched candidates
            if scores:
                placeholders = ",".join("?" for _ in scores)
                rec_rows = conn.execute(
                    f"""
                    SELECT id, episode_id, created_at_utc, content, category, speaker, confidence
                    FROM memories
                    WHERE id IN ({placeholders}) AND invalid_at_utc IS NULL
                    ORDER BY created_at_utc DESC
                    """,
                    tuple(scores.keys()),
                ).fetchall()
                add_rank([r["id"] for r in rec_rows], weight=0.35)
                by_id = {r["id"]: dict(r) for r in rec_rows}
                ranked = sorted(by_id.values(), key=lambda item: scores.get(item["id"], 0.0), reverse=True)
                for item in ranked:
                    item["score"] = round(scores.get(item["id"], 0.0), 5)
                return ranked[:limit]
        return []

    # ------------------------------------------------------------------
    # Action Items (Todos & Waiting-On)
    # ------------------------------------------------------------------
    def add_todo(
        self,
        *,
        title: str,
        owner_name: str = "Owner",
        due_hint: str = "",
        source_quote: str = "",
        episode_id: str | None = None,
        status: str = "open",
    ) -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean:
            raise ValueError("Todo title cannot be empty.")
        tid = f"td_{uuid.uuid4().hex[:12]}"
        created = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO todos (id, episode_id, title, owner_name, due_hint, status, source_quote, created_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tid, episode_id, clean, owner_name, due_hint, status, source_quote, created),
            )
        return {
            "id": tid,
            "episode_id": episode_id,
            "title": clean,
            "owner_name": owner_name,
            "due_hint": due_hint,
            "status": status,
            "source_quote": source_quote,
            "created_at_utc": created,
            "completed_at_utc": None,
        }

    def list_todos(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM todos WHERE status = ? ORDER BY created_at_utc DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM todos ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, created_at_utc DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_todo_status(self, todo_id: str, status: str) -> bool:
        if status not in ("open", "done", "dismissed"):
            raise ValueError("Invalid todo status.")
        completed = _utc_now_iso() if status == "done" else None
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE todos SET status = ?, completed_at_utc = ? WHERE id = ?",
                (status, completed, todo_id),
            )
            return cur.rowcount > 0

    def get_task_feedback_examples(self, *, limit: int = 8) -> tuple[list[str], list[str]]:
        """Return recent `(accepted_done_titles, rejected_dismissed_titles)` for few-shot extraction steering."""
        cap = max(1, min(int(limit), 20))
        with self._connect() as conn:
            done_rows = conn.execute(
                "SELECT title FROM todos WHERE status = 'done' ORDER BY COALESCE(completed_at_utc, created_at_utc) DESC LIMIT ?",
                (cap,),
            ).fetchall()
            dismissed_rows = conn.execute(
                "SELECT title FROM todos WHERE status = 'dismissed' ORDER BY created_at_utc DESC LIMIT ?",
                (cap,),
            ).fetchall()
        return [str(r["title"]) for r in done_rows], [str(r["title"]) for r in dismissed_rows]

    def add_waiting_on(
        self,
        *,
        person: str,
        item: str,
        source_quote: str = "",
        episode_id: str | None = None,
    ) -> dict[str, Any]:
        wid = f"wo_{uuid.uuid4().hex[:12]}"
        created = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO waiting_on (id, episode_id, person, item, status, source_quote, created_at_utc)
                VALUES (?, ?, ?, ?, 'open', ?, ?)
                """,
                (wid, episode_id, person.strip(), item.strip(), source_quote, created),
            )
        return {
            "id": wid,
            "episode_id": episode_id,
            "person": person.strip(),
            "item": item.strip(),
            "status": "open",
            "source_quote": source_quote,
            "created_at_utc": created,
            "resolved_at_utc": None,
        }

    def list_waiting_on(self, *, status: str | None = "open", limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM waiting_on WHERE status = ? ORDER BY created_at_utc DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM waiting_on ORDER BY created_at_utc DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Voiceprints, Export & Clear
    # ------------------------------------------------------------------
    def save_voiceprint(self, speaker_name: str, embedding: np.ndarray, sample_seconds: float) -> None:
        arr = np.asarray(embedding, dtype=np.float32).reshape(-1)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO voiceprints (speaker_name, embedding, sample_seconds, updated_at_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(speaker_name) DO UPDATE SET
                    embedding = excluded.embedding,
                    sample_seconds = excluded.sample_seconds,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (speaker_name.strip(), arr.tobytes(), float(sample_seconds), _utc_now_iso()),
            )

    def get_voiceprint_status(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT speaker_name, sample_seconds, updated_at_utc FROM voiceprints ORDER BY speaker_name"
            ).fetchall()
        return [dict(r) for r in rows]

    def load_voiceprints(self) -> dict[str, np.ndarray]:
        """Load all enrolled voiceprint embeddings as 1D float32 NumPy vectors."""
        with self._connect() as conn:
            rows = conn.execute("SELECT speaker_name, embedding FROM voiceprints").fetchall()
        out: dict[str, np.ndarray] = {}
        for row in rows:
            blob = row["embedding"]
            if blob:
                out[str(row["speaker_name"])] = np.frombuffer(blob, dtype=np.float32).copy()
        return out

    # ------------------------------------------------------------------
    # Gen-3 SD Ring Custody Batch Deduplication
    # ------------------------------------------------------------------
    def get_ring_batch(self, ring_id: int, start_seq: int, end_seq: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT ring_id, start_seq, end_seq, device_id, episode_id, frame_count, status, created_at_utc
                FROM ring_batches
                WHERE ring_id = ? AND start_seq = ? AND end_seq = ?
                """,
                (int(ring_id), int(start_seq), int(end_seq)),
            ).fetchone()
        return dict(row) if row is not None else None

    def claim_ring_batch(
        self,
        *,
        ring_id: int,
        start_seq: int,
        end_seq: int,
        device_id: str = "",
        frame_count: int = 0,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Atomically claim `(ring_id, start_seq, end_seq)` for processing.

        Returns `(True, None)` if newly claimed, or `(False, existing_row)` if duplicate.
        """
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO ring_batches (
                    ring_id, start_seq, end_seq, device_id, episode_id, frame_count, status, created_at_utc
                )
                VALUES (?, ?, ?, ?, NULL, ?, 'processing', ?)
                """,
                (int(ring_id), int(start_seq), int(end_seq), device_id.strip(), int(frame_count), _utc_now_iso()),
            )
            if cur.rowcount > 0:
                return True, None
            row = conn.execute(
                """
                SELECT ring_id, start_seq, end_seq, device_id, episode_id, frame_count, status, created_at_utc
                FROM ring_batches
                WHERE ring_id = ? AND start_seq = ? AND end_seq = ?
                """,
                (int(ring_id), int(start_seq), int(end_seq)),
            ).fetchone()
            return False, (dict(row) if row is not None else None)

    def finalize_ring_batch(
        self,
        *,
        ring_id: int,
        start_seq: int,
        end_seq: int,
        episode_id: str | None,
        status: str,
        frame_count: int | None = None,
    ) -> None:
        with self._lock, self._connect() as conn:
            if frame_count is not None:
                conn.execute(
                    """
                    UPDATE ring_batches
                    SET episode_id = ?, status = ?, frame_count = ?
                    WHERE ring_id = ? AND start_seq = ? AND end_seq = ?
                    """,
                    (episode_id, status, int(frame_count), int(ring_id), int(start_seq), int(end_seq)),
                )
            else:
                conn.execute(
                    """
                    UPDATE ring_batches
                    SET episode_id = ?, status = ?
                    WHERE ring_id = ? AND start_seq = ? AND end_seq = ?
                    """,
                    (episode_id, status, int(ring_id), int(start_seq), int(end_seq)),
                )

    def release_ring_batch(self, ring_id: int, start_seq: int, end_seq: int) -> None:
        """Delete a claimed ring batch record if validation or processing aborted before completion."""
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM ring_batches WHERE ring_id = ? AND start_seq = ? AND end_seq = ?",
                (int(ring_id), int(start_seq), int(end_seq)),
            )

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            ep = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
            mem = conn.execute("SELECT COUNT(*) FROM memories WHERE invalid_at_utc IS NULL").fetchone()[0]
            td = conn.execute("SELECT COUNT(*) FROM todos WHERE status = 'open'").fetchone()[0]
            wo = conn.execute("SELECT COUNT(*) FROM waiting_on WHERE status = 'open'").fetchone()[0]
            vp = conn.execute("SELECT COUNT(*) FROM voiceprints").fetchone()[0]
        return {
            "episodes": ep,
            "memories": mem,
            "open_todos": td,
            "open_waiting_on": wo,
            "voiceprints": vp,
            "sqlite_vec_enabled": self.sqlite_vec_enabled,
            "embedding_backend": self.embedder.backend_name,
        }

    def export_json(self) -> dict[str, Any]:
        return {
            "exported_at_utc": _utc_now_iso(),
            "format": "citta.export.v1",
            "stats": self.stats(),
            "episodes": self.list_episodes(limit=200),
            "memories": self.list_memories(limit=200, include_invalid=True),
            "todos": self.list_todos(limit=200),
            "waiting_on": self.list_waiting_on(status=None, limit=200),
        }

    def export_markdown(self) -> str:
        data = self.export_json()
        lines = [
            "# Citta Memory Export",
            f"_Exported at {data['exported_at_utc']}_",
            "",
            "## Open Action Items",
        ]
        todos = [t for t in data["todos"] if t["status"] == "open"]
        if not todos:
            lines.append("- _(none)_")
        for t in todos:
            due = f" ({t['due_hint']})" if t.get("due_hint") else ""
            lines.append(f"- [ ] **{t['title']}**{due} — `{t['owner_name']}`")

        lines.extend(["", "## Waiting On"])
        wos = [w for w in data["waiting_on"] if w["status"] == "open"]
        if not wos:
            lines.append("- _(none)_")
        for w in wos:
            lines.append(f"- **{w['person']}**: {w['item']}")

        lines.extend(["", "## Memories"])
        mems = [m for m in data["memories"] if not m.get("invalid_at_utc")]
        if not mems:
            lines.append("- _(none)_")
        for m in mems:
            lines.append(f"- [{m['category']}] {m['content']} _(by {m['speaker']}, {m['created_at_utc'][:10]})_")

        lines.extend(["", "## Recent Episodes"])
        if not data["episodes"]:
            lines.append("- _(none)_")
        for ep in data["episodes"]:
            lines.append(f"### {ep['created_at_utc'][:19]}Z ({ep['language']} · {ep['source']})")
            if ep["summary"]:
                lines.append(f"**Summary:** {ep['summary']}")
            lines.append(ep["transcript"])
            lines.append("")
        return "\n".join(lines).strip() + "\n"

    def clear_all_data(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                DELETE FROM todos;
                DELETE FROM waiting_on;
                DELETE FROM memories;
                DELETE FROM memories_fts;
                DELETE FROM episodes;
                DELETE FROM episodes_fts;
                DELETE FROM voiceprints;
                DELETE FROM ring_batches;
                """
            )
            if self.sqlite_vec_enabled:
                try:
                    conn.execute("DELETE FROM memories_vec")
                except sqlite3.OperationalError:
                    pass
