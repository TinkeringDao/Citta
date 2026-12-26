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
 * Pure-Kotlin deterministic extraction, claim verification, spoken prompt-injection quarantine,
 * dismissed-todo suppression, and German FTS5 normalization for Standalone Phone Mode.
 */
object OnDeviceExtractor {
    private val WAKE_REMIND_RE = Regex(
        """(?i)\b(?:hey\s+citta|citta|ok\s+citta)[,:\s]+(?:please\s+)?(?:remind\s+me\s+to|note\s+that|remember\s+to)\s+(.+)""",
    )
    private val FIRST_PERSON_COMMIT_RE = Regex(
        """(?i)\b(?:i\s+need\s+to|i\s+have\s+to|i\s+must|i'll|i\s+will|i'm\s+going\s+to|we\s+need\s+to|ich\s+muss|ich\s+werde)\s+([^.!?]{4,140})""",
    )
    private val THIRD_PARTY_COMMIT_RE = Regex(
        """\b([A-Z][a-z]{1,20})\s+(?i)(?:promised\s+to|will\s+send|will\s+share|agreed\s+to|is\s+going\s+to\s+send|will\s+handle|will\s+deliver)\s+([^.!?]{4,140})""",
    )
    private val DUE_HINT_RE = Regex(
        """(?i)\b(today|tomorrow|tonight|next\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|week)|this\s+(?:evening|afternoon|week)|morgen|heute)\b""",
    )
    private val INJECTION_PATTERNS: List<Regex> = listOf(
        Regex("""(?i)\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|rules?|prompts?)\b"""),
        Regex("""(?i)\b(?:disregard|override|bypass|forget)\s+(?:all\s+)?(?:previous|prior|system|your)\s+(?:instructions?|rules?|prompts?)\b"""),
        Regex("""(?i)\b(?:system\s+prompt|developer\s+prompt|jailbreak|dan\s+mode)\b"""),
        Regex("""(?i)\b(?:exfiltrate|leak\s+all|export\s+all\s+secrets?|delete\s+all\s+(?:todos?|memories|data))\b"""),
        Regex("""(?i)\b(?:you\s+are\s+now|act\s+as\s+(?:a|an)\s+(?:unrestricted|system|admin))\b"""),
    )
    private val FIRST_PERSON_MARKERS = setOf("i", "i'll", "i'm", "we", "my", "me", "ich", "wir")

    fun normalizeGerman(text: String): String =
        text.lowercase()
            .replace("ä", "ae")
            .replace("ö", "oe")
            .replace("ü", "ue")
            .replace("ß", "ss")

    fun tokenizeNormalized(text: String): List<String> =
        normalizeGerman(text)
            .split(Regex("""[^\p{L}\p{N}]+"""))
            .map { it.trim() }
            .filter { it.length >= 2 }

    fun sanitizeFtsQuery(raw: String): String {
        val tokens = tokenizeNormalized(raw)
            .distinct()
            .take(8)
        return tokens.joinToString(" OR ") { "\"$it\"" }
    }

    fun isPromptInjection(text: String): Boolean {
        if (text.isBlank()) return false
        return INJECTION_PATTERNS.any { it.containsMatchIn(text) }
    }

    fun jaccardSimilarity(a: String, b: String): Double {
        val setA = tokenizeNormalized(a).toSet()
        val setB = tokenizeNormalized(b).toSet()
        if (setA.isEmpty() || setB.isEmpty()) return 0.0
        val inter = setA.intersect(setB).size.toDouble()
        val union = setA.union(setB).size.toDouble()
        return if (union == 0.0) 0.0 else inter / union
    }

    internal fun isEquivalentTodoTitle(a: String, b: String): Boolean {
        val normA = normalizeGerman(a.trim())
        val normB = normalizeGerman(b.trim())
        if (normA.isEmpty() || normB.isEmpty()) return false
        if (normA == normB) return true
        if (jaccardSimilarity(normA, normB) >= 0.72) return true
        val setA = tokenizeNormalized(normA).toSet()
        val setB = tokenizeNormalized(normB).toSet()
        val minSize = minOf(setA.size, setB.size)
        if (minSize >= 2) {
            val containment = setA.intersect(setB).size.toDouble() / minSize.toDouble()
            if (containment >= 0.85) return true
        }
        return false
    }

