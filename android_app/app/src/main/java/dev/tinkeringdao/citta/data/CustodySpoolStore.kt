package dev.tinkeringdao.citta.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

@Serializable
data class SpooledRingBatch(
    val spoolId: Long,
    val deviceId: String,
    val ringId: Long,
    val startSeq: Long,
    val endSeq: Long,
    val firmwareRevision: String,
    val connectUtc: Long,
    val uptimeSec: Int,
    val recordsB64: List<String>,
    val createdUtc: Long,
)

/**
 * Crash-safe WAL SQLite phone spool for 444-byte Omi CV1 SD NAND ring custody batches.
 *
 * Durability invariant:
 * 1. A drained BLE SD batch is ALWAYS committed to SQLite BEFORE `CMD_RING_ADVANCE`
 *    (`0x12`/`0x15`) is sent to the pendant.
 * 2. A spooled batch is deleted strictly AFTER the paired Citta Node returns HTTP 2xx ACK
 *    from `POST /v1/audio/ring-batch`.
 */
class CustodySpoolStore(context: Context) : SQLiteOpenHelper(
    context.applicationContext,
    DB_NAME,
    null,
    DB_VERSION,
) {
    private val json = Json { ignoreUnknownKeys = true }

    override fun onConfigure(db: SQLiteDatabase) {
        super.onConfigure(db)
        db.enableWriteAheadLogging()
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS custody_spool (
                spool_id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                ring_id INTEGER NOT NULL,
                start_seq INTEGER NOT NULL,
                end_seq INTEGER NOT NULL,
                firmware_revision TEXT NOT NULL,
                connect_utc INTEGER NOT NULL,
                uptime_sec INTEGER NOT NULL,
                records_b64_json TEXT NOT NULL,
                created_utc INTEGER NOT NULL
            );
            """.trimIndent(),
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

    @Synchronized
    fun enqueueBatch(
        deviceId: String,
        ringId: Long,
        startSeq: Long,
        endSeq: Long,
        firmwareRevision: String,
        connectUtc: Long,
        uptimeSec: Int,
        recordsB64: List<String>,
    ): Long {
        val values = ContentValues().apply {
            put("device_id", deviceId.ifBlank { "omi-cv1" })
            put("ring_id", ringId)
            put("start_seq", startSeq)
            put("end_seq", endSeq)
            put("firmware_revision", firmwareRevision)
            put("connect_utc", connectUtc)
            put("uptime_sec", uptimeSec)
            put("records_b64_json", json.encodeToString(recordsB64))
            put("created_utc", System.currentTimeMillis() / 1000L)
        }
        return writableDatabase.insertOrThrow("custody_spool", null, values)
    }

    @Synchronized
    fun listPending(limit: Int = 10): List<SpooledRingBatch> {
        val out = mutableListOf<SpooledRingBatch>()
        readableDatabase.rawQuery(
            """
            SELECT spool_id, device_id, ring_id, start_seq, end_seq, firmware_revision, connect_utc, uptime_sec, records_b64_json, created_utc
            FROM custody_spool
            ORDER BY spool_id ASC
            LIMIT ?
            """.trimIndent(),
            arrayOf(limit.toString()),
        ).use { cursor ->
            while (cursor.moveToNext()) {
                val recs = runCatching {
                    json.decodeFromString<List<String>>(cursor.getString(8))
                }.getOrDefault(emptyList())
                out.add(
                    SpooledRingBatch(
                        spoolId = cursor.getLong(0),
                        deviceId = cursor.getString(1),
                        ringId = cursor.getLong(2),
                        startSeq = cursor.getLong(3),
                        endSeq = cursor.getLong(4),
                        firmwareRevision = cursor.getString(5),
                        connectUtc = cursor.getLong(6),
                        uptimeSec = cursor.getInt(7),
                        recordsB64 = recs,
                        createdUtc = cursor.getLong(9),
                    ),
                )
            }
        }
        return out
    }

    @Synchronized
    fun countPending(): Int {
        readableDatabase.rawQuery("SELECT COUNT(*) FROM custody_spool", null).use { cursor ->
            return if (cursor.moveToFirst()) cursor.getInt(0) else 0
        }
    }

    @Synchronized
    fun deleteBatch(spoolId: Long) {
        writableDatabase.delete("custody_spool", "spool_id = ?", arrayOf(spoolId.toString()))
    }

    companion object {
        private const val DB_NAME = "citta_custody_spool.db"
        private const val DB_VERSION = 1
    }
}
