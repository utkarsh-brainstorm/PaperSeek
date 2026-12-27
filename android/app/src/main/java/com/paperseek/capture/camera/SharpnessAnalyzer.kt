package com.paperseek.capture.camera

import android.graphics.Bitmap
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import kotlin.math.abs

data class FrameQuality(
    val sharpnessScore: Double,
    val motionDelta: Double,
    val isSteadyAndSharp: Boolean
)

/**
 * Fast <2ms real-time Y-plane Laplacian variance + frame-to-frame motion analyzer
 * to guide users and select the least blurry/shaken shot.
 */
class SharpnessAnalyzer(
    private val onQualityUpdate: (FrameQuality) -> Unit
) : ImageAnalysis.Analyzer {

    private var prevGrid: IntArray? = null

    @Volatile
    var latestQuality: FrameQuality = FrameQuality(0.0, 0.0, false)
        private set

    override fun analyze(image: ImageProxy) {
        try {
            val yPlane = image.planes[0]
            val buf = yPlane.buffer
            val rowStride = yPlane.rowStride
            val width = image.width
            val height = image.height

            // Analyze central 60% ROI where document sits, striding by 3px for <2ms latency
            val xStart = (width * 0.20).toInt().coerceAtLeast(2)
            val xEnd = (width * 0.80).toInt().coerceAtMost(width - 3)
            val yStart = (height * 0.20).toInt().coerceAtLeast(2)
            val yEnd = (height * 0.80).toInt().coerceAtMost(height - 3)

            var sum = 0.0
            var sumSq = 0.0
            var count = 0

            val step = 3
            var y = yStart
            while (y < yEnd) {
                val rowOff = y * rowStride
                val upOff = (y - 1) * rowStride
                val downOff = (y + 1) * rowStride
                var x = xStart
                while (x < xEnd) {
                    val c = buf.get(rowOff + x).toInt() and 0xFF
                    val t = buf.get(upOff + x).toInt() and 0xFF
                    val b = buf.get(downOff + x).toInt() and 0xFF
                    val l = buf.get(rowOff + x - 1).toInt() and 0xFF
                    val r = buf.get(rowOff + x + 1).toInt() and 0xFF
                    val lap = (4 * c - t - b - l - r).toDouble()
                    sum += lap
                    sumSq += lap * lap
                    count++
                    x += step
                }
                y += step
            }

            val variance = if (count > 0) {
                val mean = sum / count
                (sumSq / count) - (mean * mean)
            } else 0.0

            // Fast 16x16 grid motion-shake delta
            val grid = IntArray(256)
            var idx = 0
            for (gy in 0 until 16) {
                val py = ((gy + 0.5) / 16.0 * height).toInt().coerceIn(0, height - 1)
                val rOff = py * rowStride
                for (gx in 0 until 16) {
                    val px = ((gx + 0.5) / 16.0 * width).toInt().coerceIn(0, width - 1)
                    grid[idx++] = buf.get(rOff + px).toInt() and 0xFF
                }
            }

            var motion = 0.0
            val prev = prevGrid
            if (prev != null) {
                var diffSum = 0L
                for (i in grid.indices) {
                    diffSum += abs(grid[i] - prev[i])
                }
                motion = diffSum.toDouble() / grid.size
            }
            prevGrid = grid

            val steady = motion < 6.5 && variance >= 22.0
            val fq = FrameQuality(
                sharpnessScore = variance,
                motionDelta = motion,
                isSteadyAndSharp = steady
            )
            latestQuality = fq
            onQualityUpdate(fq)
        } finally {
            image.close()
        }
    }

    companion object {
        /**
         * Fast full-bitmap central Laplacian sharpness score used to pick the best shot
         * between burst captures. Subsamples to ~1000px for speed.
         */
        fun scoreBitmapSharpness(bitmap: Bitmap): Double {
            val scale = minOf(1.0, 960.0 / maxOf(bitmap.width, bitmap.height).toDouble())
            val work = if (scale < 0.99) {
                Bitmap.createScaledBitmap(
                    bitmap,
                    maxOf(64, (bitmap.width * scale).toInt()),
                    maxOf(64, (bitmap.height * scale).toInt()),
                    false
                )
            } else bitmap

            val w = work.width
            val h = work.height
            val pixels = IntArray(w * h)
            work.getPixels(pixels, 0, w, 0, 0, w, h)
            if (work !== bitmap) work.recycle()

            val xStart = (w * 0.15).toInt().coerceAtLeast(1)
            val xEnd = (w * 0.85).toInt().coerceAtMost(w - 2)
            val yStart = (h * 0.15).toInt().coerceAtLeast(1)
            val yEnd = (h * 0.85).toInt().coerceAtMost(h - 2)

            fun luma(px: Int): Int {
                val r = (px shr 16) and 0xFF
                val g = (px shr 8) and 0xFF
                val b = px and 0xFF
                return (77 * r + 150 * g + 29 * b) shr 8
            }

            var sum = 0.0
            var sumSq = 0.0
            var count = 0
            var y = yStart
            while (y < yEnd) {
                val row = y * w
                var x = xStart
                while (x < xEnd) {
                    val c = luma(pixels[row + x])
                    val t = luma(pixels[row - w + x])
                    val b = luma(pixels[row + w + x])
                    val l = luma(pixels[row + x - 1])
                    val r = luma(pixels[row + x + 1])
                    val lap = (4 * c - t - b - l - r).toDouble()
                    sum += lap
                    sumSq += lap * lap
                    count++
                    x += 2
                }
                y += 2
            }
            if (count == 0) return 0.0
            val mean = sum / count
            return ((sumSq / count) - (mean * mean)).coerceAtLeast(0.0)
        }
    }
}
