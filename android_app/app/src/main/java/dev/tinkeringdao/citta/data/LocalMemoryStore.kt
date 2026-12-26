package dev.tinkeringdao.citta.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import dev.tinkeringdao.citta.standalone.OnDeviceExtractionResult
import dev.tinkeringdao.citta.standalone.OnDeviceExtractor
import java.io.ByteArrayOutputStream
import java.time.Instant
import java.time.temporal.ChronoUnit
import java.util.UUID

/**
 * On-device SQLite WAL + FTS5 memory store powering Standalone Phone Mode.
 * Mirrors the Citta Node schema (`episodes`, `memories`, `memories_fts`, `todos`, `waiting_on`)
 * with German umlaut folding, timeline buckets/gaps, dismissed-todo feedback memory, and
 * 100% offline PDF / Markdown / Text episode exports.
 */
class LocalMemoryStore(context: Context) : SQLiteOpenHelper(context, DB_NAME, null, DB_VERSION) {
    @Volatile
    private var ftsEnabled: Boolean = true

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
        ftsEnabled = runCatching {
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
            true
        }.getOrDefault(false)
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
        val dismissed = listDismissedTodoTitles()
        val ext = OnDeviceExtractor.extract(clean, ownerName = ownerName, dismissedTitles = dismissed)
        val finalExt = if (!summaryOverride.isNullOrBlank()) {
            ext.copy(summary = summaryOverride.trim())
        } else {
            ext
        }
        return saveVerifiedExtraction(
            transcript = clean,
            extraction = finalExt,
            ownerName = ownerName,
            source = source,
            language = language,
        )
    }

    fun saveVerifiedExtraction(
        transcript: String,
        extraction: OnDeviceExtractionResult,
        ownerName: String = "Owner",
        source: String = "phone_standalone",
        language: String = "en",
        createdAtUtc: String = Instant.now().toString(),
    ): EpisodeDto {
        val clean = transcript.trim()
        val epId = "ep_${UUID.randomUUID().toString().replace("-", "").take(12)}"
        val summary = extraction.summary.trim()

        writableDatabase.beginTransaction()
        try {
            writableDatabase.insertOrThrow(
                "episodes",
                null,
                ContentValues().apply {
                    put("id", epId)
                    put("created_at_utc", createdAtUtc)
                    put("source", source)
                    put("language", language)
                    put("transcript", clean)
                    put("summary", summary)
                },
            )
            for (mem in extraction.memories) {
                if (mem.isBlank()) continue
                insertMemoryInternal(
                    db = writableDatabase,
                    episodeId = epId,
                    content = mem,
                    category = "fact",
                    speaker = ownerName,
                    sourceDevice = source,
                    createdAtUtc = createdAtUtc,
                )
            }
            for (todo in extraction.todos) {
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
                        put("created_at_utc", createdAtUtc)
                    },
                )
            }
            for (wo in extraction.waitingOn) {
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
                        put("created_at_utc", createdAtUtc)
                    },
                )
            }
            writableDatabase.setTransactionSuccessful()
        } finally {
            writableDatabase.endTransaction()
        }

        return EpisodeDto(
            id = epId,
            created_at_utc = createdAtUtc,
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
        if (ftsEnabled) {
            runCatching {
                db.insertOrThrow(
                    "memories_fts",
                    null,
                    ContentValues().apply {
                        put("memory_id", mid)
                        put("content", content)
                        put("normalized_de", normDe)
                    },
                )
            }.onFailure { ftsEnabled = false }
        }
        return mid
    }

    fun listMemories(limit: Int = 100): List<MemoryItemDto> {
        val out = mutableListOf<MemoryItemDto>()
        readableDatabase.rawQuery(
            "SELECT id, episode_id, content, category, speaker, source_device, created_at_utc FROM memories ORDER BY created_at_utc DESC LIMIT ?",
            arrayOf(limit.coerceIn(1, 500).toString()),
        ).use { c ->
            while (c.moveToNext()) {
                out.add(readMemoryRow(c))
            }
        }
        return out
    }

    fun listMemoriesForWindow(window: String, limit: Int = 100, now: Instant = Instant.now()): List<MemoryItemDto> {
        if (window == "all") return listMemories(limit = limit)
        val seconds = windowDurationSeconds(window) ?: return listMemories(limit = limit)
        val cutoff = now.minusSeconds(seconds).toString()
        val out = mutableListOf<MemoryItemDto>()
        readableDatabase.rawQuery(
            """
            SELECT id, episode_id, content, category, speaker, source_device, created_at_utc
            FROM memories
            WHERE created_at_utc >= ?
            ORDER BY created_at_utc DESC
            LIMIT ?
            """.trimIndent(),
            arrayOf(cutoff, limit.coerceIn(1, 500).toString()),
        ).use { c ->
            while (c.moveToNext()) {
                out.add(readMemoryRow(c))
            }
        }
        return out
    }

    private fun readMemoryRow(c: android.database.Cursor): MemoryItemDto = MemoryItemDto(
        id = c.getString(0),
        episode_id = if (c.isNull(1)) null else c.getString(1),
        content = c.getString(2),
        category = c.getString(3),
        speaker = c.getString(4),
        source_device = c.getString(5),
        created_at_utc = c.getString(6),
    )

    fun computeTimelineSummary(
        window: String,
        now: Instant = Instant.now(),
    ): Pair<List<MemoryBucketDto>, List<MemoryGapDto>> {
        val (totalSeconds, bucketSeconds) = when (window) {
            "1h" -> 3_600L to 300L
            "6h" -> 21_600L to 900L
            "7d" -> 604_800L to 21_600L
            else -> 86_400L to 3_600L // "24h" and "all"
        }
        val bucketCount = (totalSeconds / bucketSeconds).toInt().coerceAtLeast(1)
        val windowStart = now.minusSeconds(totalSeconds).truncatedTo(ChronoUnit.SECONDS)
        val startEpoch = windowStart.epochSecond
        val cutoffIso = windowStart.toString()

        val counts = IntArray(bucketCount)
        readableDatabase.rawQuery(
            "SELECT created_at_utc FROM memories WHERE created_at_utc >= ?",
            arrayOf(cutoffIso),
        ).use { c ->
            while (c.moveToNext()) {
                val ts = runCatching { Instant.parse(c.getString(0)) }.getOrNull() ?: continue
                val delta = ts.epochSecond - startEpoch
                if (delta in 0L..(totalSeconds + 5L)) {
                    val idx = (delta / bucketSeconds).toInt().coerceIn(0, bucketCount - 1)
                    counts[idx]++
                }
            }
        }

        val buckets = (0 until bucketCount).map { i ->
            val bStart = windowStart.plusSeconds(i * bucketSeconds)
            val bEnd = bStart.plusSeconds(bucketSeconds)
            MemoryBucketDto(
                start = bStart.toString(),
                end = bEnd.toString(),
                count = counts[i],
            )
        }

        val gaps = mutableListOf<MemoryGapDto>()
        var gapStartIdx = -1
        for (i in buckets.indices) {
            if (buckets[i].count == 0) {
                if (gapStartIdx < 0) gapStartIdx = i
            } else if (gapStartIdx >= 0) {
                val durMin = ((i - gapStartIdx) * bucketSeconds) / 60.0
                gaps.add(
                    MemoryGapDto(
                        start = buckets[gapStartIdx].start,
                        end = buckets[i - 1].end,
                        duration_minutes = durMin,
                    ),
                )
                gapStartIdx = -1
            }
        }
        if (gapStartIdx >= 0) {
            val durMin = ((buckets.size - gapStartIdx) * bucketSeconds) / 60.0
            gaps.add(
                MemoryGapDto(
                    start = buckets[gapStartIdx].start,
                    end = buckets.last().end,
                    duration_minutes = durMin,
                ),
            )
        }

        return buckets to gaps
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

    fun getEpisode(episodeId: String): EpisodeDto? {
        readableDatabase.rawQuery(
            "SELECT id, created_at_utc, source, language, transcript, summary FROM episodes WHERE id = ? LIMIT 1",
            arrayOf(episodeId),
        ).use { c ->
            if (!c.moveToFirst()) return null
            return EpisodeDto(
                id = c.getString(0),
                created_at_utc = c.getString(1),
                source = c.getString(2),
                language = c.getString(3),
                transcript = c.getString(4),
                summary = c.getString(5),
            )
        }
    }

    fun listTodos(includeDismissed: Boolean = false): List<TodoItemDto> {
        val out = mutableListOf<TodoItemDto>()
        val sql = if (includeDismissed) {
            "SELECT id, title, owner_name, due_hint, status, source_quote FROM todos ORDER BY created_at_utc DESC LIMIT 200"
        } else {
            "SELECT id, title, owner_name, due_hint, status, source_quote FROM todos WHERE status != 'dismissed' ORDER BY created_at_utc DESC LIMIT 200"
        }
        readableDatabase.rawQuery(sql, null).use { c ->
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

    fun listDismissedTodoTitles(limit: Int = 200): List<String> {
        val out = mutableListOf<String>()
        readableDatabase.rawQuery(
            "SELECT title FROM todos WHERE status = 'dismissed' ORDER BY created_at_utc DESC LIMIT ?",
            arrayOf(limit.coerceIn(1, 500).toString()),
        ).use { c ->
            while (c.moveToNext()) {
                out.add(c.getString(0))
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

    fun searchMemoryTexts(question: String, limit: Int = 6): List<Pair<String, String>> {
        val ftsQuery = OnDeviceExtractor.sanitizeFtsQuery(question)
        if (ftsQuery.isBlank()) return emptyList()
        val maxRows = limit.coerceIn(1, 20)
        val matches = mutableListOf<Pair<String, String>>()

        if (ftsEnabled) {
            val ok = runCatching {
                readableDatabase.rawQuery(
                    """
                    SELECT m.content, m.created_at_utc
                    FROM memories_fts f
                    JOIN memories m ON m.id = f.memory_id
                    WHERE memories_fts MATCH ?
                    ORDER BY bm25(memories_fts)
                    LIMIT ?
                    """.trimIndent(),
                    arrayOf(ftsQuery, maxRows.toString()),
                ).use { c ->
                    while (c.moveToNext()) {
                        matches.add(c.getString(0) to c.getString(1).take(10))
                    }
                }
                true
            }.getOrDefault(false)
            if (ok) return matches
            ftsEnabled = false
        }

        // Graceful LIKE fallback when SQLite FTS5 is unavailable on the host runtime
        val tokens = OnDeviceExtractor.tokenizeNormalized(question).distinct().take(6)
        if (tokens.isEmpty()) return emptyList()
        val whereClauses = tokens.joinToString(" OR ") { "(normalized_de LIKE ? OR lower(content) LIKE ?)" }
        val args = mutableListOf<String>()
        for (tok in tokens) {
            val pat = "%$tok%"
            args.add(pat)
            args.add(pat)
        }
        args.add(maxRows.toString())
        readableDatabase.rawQuery(
            """
            SELECT content, created_at_utc
            FROM memories
            WHERE $whereClauses
            ORDER BY created_at_utc DESC
            LIMIT ?
            """.trimIndent(),
            args.toTypedArray(),
        ).use { c ->
            while (c.moveToNext()) {
                matches.add(c.getString(0) to c.getString(1).take(10))
            }
        }
        return matches
    }

    fun askLocal(question: String, limit: Int = 6): String {
        val matches = searchMemoryTexts(question, limit = limit)
        if (matches.isEmpty()) {
            val ftsQuery = OnDeviceExtractor.sanitizeFtsQuery(question)
            if (ftsQuery.isBlank()) return "Enter a question to search your on-device memories."
            return "No matching on-device memories found for \"$question\"."
        }
        return buildString {
            appendLine("Found ${matches.size} on-device memory match(es):")
            matches.forEach { (text, date) ->
                appendLine("• [$date] $text")
            }
        }.trim()
    }

    fun exportEpisodeBytes(
        episodeId: String,
        format: String = "pdf",
        include: String = "both",
    ): Triple<ByteArray, String, String>? {
        val ep = getEpisode(episodeId) ?: return null
        val safeFmt = if (format in setOf("pdf", "md", "txt")) format else "pdf"
        val safeInc = if (include in setOf("both", "summary", "transcript")) include else "both"
        val epTodos = listEpisodeTodos(episodeId)
        val epWaiting = listEpisodeWaitingOn(episodeId)
        val safeId = episodeId.replace(Regex("""[^A-Za-z0-9._-]"""), "_").take(32)
        val filename = "citta_${safeId}.$safeFmt"

        return when (safeFmt) {
            "md" -> {
                val md = buildString {
                    appendLine("# Citta Episode Export")
                    appendLine()
                    appendLine("- **Episode ID:** `${ep.id}`")
                    appendLine("- **Timestamp (UTC):** ${ep.created_at_utc}")
                    appendLine("- **Source:** ${ep.source}")
                    appendLine("- **Language:** ${ep.language.uppercase()}")
                    appendLine()
                    if (safeInc == "both" || safeInc == "summary") {
                        appendLine("## Summary")
                        appendLine(ep.summary.ifBlank { "(No summary)" })
                        appendLine()
                    }
                    if (epTodos.isNotEmpty()) {
                        appendLine("## Action Items")
                        epTodos.forEach { td ->
                            val mark = if (td.status == "done") "x" else " "
                            val due = if (td.due_hint.isNotBlank()) " (${td.due_hint})" else ""
                            appendLine("- [$mark] ${td.title}$due")
                        }
                        appendLine()
                    }
                    if (epWaiting.isNotEmpty()) {
                        appendLine("## Waiting On")
                        epWaiting.forEach { wo ->
                            appendLine("- **${wo.person}:** ${wo.item}")
                        }
                        appendLine()
                    }
                    if (safeInc == "both" || safeInc == "transcript") {
                        appendLine("## Transcript")
                        appendLine(ep.transcript)
                        appendLine()
                    }
                }.trimEnd() + "\n"
                Triple(md.toByteArray(Charsets.UTF_8), "text/markdown", filename)
            }

            "txt" -> {
                val txt = buildEpisodePlainLines(ep, epTodos, epWaiting, safeInc).joinToString("\n") + "\n"
                Triple(txt.toByteArray(Charsets.UTF_8), "text/plain", filename)
            }

            else -> {
                val lines = buildEpisodePlainLines(ep, epTodos, epWaiting, safeInc)
                val pdfBytes = MinimalPdfWriter.writeLines(lines)
                Triple(pdfBytes, "application/pdf", filename)
            }
        }
    }

    private fun buildEpisodePlainLines(
        ep: EpisodeDto,
        epTodos: List<TodoItemDto>,
        epWaiting: List<WaitingOnDto>,
        include: String,
    ): List<String> = buildList {
        add("CITTA ON-DEVICE EPISODE EXPORT")
        add("Episode: ${ep.id}")
        add("Created (UTC): ${ep.created_at_utc}")
        add("Source: ${ep.source} | Language: ${ep.language.uppercase()}")
        add("")
        if (include == "both" || include == "summary") {
            add("SUMMARY")
            add(ep.summary.ifBlank { "(No summary)" })
            add("")
        }
        if (epTodos.isNotEmpty()) {
            add("ACTION ITEMS")
            epTodos.forEach { td ->
                val mark = if (td.status == "done") "[x]" else "[ ]"
                val due = if (td.due_hint.isNotBlank()) " (${td.due_hint})" else ""
                add("$mark ${td.title}$due")
            }
            add("")
        }
        if (epWaiting.isNotEmpty()) {
            add("WAITING ON")
            epWaiting.forEach { wo ->
                add("- ${wo.person}: ${wo.item}")
            }
            add("")
        }
        if (include == "both" || include == "transcript") {
            add("TRANSCRIPT")
            add(ep.transcript)
        }
    }

    private fun listEpisodeTodos(episodeId: String): List<TodoItemDto> {
        val out = mutableListOf<TodoItemDto>()
        readableDatabase.rawQuery(
            "SELECT id, title, owner_name, due_hint, status, source_quote FROM todos WHERE episode_id = ? AND status != 'dismissed' ORDER BY created_at_utc ASC",
            arrayOf(episodeId),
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

    private fun listEpisodeWaitingOn(episodeId: String): List<WaitingOnDto> {
        val out = mutableListOf<WaitingOnDto>()
        readableDatabase.rawQuery(
            "SELECT id, person, item, status FROM waiting_on WHERE episode_id = ? ORDER BY created_at_utc ASC",
            arrayOf(episodeId),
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

    private fun windowDurationSeconds(window: String): Long? = when (window) {
        "1h" -> 3_600L
        "6h" -> 21_600L
        "24h" -> 86_400L
        "7d" -> 604_800L
        else -> null
    }

    companion object {
        private const val DB_NAME = "citta_local_memory.db"
        private const val DB_VERSION = 1
    }
}

/**
 * Pure-Kotlin zero-dependency `%PDF-1.4` writer for 100% offline Standalone episode PDF exports.
 */
internal object MinimalPdfWriter {
    private const val MAX_CHARS_PER_LINE = 86
    private const val LINES_PER_PAGE = 46

    fun writeLines(rawLines: List<String>): ByteArray {
        val wrapped = rawLines.flatMap { wrapLine(it, MAX_CHARS_PER_LINE) }
        val pages = wrapped.chunked(LINES_PER_PAGE).ifEmpty { listOf(listOf("")) }

        // Object numbering:
        // 1: Catalog, 2: Pages, 3: Helvetica Font
        // For each page i (0..pages.size-1):
        //   pageObjId = 4 + i * 2
        //   contentObjId = 5 + i * 2
        val pageObjIds = pages.indices.map { 4 + it * 2 }
        val objects = mutableListOf<Pair<Int, ByteArray>>()

        objects.add(1 to "<< /Type /Catalog /Pages 2 0 R >>".toByteArray(Charsets.US_ASCII))
        val kidsRef = pageObjIds.joinToString(" ") { "$it 0 R" }
        objects.add(2 to "<< /Type /Pages /Kids [$kidsRef] /Count ${pages.size} >>".toByteArray(Charsets.US_ASCII))
        objects.add(3 to "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>".toByteArray(Charsets.US_ASCII))

        pages.forEachIndexed { idx, pageLines ->
            val pageId = 4 + idx * 2
            val contentId = 5 + idx * 2
            val streamText = buildString {
                append("BT\n/F1 10 Tf\n14 TL\n50 750 Td\n")
                pageLines.forEachIndexed { lineIdx, line ->
                    val escaped = escapePdfText(line)
                    if (lineIdx == 0) {
                        append("($escaped) Tj\n")
                    } else {
                        append("T* ($escaped) Tj\n")
                    }
                }
                append("ET\n")
            }
            val streamBytes = streamText.toByteArray(Charsets.ISO_8859_1)
            objects.add(
                pageId to "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents $contentId 0 R >>"
                    .toByteArray(Charsets.US_ASCII),
            )
            val contentHeader = "<< /Length ${streamBytes.size} >>\nstream\n".toByteArray(Charsets.US_ASCII)
            val contentFooter = "\nendstream".toByteArray(Charsets.US_ASCII)
            objects.add(contentId to (contentHeader + streamBytes + contentFooter))
        }

        val out = ByteArrayOutputStream()
        out.write("%PDF-1.4\n".toByteArray(Charsets.US_ASCII))
        val offsets = LinkedHashMap<Int, Int>()
        for ((id, body) in objects) {
            offsets[id] = out.size()
            out.write("$id 0 obj\n".toByteArray(Charsets.US_ASCII))
            out.write(body)
            out.write("\nendobj\n".toByteArray(Charsets.US_ASCII))
        }

        val xrefOffset = out.size()
        val totalObjs = objects.size + 1
        out.write("xref\n0 $totalObjs\n".toByteArray(Charsets.US_ASCII))
        out.write("0000000000 65535 f \n".toByteArray(Charsets.US_ASCII))
        for (id in 1..objects.size) {
            val off = offsets[id] ?: 0
            out.write(String.format(java.util.Locale.US, "%010d 00000 n \n", off).toByteArray(Charsets.US_ASCII))
        }
        out.write(
            "trailer\n<< /Size $totalObjs /Root 1 0 R >>\nstartxref\n$xrefOffset\n%%EOF\n"
                .toByteArray(Charsets.US_ASCII),
        )
        return out.toByteArray()
    }

    private fun wrapLine(text: String, maxChars: Int): List<String> {
        if (text.isEmpty()) return listOf("")
        val result = mutableListOf<String>()
        for (paragraph in text.split("\n")) {
            var remaining = paragraph.trimEnd()
            if (remaining.isEmpty()) {
                result.add("")
                continue
            }
            while (remaining.length > maxChars) {
                val splitAt = remaining.lastIndexOf(' ', maxChars).takeIf { it > maxChars / 3 } ?: maxChars
                result.add(remaining.substring(0, splitAt).trimEnd())
                remaining = remaining.substring(splitAt).trimStart()
            }
            result.add(remaining)
        }
        return result
    }

    private fun escapePdfText(input: String): String {
        val sb = StringBuilder(input.length + 8)
        for (ch in input) {
            val safe = when {
                ch.code in 32..126 -> ch
                ch.code in 160..255 -> ch
                ch == '\t' -> ' '
                else -> '?'
            }
            when (safe) {
                '\\' -> sb.append("\\\\")
                '(' -> sb.append("\\(")
                ')' -> sb.append("\\)")
                else -> sb.append(safe)
            }
        }
        return sb.toString()
    }
}