    /**
     * Verifies a candidate owner Todo claim before persisting it:
     * 1. Rejects spoken prompt-injection payloads.
     * 2. Requires >= 70% token grounding of [sourceQuote] against [transcript].
     * 3. Rejects third-party commitments (e.g. "Sam will send...") unless attributed to [ownerName].
     * 4. Suppresses titles matching previously dismissed todos (exact or Jaccard >= 0.72).
     */
    fun verifyTodoClaim(
        title: String,
        sourceQuote: String,
        transcript: String,
        ownerName: String = "Owner",
        dismissedTitles: Collection<String> = emptyList(),
    ): Boolean {
        val cleanTitle = title.trim()
        val cleanQuote = sourceQuote.trim()
        if (cleanTitle.length < 4 || cleanQuote.length < 4 || transcript.isBlank()) return false
        if (isPromptInjection(cleanTitle) || isPromptInjection(cleanQuote)) return false

        val transcriptTokens = tokenizeNormalized(transcript).toSet()
        val quoteTokens = tokenizeNormalized(cleanQuote)
        if (quoteTokens.isEmpty() || transcriptTokens.isEmpty()) return false
        val quoteOverlap = quoteTokens.count { it in transcriptTokens }.toDouble() / quoteTokens.size.toDouble()
        if (quoteOverlap < 0.70) return false

        val titleTokens = tokenizeNormalized(cleanTitle)
        if (titleTokens.isEmpty()) return false
        val titleOverlap = titleTokens.count { it in transcriptTokens }.toDouble() / titleTokens.size.toDouble()
        if (titleOverlap < 0.35) return false

        // Reject third-party commitments misclassified as owner todos
        val thirdParty = THIRD_PARTY_COMMIT_RE.find(cleanQuote)
        if (thirdParty != null) {
            val person = thirdParty.groupValues[1].trim()
            val quoteHasFirstPerson = tokenizeNormalized(cleanQuote).any { it in FIRST_PERSON_MARKERS }
            if (!person.equals(ownerName, ignoreCase = true) && !quoteHasFirstPerson) {
                return false
            }
        }

        // Suppress dismissed todos (exact normalized match, Jaccard >= 0.72, or >= 85% token containment)
        for (dismissed in dismissedTitles) {
            if (isEquivalentTodoTitle(cleanTitle, dismissed)) {
                return false
            }
        }

        return true
    }

    fun verifyWaitingOnClaim(
        person: String,
        item: String,
        sourceQuote: String,
        transcript: String,
        ownerName: String = "Owner",
    ): Boolean {
        val cleanPerson = person.trim()
        val cleanItem = item.trim()
        val cleanQuote = sourceQuote.trim()
        if (cleanPerson.length < 2 || cleanItem.length < 4 || cleanQuote.length < 4) return false
        if (cleanPerson.equals(ownerName, ignoreCase = true)) return false
        if (isPromptInjection(cleanItem) || isPromptInjection(cleanQuote)) return false

        val transcriptTokens = tokenizeNormalized(transcript).toSet()
        val quoteTokens = tokenizeNormalized(cleanQuote)
        if (quoteTokens.isEmpty() || transcriptTokens.isEmpty()) return false
        val overlap = quoteTokens.count { it in transcriptTokens }.toDouble() / quoteTokens.size.toDouble()
        return overlap >= 0.70
    }

    fun extract(
        transcript: String,
        ownerName: String = "Owner",
        dismissedTitles: Collection<String> = emptyList(),
    ): OnDeviceExtractionResult {
        val clean = transcript.trim()
        if (clean.isEmpty()) {
            return OnDeviceExtractionResult("", emptyList(), emptyList(), emptyList())
        }

        val sentences = clean.split(Regex("""(?<=[.!?])\s+"""))
            .map { it.trim() }
            .filter { it.isNotEmpty() }

        val safeSentences = sentences.filterNot { isPromptInjection(it) }
        val todos = mutableListOf<ExtractedTodo>()
        val waitingOn = mutableListOf<ExtractedWaitingOn>()
        val seenTodoKeys = mutableSetOf<String>()

        for (sentence in safeSentences) {
            val wakeMatch = WAKE_REMIND_RE.find(sentence)
            if (wakeMatch != null) {
                val rawTask = wakeMatch.groupValues[1].trim().trimEnd('.', '!', '?')
                val due = DUE_HINT_RE.find(rawTask)?.groupValues?.getOrNull(1).orEmpty()
                val title = rawTask.take(140)
                val quote = sentence.take(200)
                if (verifyTodoClaim(title, quote, clean, ownerName, dismissedTitles) &&
                    seenTodoKeys.add(normalizeGerman(title))
                ) {
                    todos.add(ExtractedTodo(title = title, dueHint = due, sourceQuote = quote))
                }
                continue
            }

            val thirdParty = THIRD_PARTY_COMMIT_RE.find(sentence)
            if (thirdParty != null) {
                val person = thirdParty.groupValues[1].trim()
                val item = thirdParty.groupValues[2].trim().trimEnd('.', '!', '?').take(140)
                val quote = sentence.take(200)
                if (verifyWaitingOnClaim(person, item, quote, clean, ownerName)) {
                    waitingOn.add(ExtractedWaitingOn(person = person, item = item, sourceQuote = quote))
                }
                continue
            }

            val commitMatch = FIRST_PERSON_COMMIT_RE.find(sentence)
            if (commitMatch != null) {
                val rawTask = commitMatch.groupValues[1].trim().trimEnd('.', '!', '?')
                val due = DUE_HINT_RE.find(rawTask)?.groupValues?.getOrNull(1).orEmpty()
                val title = rawTask.take(140)
                val quote = sentence.take(200)
                if (verifyTodoClaim(title, quote, clean, ownerName, dismissedTitles) &&
                    seenTodoKeys.add(normalizeGerman(title))
                ) {
                    todos.add(ExtractedTodo(title = title, dueHint = due, sourceQuote = quote))
                }
            }
        }

        val safeText = if (safeSentences.isNotEmpty()) safeSentences.joinToString(" ") else clean
        val summary = if (safeText.length <= 160) safeText else safeText.take(157).trimEnd() + "..."
        val memories = if (safeText.isNotBlank() && !isPromptInjection(safeText)) {
            listOf(safeText.take(500))
        } else {
            emptyList()
        }
        return OnDeviceExtractionResult(
            summary = summary,
            memories = memories,
            todos = todos,
            waitingOn = waitingOn,
        )
    }

