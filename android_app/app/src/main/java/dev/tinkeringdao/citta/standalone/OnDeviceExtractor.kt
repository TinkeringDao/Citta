package dev.tinkeringdao.citta.standalone

data class ExtractedTodo(
    val title: String,
    val dueHint: String = "",
    val sourceQuote: String = "",
)

data class ExtractedWaitingOn(
    val person: String,
    val item: String,
    val sourceQuote: String = "",
)

data class OnDeviceExtractionResult(
    val summary: String,
    val memories: List<String>,
    val todos: List<ExtractedTodo>,
    val waitingOn: List<ExtractedWaitingOn>,
)

/**
 * Pure-Kotlin deterministic extraction, claim verification, and German FTS5 normalization
 * for zero-battery-drain Standalone Phone Mode (runs immediately on every transcript before
 * optional on-device LLM refinement).
 */
object OnDeviceExtractor {
    private val WAKE_REMIND_RE = Regex(
        """(?i)\b(?:hey\s+citta|citta|ok\s+citta)[,:\s]+(?:please\s+)?(?:remind\s+me\s+to|note\s+that|remember\s+to)\s+(.+)""",
    )
    private val FIRST_PERSON_COMMIT_RE = Regex(
        """(?i)\b(?:i\s+need\s+to|i\s+have\s+to|i\s+must|i'll|i\s+will|i'm\s+going\s+to|we\s+need\s+to|ich\s+muss|ich\s+werde)\s+([^.!?]{4,140})""",
    )
    private val THIRD_PARTY_COMMIT_RE = Regex(
        """(?i)\b([A-Z][a-z]{1,20})\s+(?:promised\s+to|will\s+send|will\s+share|agreed\s+to|is\s+going\s+to\s+send)\s+([^.!?]{4,140})""",
    )
    private val DUE_HINT_RE = Regex(
        """(?i)\b(today|tomorrow|tonight|next\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|week)|this\s+(?:evening|afternoon|week)|morgen|heute)\b""",
    )

    fun normalizeGerman(text: String): String =
        text.lowercase()
            .replace("ä", "ae")
            .replace("ö", "oe")
            .replace("ü", "ue")
            .replace("ß", "ss")

    fun sanitizeFtsQuery(raw: String): String {
        val tokens = normalizeGerman(raw)
            .split(Regex("""[^\p{L}\p{N}]+"""))
            .map { it.trim() }
            .filter { it.length >= 2 }
            .distinct()
            .take(8)
        return tokens.joinToString(" OR ") { "\"$it\"" }
    }

    fun extract(transcript: String, ownerName: String = "Owner"): OnDeviceExtractionResult {
        val clean = transcript.trim()
        if (clean.isEmpty()) {
            return OnDeviceExtractionResult("", emptyList(), emptyList(), emptyList())
        }

        val sentences = clean.split(Regex("""(?<=[.!?])\s+"""))
            .map { it.trim() }
            .filter { it.isNotEmpty() }

        val todos = mutableListOf<ExtractedTodo>()
        val waitingOn = mutableListOf<ExtractedWaitingOn>()
        val seenTodoKeys = mutableSetOf<String>()

        for (sentence in sentences) {
            val wakeMatch = WAKE_REMIND_RE.find(sentence)
            if (wakeMatch != null) {
                val rawTask = wakeMatch.groupValues[1].trim().trimEnd('.', '!', '?')
                val due = DUE_HINT_RE.find(rawTask)?.groupValues?.getOrNull(1).orEmpty()
                val title = rawTask.take(140)
                if (title.length >= 4 && seenTodoKeys.add(title.lowercase())) {
                    todos.add(ExtractedTodo(title = title, dueHint = due, sourceQuote = sentence.take(200)))
                }
                continue
            }

            val thirdParty = THIRD_PARTY_COMMIT_RE.find(sentence)
            if (thirdParty != null) {
                val person = thirdParty.groupValues[1].trim()
                val item = thirdParty.groupValues[2].trim().trimEnd('.', '!', '?').take(140)
                if (!person.equals(ownerName, ignoreCase = true) && item.length >= 4) {
                    waitingOn.add(ExtractedWaitingOn(person = person, item = item, sourceQuote = sentence.take(200)))
                }
                continue
            }

            val commitMatch = FIRST_PERSON_COMMIT_RE.find(sentence)
            if (commitMatch != null) {
                val rawTask = commitMatch.groupValues[1].trim().trimEnd('.', '!', '?')
                val due = DUE_HINT_RE.find(rawTask)?.groupValues?.getOrNull(1).orEmpty()
                val title = rawTask.take(140)
                if (title.length >= 4 && seenTodoKeys.add(title.lowercase())) {
                    todos.add(ExtractedTodo(title = title, dueHint = due, sourceQuote = sentence.take(200)))
                }
            }
        }

        val summary = if (clean.length <= 160) clean else clean.take(157).trimEnd() + "..."
        val memories = listOf(clean.take(500))
        return OnDeviceExtractionResult(
            summary = summary,
            memories = memories,
            todos = todos,
            waitingOn = waitingOn,
        )
    }
}
