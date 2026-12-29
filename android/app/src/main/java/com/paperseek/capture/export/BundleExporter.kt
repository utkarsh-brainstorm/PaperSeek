package com.paperseek.capture.export

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import com.paperseek.capture.model.CaptureMode
import com.paperseek.capture.model.CaptureSession
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

data class ExportedBundle(
    val zipFile: File,
    val shareUri: Uri,
    val totalPages: Int,
    val sizeBytes: Long
)

object BundleExporter {

    private fun sanitizeName(raw: String): String {
        val cleaned = raw.trim().replace(Regex("[^A-Za-z0-9_\\-\\u0900-\\u097F]+"), "_")
            .trim('_')
        return cleaned.ifBlank { "Cluster" }.take(48)
    }

    /**
     * Build the shareable bundle ZIP in chronological capture order while reporting live
     * per-image progress (done / total) so the UI renders an accurate progress bar.
     */
    fun createBundleZip(
        context: Context,
        session: CaptureSession,
        onProgress: ((done: Int, total: Int, label: String) -> Unit)? = null
    ): ExportedBundle {
        // Order clusters & pages chronologically so desktop import retains capture sequence
        val nonEmptyClusters = session.clusters
            .filter { it.pages.isNotEmpty() }
            .sortedBy { cl -> cl.pages.minOfOrNull { it.timestampIso } ?: cl.createdAtIso }
        require(nonEmptyClusters.isNotEmpty()) { "Capture at least one page before completing." }

        val totalToZip = nonEmptyClusters.sumOf { cl ->
            cl.pages.count { File(it.filePath).exists() }
        }
        require(totalToZip > 0) { "No captured image files found on disk." }

        val stamp = DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss")
            .withZone(ZoneId.systemDefault())
            .format(Instant.now())
        val baseSession = sanitizeName(session.sessionName)
        val zipFilename = "PaperSeek_${baseSession}_${stamp}.zip"

        val exportDir = File(context.cacheDir, "exports").apply { mkdirs() }
        val zipFile = File(exportDir, zipFilename)

        val manifestClusters = JSONArray()
        var processedPages = 0

        onProgress?.invoke(0, totalToZip, "Starting archive...")

        ZipOutputStream(BufferedOutputStream(FileOutputStream(zipFile))).use { zos ->
            // Images are already JPEG-compressed; level 0 (STORED-like / fastest deflate level 1) is fast & clean
            zos.setLevel(1)
            val buf = ByteArray(65536)

            nonEmptyClusters.forEachIndexed { cIdx, cluster ->
                val safeCluster = sanitizeName(cluster.name)
                val folderPrefix = if (session.mode == CaptureMode.MANUAL_CLUSTER) {
                    "clusters/${String.format("%03d", cIdx + 1)}_${safeCluster}"
                } else {
                    "pages"
                }

                val sortedPages = cluster.pages.sortedBy { it.timestampIso }
                val pagesArr = JSONArray()

                sortedPages.forEachIndexed { pIdx, pg ->
                    val src = File(pg.filePath)
                    if (!src.exists()) return@forEachIndexed
                    processedPages++
                    val entryName = if (session.mode == CaptureMode.MANUAL_CLUSTER) {
                        "$folderPrefix/page_${String.format("%03d", pIdx + 1)}.jpg"
                    } else {
                        "$folderPrefix/page_${String.format("%04d", processedPages)}.jpg"
                    }

                    onProgress?.invoke(processedPages - 1, totalToZip, "${cluster.name} · page ${pIdx + 1}")

                    zos.putNextEntry(ZipEntry(entryName))
                    FileInputStream(src).use { fis ->
                        while (true) {
                            val read = fis.read(buf)
                            if (read <= 0) break
                            zos.write(buf, 0, read)
                        }
                    }
                    zos.closeEntry()

                    onProgress?.invoke(processedPages, totalToZip, "${cluster.name} · page ${pIdx + 1}")

                    pagesArr.put(
                        JSONObject().apply {
                            put("file", entryName)
                            put("page_number", pIdx + 1)
                            put("width", pg.width)
                            put("height", pg.height)
                            put("size_bytes", pg.sizeBytes)
                            put("sharpness_score", pg.sharpnessScore)
                            put("jpeg_quality", pg.jpegQuality)
                            put("timestamp_iso", pg.timestampIso)
                            put("verified_doc_type", pg.verifiedDocType.wireName)
                            put("doc_type_locked", true)
                            put("ml_predicted_doc_type", pg.mlPredictedDocType.wireName)
                            put("ml_confidence_pct", pg.mlConfidencePct)
                        }
                    )
                }

                manifestClusters.put(
                    JSONObject().apply {
                        put("id", cluster.id)
                        put("name", cluster.name)
                        put("page_count", pagesArr.length())
                        put("pages", pagesArr)
                    }
                )
            }

            val manifest = JSONObject().apply {
                put("schema_version", "1.0")
                put("app", "paperseek-android")
                put("session_id", session.id)
                put("session_name", session.sessionName)
                put("mode", session.mode.wireName)
                put("created_at", Instant.now().toString())
                put("total_pages", processedPages)
                put("clusters", manifestClusters)
            }

            val manifestBytes = manifest.toString(2).toByteArray(Charsets.UTF_8)
            zos.putNextEntry(ZipEntry("manifest.json"))
            zos.write(manifestBytes)
            zos.closeEntry()
        }

        val shareUri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            zipFile
        )

        return ExportedBundle(
            zipFile = zipFile,
            shareUri = shareUri,
            totalPages = processedPages,
            sizeBytes = zipFile.length()
        )
    }

    fun saveZipToDownloads(context: Context, zipFile: File): String {
        val filename = zipFile.name
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val values = ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, filename)
                    put(MediaStore.Downloads.MIME_TYPE, "application/zip")
                    put(MediaStore.Downloads.RELATIVE_PATH, "${Environment.DIRECTORY_DOWNLOADS}/PaperSeek")
                    put(MediaStore.Downloads.IS_PENDING, 1)
                }
                val resolver = context.contentResolver
                val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                if (uri != null) {
                    resolver.openOutputStream(uri)?.use { out ->
                        FileInputStream(zipFile).use { inp -> inp.copyTo(out) }
                    }
                    values.clear()
                    values.put(MediaStore.Downloads.IS_PENDING, 0)
                    resolver.update(uri, values, null, null)
                    return "Downloads/PaperSeek/$filename"
                }
            }
            @Suppress("DEPRECATION")
            val dlDir = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                "PaperSeek"
            ).apply { mkdirs() }
            val outFile = File(dlDir, filename)
            zipFile.copyTo(outFile, overwrite = true)
            outFile.absolutePath
        } catch (exc: Exception) {
            throw IllegalStateException("Could not save ZIP to Downloads: ${exc.message}", exc)
        }
    }
}