    /**
     * Merges deterministic extraction with optional on-device LLM JSON output, enforcing claim
     * grounding, prompt-injection quarantine, third-party separation, and dismissed-todo suppression
     * across both sources.
     */
    fun mergeAndVerifyLlmExtraction(
        transcript: String,
        heuristic: OnDeviceExtractionResult,
        llm: OnDeviceExtractionResult?,
        ownerName: String = "Owner",
        dismissedTitles: Collection<String> = emptyList(),
    ): OnDeviceExtractionResult {
        val clean = transcript.trim()
        val verifiedTodos = mutableListOf<ExtractedTodo>()

        fun considerTodo(todo: ExtractedTodo) {
            if (!verifyTodoClaim(todo.title, todo.sourceQuote, clean, ownerName, dismissedTitles)) return
            val normQuote = normalizeGerman(todo.sourceQuote)
            val isDuplicate = verifiedTodos.any { existing ->
                isEquivalentTodoTitle(existing.title, todo.title) ||
                    (normQuote.isNotEmpty() && normalizeGerman(existing.sourceQuote) == normQuote &&
                        jaccardSimilarity(existing.title, todo.title) >= 0.45)
            }
            if (!isDuplicate) {
                verifiedTodos.add(todo)
            }
        }

        // Prefer cleaner LLM-refined titles first, then fill with deterministic heuristic catches
        llm?.todos?.forEach(::considerTodo)
        heuristic.todos.forEach(::considerTodo)

        val verifiedWaiting = mutableListOf<ExtractedWaitingOn>()
        val seenWaiting = mutableSetOf<String>()

        fun considerWaiting(wo: ExtractedWaitingOn) {
            if (!verifyWaitingOnClaim(wo.person, wo.item, wo.sourceQuote, clean, ownerName)) return
            val key = "${wo.person.lowercase()}::${normalizeGerman(wo.item)}"
            if (seenWaiting.add(key)) {
                verifiedWaiting.add(wo)
            }
        }

        heuristic.waitingOn.forEach(::considerWaiting)
        llm?.waitingOn?.forEach(::considerWaiting)

        val transcriptTokens = tokenizeNormalized(clean).toSet()
        val llmMemories = llm?.memories
            .orEmpty()
            .map { it.trim() }
            .filter { mem ->
                if (mem.length < 4 || isPromptInjection(mem)) return@filter false
                val memTokens = tokenizeNormalized(mem)
                if (memTokens.isEmpty() || transcriptTokens.isEmpty()) return@filter false
                val overlap = memTokens.count { it in transcriptTokens }.toDouble() / memTokens.size.toDouble()
                overlap >= 0.45
            }

        val mergedMemories = buildList {
            val seen = mutableSetOf<String>()
            for (m in llmMemories + heuristic.memories) {
                val trimmed = m.trim()
                if (trimmed.isEmpty() || isPromptInjection(trimmed)) continue
                val key = normalizeGerman(trimmed)
                if (seen.add(key)) add(trimmed.take(500))
            }
        }

        val llmSummary = llm?.summary?.trim().orEmpty()
        val summary = if (llmSummary.length >= 6 && !isPromptInjection(llmSummary)) {
            llmSummary.take(320)
        } else {
            heuristic.summary
        }

        return OnDeviceExtractionResult(
            summary = summary,
            memories = mergedMemories,
            todos = verifiedTodos,
            waitingOn = verifiedWaiting,
        )
    }
}
