package dev.tinkeringdao.citta.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import dev.tinkeringdao.citta.standalone.OnDeviceExtractor
import java.time.Instant
import java.util.UUID

/**
 * On-device SQLite WAL + FTS5 memory store powering Standalone Phone Mode.
 * Mirrors the Citta Node schema (`episodes`, `memories`, `memories_fts`, `todos`, `waiting_on`)
 * with German umlaut folding so search, timeline, tasks, and exports work 100% offline.
 */
class LocalMemoryStore(context: Context) : SQLiteOpenHelper(context, DB_NAME, null, DB_VERSION) {
    override fun onConfigure(db: SQLiteDatabase) {
        super.onConfigure(db)
        db.enableWriteAheadLogging()
        db.setForeignKeyConstraintsEnabled(true)
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS episodes (
                id TEXT PRIMARY KEY,
                created_at_utc TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'phone_standalone',
                language TEXT NOT NULL DEFAULT 'en',
                transcript TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT ''
            )
            """.trimIndent(),
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                episode_id TEXT,
                content TEXT NOT NULL,
                normalized_de TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'fact',
                speaker TEXT NOT NULL DEFAULT 'Owner',
                source_device TEXT NOT NULL DEFAULT 'phone_standalone',
                created_at_utc TEXT NOT NULL,
                FOREIGN KEY(episode_id) REFERENCES episodes(id) ON DELETE SET NULL
            )
            """.trimIndent(),
        )
        db.execSQL(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                memory_id UNINDEXED,
                content,
                normalized_de,
                tokenize='unicode61'
            )
            """.trimIndent(),
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS todos (
                id TEXT PRIMARY KEY,
                episode_id TEXT,
                title TEXT NOT NULL,
                owner_name TEXT NOT NULL DEFAULT 'Owner',
                due_hint TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'open',
                source_quote TEXT NOT NULL DEFAULT '',
                created_at_utc TEXT NOT NULL
            )
            """.trimIndent(),
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS waiting_on (
                id TEXT PRIMARY KEY,
                episode_id TEXT,
                person TEXT NOT NULL,
                item TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                source_quote TEXT NOT NULL DEFAULT '',
                created_at_utc TEXT NOT NULL
            )
            """.trimIndent(),
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

    fun addEpisodeWithExtraction(
        transcript: String,
        ownerName: String = "Owner",
        source: String = "phone_standalone",
        language: String = "en",
        summaryOverride: String? = null,
    ): EpisodeDto {
        val clean = transcript.trim()
        val nowIso = Instant.now().toString()
        val epId = "ep_${UUID.randomUUID().toString().replace("-", "").take(12)}"
        val ext = OnDeviceExtractor.extract(clean, ownerName = ownerName)
        val summary = summaryOverride?.trim()?.ifBlank { null } ?: ext.summary

        writableDatabase.beginTransaction()
        try {
            writableDatabase.insertOrThrow(
                "episodes",
                null,
                ContentValues().apply {
                    put("id", epId)
                    put("created_at_utc", nowIso)
                    put("source", source)
                    put("language", language)
                    put("transcript", clean)
                    put("summary", summary)
                },
            )
            for (mem in ext.memories) {
                insertMemoryInternal(
                    db = writableDatabase,
                    episodeId = epId,
                    content = mem,
                    category = "fact",
                    speaker = ownerName,
                    sourceDevice = source,
                    createdAtUtc = nowIso,
                )
            }
            for (todo in ext.todos) {
                val tid = "td_${UUID.randomUUID().toString().replace("-", "").take(10)}"
                writableDatabase.insertOrThrow(
                    "todos",
                    null,
                    ContentValues().apply {
                        put("id", tid)
                        put("episode_id", epId)
                        put("title", todo.title)
                        put("owner_name", ownerName)
                        put("due_hint", todo.dueHint)
                        put("status", "open")
                        put("source_quote", todo.sourceQuote)
                        put("created_at_utc", nowIso)
                    },
                )
            }
            for (wo in ext.waitingOn) {
                val wid = "wo_${UUID.randomUUID().toString().replace("-", "").take(10)}"
                writableDatabase.insertOrThrow(
                    "waiting_on",
                    null,
                    ContentValues().apply {
                        put("id", wid)
                        put("episode_id", epId)
                        put("person", wo.person)
                        put("item", wo.item)
                        put("status", "open")
                        put("source_quote", wo.sourceQuote)
                        put("created_at_utc", nowIso)
                    },
                )
            }
            writableDatabase.setTransactionSuccessful()
        } finally {
            writableDatabase.endTransaction()
        }

        return EpisodeDto(
            id = epId,
            created_at_utc = nowIso,
            source = source,
            language = language,
            transcript = clean,
            summary = summary,
        )
    }

    fun addMemory(
        content: String,
        category: String = "fact",
        speaker: String = "Owner",
        sourceDevice: String = "phone_standalone",
    ): MemoryItemDto {
        val clean = content.trim()
        val nowIso = Instant.now().toString()
        val id = insertMemoryInternal(
            db = writableDatabase,
            episodeId = null,
            content = clean,
            category = category,
            speaker = speaker,
            sourceDevice = sourceDevice,
            createdAtUtc = nowIso,
        )
        return MemoryItemDto(
            id = id,
            episode_id = null,
            content = clean,
            category = category,
            speaker = speaker,
            source_device = sourceDevice,
            created_at_utc = nowIso,
        )
    }

    private fun insertMemoryInternal(
        db: SQLiteDatabase,
        episodeId: String?,
        content: String,
        category: String,
        speaker: String,
        sourceDevice: String,
        createdAtUtc: String,
    ): String {
        val mid = "mem_${UUID.randomUUID().toString().replace("-", "").take(12)}"
        val normDe = OnDeviceExtractor.normalizeGerman(content)
        db.insertOrThrow(
            "memories",
            null,
            ContentValues().apply {
                put("id", mid)
                if (episodeId != null) put("episode_id", episodeId)
                put("content", content)
                put("normalized_de", normDe)
                put("category", category)
                put("speaker", speaker)
                put("source_device", sourceDevice)
                put("created_at_utc", createdAtUtc)
            },
        )
        db.insertOrThrow(
            "memories_fts",
            null,
            ContentValues().apply {
                put("memory_id", mid)
                put("content", content)
                put("normalized_de", normDe)
            },
        )
        return mid
    }

    fun listMemories(limit: Int = 100): List<MemoryItemDto> {
        val out = mutableListOf<MemoryItemDto>()
        readableDatabase.rawQuery(
            "SELECT id, episode_id, content, category, speaker, source_device, created_at_utc FROM memories ORDER BY created_at_utc DESC LIMIT ?",
            arrayOf(limit.coerceIn(1, 500).toString()),
        ).use { c ->
            while (c.moveToNext()) {
                out.add(
                    MemoryItemDto(
                        id = c.getString(0),
                        episode_id = if (c.isNull(1)) null else c.getString(1),
                        content = c.getString(2),
                        category = c.getString(3),
                        speaker = c.getString(4),
                        source_device = c.getString(5),
                        created_at_utc = c.getString(6),
                    ),
                )
            }
        }
        return out
    }

    fun listEpisodes(limit: Int = 20): List<EpisodeDto> {
        val out = mutableListOf<EpisodeDto>()
        readableDatabase.rawQuery(
            "SELECT id, created_at_utc, source, language, transcript, summary FROM episodes ORDER BY created_at_utc DESC LIMIT ?",
            arrayOf(limit.coerceIn(1, 200).toString()),
        ).use { c ->
            while (c.moveToNext()) {
                out.add(
                    EpisodeDto(
                        id = c.getString(0),
                        created_at_utc = c.getString(1),
                        source = c.getString(2),
                        language = c.getString(3),
                        transcript = c.getString(4),
                        summary = c.getString(5),
                    ),
                )
            }
        }
        return out
    }

    fun listTodos(): List<TodoItemDto> {
        val out = mutableListOf<TodoItemDto>()
        readableDatabase.rawQuery(
            "SELECT id, title, owner_name, due_hint, status, source_quote FROM todos ORDER BY created_at_utc DESC LIMIT 200",
            null,
        ).use { c ->
            while (c.moveToNext()) {
                out.add(
                    TodoItemDto(
                        id = c.getString(0),
                        title = c.getString(1),
                        owner_name = c.getString(2),
                        due_hint = c.getString(3),
                        status = c.getString(4),
                        source_quote = c.getString(5),
                    ),
                )
            }
        }
        return out
    }

    fun updateTodoStatus(todoId: String, status: String) {
        writableDatabase.update(
            "todos",
            ContentValues().apply { put("status", status) },
            "id = ?",
            arrayOf(todoId),
        )
    }

    fun listWaitingOn(): List<WaitingOnDto> {
        val out = mutableListOf<WaitingOnDto>()
        readableDatabase.rawQuery(
            "SELECT id, person, item, status FROM waiting_on ORDER BY created_at_utc DESC LIMIT 200",
            null,
        ).use { c ->
            while (c.moveToNext()) {
                out.add(
                    WaitingOnDto(
                        id = c.getString(0),
                        person = c.getString(1),
                        item = c.getString(2),
                        status = c.getString(3),
                    ),
                )
            }
        }
        return out
    }

    fun askLocal(question: String, limit: Int = 6): String {
        val ftsQuery = OnDeviceExtractor.sanitizeFtsQuery(question)
        if (ftsQuery.isBlank()) return "Enter a question to search your on-device memories."
        val matches = mutableListOf<Pair<String, String>>()
        runCatching {
            readableDatabase.rawQuery(
                """
                SELECT m.content, m.created_at_utc
                FROM memories_fts f
                JOIN memories m ON m.id = f.memory_id
                WHERE memories_fts MATCH ?
                ORDER BY bm25(memories_fts)
                LIMIT ?
                """.trimIndent(),
                arrayOf(ftsQuery, limit.coerceIn(1, 20).toString()),
            ).use { c ->
                while (c.moveToNext()) {
                    matches.add(c.getString(0) to c.getString(1).take(10))
                }
            }
        }
        if (matches.isEmpty()) {
            return "No matching on-device memories found for \"$question\"."
        }
        return buildString {
            appendLine("Found ${matches.size} on-device memory match(es):")
            matches.forEach { (text, date) ->
                appendLine("• [$date] $text")
            }
        }.trim()
    }

    fun exportMarkdownArchive(): String {
        val todos = listTodos().filter { it.status == "open" }
        val waiting = listWaitingOn().filter { it.status == "open" }
        val memories = listMemories(limit = 200)
        val episodes = listEpisodes(limit = 50)
        return buildString {
            appendLine("# Citta On-Device Archive")
            appendLine()
            appendLine("## Open Todos")
            if (todos.isEmpty()) appendLine("- (none)")
            todos.forEach { t ->
                val due = if (t.due_hint.isNotBlank()) " (${t.due_hint})" else ""
                appendLine("- [ ] **${t.title}**$due")
            }
            appendLine()
            appendLine("## Waiting On")
            if (waiting.isEmpty()) appendLine("- (none)")
            waiting.forEach { w -> appendLine("- **${w.person}**: ${w.item}") }
            appendLine()
            appendLine("## Memories")
            if (memories.isEmpty()) appendLine("- (none)")
            memories.forEach { m -> appendLine("- [${m.category}] ${m.content} (${m.created_at_utc.take(10)})") }
            appendLine()
            appendLine("## Recent Episodes")
            if (episodes.isEmpty()) appendLine("- (none)")
            episodes.forEach { ep ->
                appendLine("### ${ep.created_at_utc.take(19)}Z (${ep.source})")
                if (ep.summary.isNotBlank()) appendLine("**Summary:** ${ep.summary}")
                appendLine(ep.transcript)
                appendLine()
            }
        }.trim() + "\n"
    }

    companion object {
        private const val DB_NAME = "citta_local_memory.db"
        private const val DB_VERSION = 1
    }
}
