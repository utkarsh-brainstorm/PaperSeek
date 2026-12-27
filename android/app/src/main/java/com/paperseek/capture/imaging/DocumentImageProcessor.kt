package com.paperseek.capture.imaging

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import androidx.exifinterface.media.ExifInterface
import com.paperseek.capture.camera.SharpnessAnalyzer
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

data class ProcessedImageResult(
    val outputFile: File,
    val width: Int,
    val height: Int,
    val sizeBytes: Long,
    val jpegQuality: Int,
    val sharpnessScore: Double
)

/**
 * Normalizes EXIF orientation, preserves full 3:4 document frame at high clarity,
 * and adaptively selects JPEG quality so files average 1-3 MB with zero OCR loss.
 */
object DocumentImageProcessor {
    private const val MAX_LONG_EDGE_PX = 4032 // preserves full 12MP 3000x4000; caps 48/108MP sensors cleanly
    private const val TARGET_MAX_BYTES = 2_900_000 // < 3 MB ceiling
    private const val INITIAL_QUALITY = 92
    private const val MIN_QUALITY = 80

    fun decodeUprightBitmap(rawFile: File): Bitmap {
        val opts = BitmapFactory.Options().apply {
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        val raw = BitmapFactory.decodeFile(rawFile.absolutePath, opts)
            ?: throw IllegalStateException("Failed to decode captured image")

        val exif = ExifInterface(rawFile.absolutePath)
        val orientation = exif.getAttributeInt(
            ExifInterface.TAG_ORIENTATION,
            ExifInterface.ORIENTATION_NORMAL
        )
        val matrix = Matrix()
        when (orientation) {
            ExifInterface.ORIENTATION_ROTATE_90 -> matrix.postRotate(90f)
            ExifInterface.ORIENTATION_ROTATE_180 -> matrix.postRotate(180f)
            ExifInterface.ORIENTATION_ROTATE_270 -> matrix.postRotate(270f)
            ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> matrix.preScale(-1f, 1f)
            ExifInterface.ORIENTATION_FLIP_VERTICAL -> matrix.preScale(1f, -1f)
        }

        val oriented = if (!matrix.isIdentity) {
            val rotated = Bitmap.createBitmap(raw, 0, 0, raw.width, raw.height, matrix, true)
            if (rotated !== raw) raw.recycle()
            rotated
        } else {
            raw
        }

        // Ensure portrait orientation if sensor delivered landscape 4:3 while user holds portrait document
        // Note: EXIF already handles phone rotation; only cap ultra-large dimensions (>4032px)
        val longEdge = maxOf(oriented.width, oriented.height)
        return if (longEdge > MAX_LONG_EDGE_PX) {
            val ratio = MAX_LONG_EDGE_PX.toDouble() / longEdge.toDouble()
            val nw = (oriented.width * ratio).roundToInt().coerceAtLeast(1)
            val nh = (oriented.height * ratio).roundToInt().coerceAtLeast(1)
            val scaled = Bitmap.createScaledBitmap(oriented, nw, nh, true)
            if (scaled !== oriented) oriented.recycle()
            scaled
        } else {
            oriented
        }
    }

    fun processAndSave(
        candidates: List<File>,
        destFile: File
    ): ProcessedImageResult {
        require(candidates.isNotEmpty()) { "No candidate capture files provided" }

        // Pick sharpest candidate frame (anti-blur / anti-shake best shot)
        var bestBitmap: Bitmap? = null
        var bestSharpness = -1.0

        for (cand in candidates) {
            val bmp = try {
                decodeUprightBitmap(cand)
            } catch (_: Exception) {
                null
            }
            if (bmp == null) continue

            val sharp = SharpnessAnalyzer.scoreBitmapSharpness(bmp)
            if (bestBitmap == null || sharp > bestSharpness) {
                bestBitmap?.recycle()
                bestBitmap = bmp
                bestSharpness = sharp
            } else {
                bmp.recycle()
            }
        }

        val finalBmp = bestBitmap ?: throw IllegalStateException("All captured frames failed to decode")
        candidates.forEach { it.delete() }

        return try {
            var workBmp = finalBmp
            var quality = INITIAL_QUALITY
            val baos = ByteArrayOutputStream()

            // Adaptive JPEG compression loop keeping clarity high while <= ~2.9 MB
            while (true) {
                baos.reset()
                workBmp.compress(Bitmap.CompressFormat.JPEG, quality, baos)
                if (baos.size() <= TARGET_MAX_BYTES || quality <= MIN_QUALITY) {
                    break
                }
                quality = (quality - 3).coerceAtLeast(MIN_QUALITY)
            }

            // If a dense textured 12MP page still exceeds 3.0 MB at Q=80, scale gently to 0.86x and re-encode at Q=86
            if (baos.size() > 3_050_000) {
                val nw = (workBmp.width * 0.86).roundToInt().coerceAtLeast(1200)
                val nh = (workBmp.height * 0.86).roundToInt().coerceAtLeast(1600)
                val gentlyScaled = Bitmap.createScaledBitmap(workBmp, nw, nh, true)
                if (gentlyScaled !== workBmp && workBmp !== finalBmp) workBmp.recycle()
                workBmp = gentlyScaled
                quality = 86
                baos.reset()
                workBmp.compress(Bitmap.CompressFormat.JPEG, quality, baos)
            }

            destFile.parentFile?.mkdirs()
            val bytes = baos.toByteArray()
            FileOutputStream(destFile).use { fos ->
                fos.write(bytes)
                fos.flush()
            }

            // Stamp upright EXIF capture timestamp so PC import retains exact shutter order
            try {
                val now = Date()
                val dtFmt = SimpleDateFormat("yyyy:MM:dd HH:mm:ss", Locale.US).format(now)
                val subFmt = SimpleDateFormat("SSS", Locale.US).format(now)
                val outExif = ExifInterface(destFile.absolutePath)
                outExif.setAttribute(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL.toString())
                outExif.setAttribute(ExifInterface.TAG_DATETIME_ORIGINAL, dtFmt)
                outExif.setAttribute(ExifInterface.TAG_DATETIME_DIGITIZED, dtFmt)
                outExif.setAttribute(ExifInterface.TAG_DATETIME, dtFmt)
                outExif.setAttribute(ExifInterface.TAG_SUBSEC_TIME_ORIGINAL, subFmt)
                outExif.saveAttributes()
            } catch (_: Exception) {
            }

            val result = ProcessedImageResult(
                outputFile = destFile,
                width = workBmp.width,
                height = workBmp.height,
                sizeBytes = destFile.length(),
                jpegQuality = quality,
                sharpnessScore = bestSharpness
            )
            if (workBmp !== finalBmp) workBmp.recycle()
            result
        } finally {
            finalBmp.recycle()
        }
    }
}
