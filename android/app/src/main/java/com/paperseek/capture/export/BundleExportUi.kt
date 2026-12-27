package com.paperseek.capture.export

import android.content.Intent
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.paperseek.capture.R
import com.paperseek.capture.model.CaptureSession
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Shared ZIP export workflow for MainActivity and SessionReviewActivity:
 * displays a live determinate progress bar ("Zipping X / Y images") and after packing,
 * presents explicit choices to either Download to Downloads folder or Share the ZIP.
 */
object BundleExportUi {

    fun startExportFlow(
        activity: AppCompatActivity,
        session: CaptureSession,
        onComplete: (() -> Unit)? = null
    ) {
        val totalPages = session.totalPages()
        if (totalPages == 0) {
            Toast.makeText(activity, "Capture at least one page first", Toast.LENGTH_SHORT).show()
            onComplete?.invoke()
            return
        }

        val container = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(56, 36, 56, 32)
        }
        val tvStatus = TextView(activity).apply {
            text = "Zipping 0 / $totalPages images..."
            textSize = 14f
            setTextColor(activity.getColor(R.color.ps_text_primary))
        }
        val tvDetail = TextView(activity).apply {
            text = "Preparing bundle..."
            textSize = 12f
            setTextColor(activity.getColor(R.color.ps_text_secondary))
            setPadding(0, 8, 0, 20)
        }
        val progressBar = ProgressBar(
            activity,
            null,
            android.R.attr.progressBarStyleHorizontal
        ).apply {
            isIndeterminate = false
            max = totalPages
            progress = 0
        }
        container.addView(tvStatus)
        container.addView(tvDetail)
        container.addView(progressBar)

        val progressDialog = AlertDialog.Builder(activity)
            .setTitle("Creating PaperSeek Bundle")
            .setView(container)
            .setCancelable(false)
            .create()
        progressDialog.show()

        activity.lifecycleScope.launch {
            try {
                val exported = withContext(Dispatchers.IO) {
                    BundleExporter.createBundleZip(activity, session) { done, total, label ->
                        activity.runOnUiThread {
                            progressBar.max = total
                            progressBar.progress = done
                            val pct = if (total > 0) (done * 100) / total else 0
                            tvStatus.text = "Zipping $done / $total images ($pct%)"
                            tvDetail.text = label
                        }
                    }
                }
                if (!activity.isFinishing && !activity.isDestroyed) {
                    progressDialog.dismiss()
                    showPostZipActionDialog(activity, exported, onComplete)
                }
            } catch (exc: Exception) {
                if (!activity.isFinishing && !activity.isDestroyed) {
                    progressDialog.dismiss()
                    Toast.makeText(activity, "Export failed: ${exc.message}", Toast.LENGTH_LONG).show()
                }
                onComplete?.invoke()
            }
        }
    }

    private fun showPostZipActionDialog(
        activity: AppCompatActivity,
        exported: ExportedBundle,
        onComplete: (() -> Unit)?
    ) {
        val mb = String.format("%.2f MB", exported.sizeBytes / (1024.0 * 1024.0))
        AlertDialog.Builder(activity)
            .setTitle("ZIP Bundle Ready ($mb)")
            .setMessage(
                "${exported.zipFile.name}\n${exported.totalPages} image(s) packed in capture order.\n\nChoose an action:"
            )
            .setPositiveButton("Download to Downloads") { _, _ ->
                activity.lifecycleScope.launch {
                    try {
                        val savedPath = withContext(Dispatchers.IO) {
                            BundleExporter.saveZipToDownloads(activity, exported.zipFile)
                        }
                        Toast.makeText(activity, "Saved to $savedPath", Toast.LENGTH_LONG).show()
                    } catch (exc: Exception) {
                        Toast.makeText(activity, exc.message, Toast.LENGTH_LONG).show()
                    } finally {
                        onComplete?.invoke()
                    }
                }
            }
            .setNeutralButton("Share ZIP") { _, _ ->
                val shareIntent = Intent(Intent.ACTION_SEND).apply {
                    type = "application/zip"
                    putExtra(Intent.EXTRA_STREAM, exported.shareUri)
                    putExtra(Intent.EXTRA_SUBJECT, "PaperSeek Scan Bundle (${exported.totalPages} pages)")
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                activity.startActivity(Intent.createChooser(shareIntent, "Share PaperSeek Bundle"))
                onComplete?.invoke()
            }
            .setNegativeButton("Close") { _, _ ->
                onComplete?.invoke()
            }
            .setOnCancelListener {
                onComplete?.invoke()
            }
            .show()
    }
}
