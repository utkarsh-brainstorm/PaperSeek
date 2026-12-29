package com.paperseek.capture.model

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.UUID

enum class VerifiedDocType(val wireName: String, val shortLabel: String) {
    AADHAR("Aadhar", "Aadhar"),
    SAMAGRA("Samagra", "Samagra"),
    TC("TC", "TC"),
    MARKSHEET("Marksheet", "Marksheet"),
    OTHER("Other", "Other");

    companion object {
        fun fromWire(value: String?): VerifiedDocType {
            val cleaned = value?.trim()?.lowercase() ?: return OTHER
            return entries.firstOrNull {
                it.wireName.lowercase() == cleaned || it.shortLabel.lowercase() == cleaned
            } ?: OTHER
        }
    }
}

enum class CaptureMode(val wireName: String) {
    MANUAL_CLUSTER("manual_cluster"),
    AUTO_INDEX("auto_index");

    companion object {
        fun fromWire(value: String?): CaptureMode {
            return entries.firstOrNull { it.wireName == value } ?: MANUAL_CLUSTER
        }
    }
}

data class CapturedPage(
    val id: String,
    val clusterId: String,
    var clusterName: String,
    val pageNumber: Int,
    val filePath: String,
    val width: Int,
    val height: Int,
    val sizeBytes: Long,
    val sharpnessScore: Double,
    val jpegQuality: Int,
    val timestampIso: String,
    var verifiedDocType: VerifiedDocType = VerifiedDocType.OTHER,
    var mlPredictedDocType: VerifiedDocType = VerifiedDocType.OTHER,
    var mlConfidencePct: Double = 0.0,
    var suggestedStudentName: String? = null
)

data class DocumentCluster(
    val id: String,
    var name: String,
    val createdAtIso: String,
    val pages: MutableList<CapturedPage> = mutableListOf(),
    var studentAadharCaptured: Boolean = false
)

data class CaptureSession(
    val id: String,
    var sessionName: String,
    var mode: CaptureMode,
    val clusters: MutableList<DocumentCluster> = mutableListOf(),
    var activeClusterId: String? = null
) {
    fun activeCluster(): DocumentCluster? {
        return clusters.firstOrNull { it.id == activeClusterId }
    }

    fun totalPages(): Int = clusters.sumOf { it.pages.size }

    fun lastCapturedPage(): CapturedPage? {
        return clusters.flatMap { it.pages }.maxByOrNull { it.timestampIso }
    }
}

object SessionStore {
    private const val SESSION_FILE = "session_state.json"

    fun sessionDir(context: Context): File {
        val dir = File(context.filesDir, "sessions/current")
        if (!dir.exists()) dir.mkdirs()
        return dir
    }

    fun load(context: Context): CaptureSession {
        val file = File(sessionDir(context), SESSION_FILE)
        if (!file.exists()) {
            return newEmptySession(CaptureMode.MANUAL_CLUSTER)
        }
        return try {
            val root = JSONObject(file.readText())
            val clusters = mutableListOf<DocumentCluster>()
            val clArr = root.optJSONArray("clusters") ?: JSONArray()
            for (i in 0 until clArr.length()) {
                val cObj = clArr.getJSONObject(i)
                val pages = mutableListOf<CapturedPage>()
                val pArr = cObj.optJSONArray("pages") ?: JSONArray()
                for (j in 0 until pArr.length()) {
                    val pObj = pArr.getJSONObject(j)
                    val fp = pObj.getString("file_path")
                    if (!File(fp).exists()) continue
                    pages.add(
                        CapturedPage(
                            id = pObj.getString("id"),
                            clusterId = cObj.getString("id"),
                            clusterName = cObj.getString("name"),
                            pageNumber = pObj.getInt("page_number"),
                            filePath = fp,
                            width = pObj.getInt("width"),
                            height = pObj.getInt("height"),
                            sizeBytes = pObj.getLong("size_bytes"),
                            sharpnessScore = pObj.getDouble("sharpness_score"),
                            jpegQuality = pObj.optInt("jpeg_quality", 88),
                            timestampIso = pObj.getString("timestamp_iso"),
                            verifiedDocType = VerifiedDocType.fromWire(pObj.optString("verified_doc_type", "Other")),
                            mlPredictedDocType = VerifiedDocType.fromWire(pObj.optString("ml_predicted_doc_type", "Other")),
                            mlConfidencePct = pObj.optDouble("ml_confidence_pct", 0.0),
                            suggestedStudentName = pObj.optString("suggested_student_name", "").ifBlank { null }
                        )
                    )
                }
                clusters.add(
                    DocumentCluster(
                        id = cObj.getString("id"),
                        name = cObj.getString("name"),
                        createdAtIso = cObj.optString("created_at", Instant.now().toString()),
                        pages = pages,
                        studentAadharCaptured = cObj.optBoolean(
                            "student_aadhar_captured",
                            pages.any { it.verifiedDocType == VerifiedDocType.AADHAR || it.mlPredictedDocType == VerifiedDocType.AADHAR }
                        )
                    )
                )
            }
            CaptureSession(
                id = root.optString("id", UUID.randomUUID().toString()),
                sessionName = root.optString("session_name", "PaperSeek_Batch"),
                mode = CaptureMode.fromWire(root.optString("mode")),
                clusters = clusters,
                activeClusterId = root.optString("active_cluster_id", "").ifBlank { null }
            )
        } catch (_: Exception) {
            newEmptySession(CaptureMode.MANUAL_CLUSTER)
        }
    }

    fun save(context: Context, session: CaptureSession) {
        val root = JSONObject().apply {
            put("id", session.id)
            put("session_name", session.sessionName)
            put("mode", session.mode.wireName)
            put("active_cluster_id", session.activeClusterId ?: "")
            val clArr = JSONArray()
            for (cl in session.clusters) {
                val cObj = JSONObject().apply {
                    put("id", cl.id)
                    put("name", cl.name)
                    put("created_at", cl.createdAtIso)
                    put("student_aadhar_captured", cl.studentAadharCaptured)
                    val pArr = JSONArray()
                    for (pg in cl.pages) {
                        pArr.put(
                            JSONObject().apply {
                                put("id", pg.id)
                                put("page_number", pg.pageNumber)
                                put("file_path", pg.filePath)
                                put("width", pg.width)
                                put("height", pg.height)
                                put("size_bytes", pg.sizeBytes)
                                put("sharpness_score", pg.sharpnessScore)
                                put("jpeg_quality", pg.jpegQuality)
                                put("timestamp_iso", pg.timestampIso)
                                put("verified_doc_type", pg.verifiedDocType.wireName)
                                put("ml_predicted_doc_type", pg.mlPredictedDocType.wireName)
                                put("ml_confidence_pct", pg.mlConfidencePct)
                                put("suggested_student_name", pg.suggestedStudentName ?: "")
                            }
                        )
                    }
                    put("pages", pArr)
                }
                clArr.put(cObj)
            }
            put("clusters", clArr)
        }
        File(sessionDir(context), SESSION_FILE).writeText(root.toString(2))
    }

    fun clear(context: Context, mode: CaptureMode): CaptureSession {
        sessionDir(context).listFiles()?.forEach { it.deleteRecursively() }
        val fresh = newEmptySession(mode)
        save(context, fresh)
        return fresh
    }

    private fun newEmptySession(mode: CaptureMode): CaptureSession {
        return CaptureSession(
            id = UUID.randomUUID().toString(),
            sessionName = "Scan_Batch",
            mode = mode
        )
    }
}
