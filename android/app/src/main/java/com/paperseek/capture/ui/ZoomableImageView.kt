package com.paperseek.capture.ui

import android.content.Context
import android.graphics.Matrix
import android.graphics.PointF
import android.util.AttributeSet
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import androidx.appcompat.widget.AppCompatImageView
import kotlin.math.min

/**
 * Interactive pinch-in/out & pan ImageView for inspecting captured pages in SessionReviewActivity.
 */
class ZoomableImageView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : AppCompatImageView(context, attrs, defStyleAttr) {

    private val drawMatrix = Matrix()
    private val matrixValues = FloatArray(9)

    private var baseScale = 1f
    private var currentScaleFactor = 1f
    private val minFactor = 1f
    private val maxFactor = 5f

    private var initialized = false
    private val lastTouch = PointF()
    private var isDragging = false

    private val scaleDetector = ScaleGestureDetector(
        context,
        object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
            override fun onScale(detector: ScaleGestureDetector): Boolean {
                val targetFactor = (currentScaleFactor * detector.scaleFactor).coerceIn(minFactor, maxFactor)
                val delta = targetFactor / currentScaleFactor
                currentScaleFactor = targetFactor
                drawMatrix.postScale(delta, delta, detector.focusX, detector.focusY)
                constrainTranslation()
                imageMatrix = drawMatrix
                return true
            }
        }
    )

    private val gestureDetector = GestureDetector(
        context,
        object : GestureDetector.SimpleOnGestureListener() {
            override fun onDoubleTap(e: MotionEvent): Boolean {
                val target = if (currentScaleFactor > 1.4f) 1f else 2.5f
                val delta = target / currentScaleFactor
                currentScaleFactor = target
                drawMatrix.postScale(delta, delta, e.x, e.y)
                constrainTranslation()
                imageMatrix = drawMatrix
                return true
            }
        }
    )

    init {
        scaleType = ScaleType.MATRIX
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        super.onLayout(changed, left, top, right, bottom)
        if (changed || !initialized) {
            fitCenterBase()
        }
    }

    private fun fitCenterBase() {
        val d = drawable ?: return
        val vw = (width - paddingLeft - paddingRight).toFloat()
        val vh = (height - paddingTop - paddingBottom).toFloat()
        val dw = d.intrinsicWidth.toFloat()
        val dh = d.intrinsicHeight.toFloat()
        if (vw <= 0f || vh <= 0f || dw <= 0f || dh <= 0f) return

        baseScale = min(vw / dw, vh / dh)
        currentScaleFactor = 1f
        val dx = (vw - dw * baseScale) / 2f + paddingLeft
        val dy = (vh - dh * baseScale) / 2f + paddingTop

        drawMatrix.reset()
        drawMatrix.postScale(baseScale, baseScale)
        drawMatrix.postTranslate(dx, dy)
        imageMatrix = drawMatrix
        initialized = true
    }

    private fun constrainTranslation() {
        val d = drawable ?: return
        drawMatrix.getValues(matrixValues)
        val scale = matrixValues[Matrix.MSCALE_X]
        val transX = matrixValues[Matrix.MTRANS_X]
        val transY = matrixValues[Matrix.MTRANS_Y]

        val contentW = d.intrinsicWidth * scale
        val contentH = d.intrinsicHeight * scale
        val vw = width.toFloat()
        val vh = height.toFloat()

        val fixX = when {
            contentW <= vw -> (vw - contentW) / 2f - transX
            transX > 0f -> -transX
            transX + contentW < vw -> vw - (transX + contentW)
            else -> 0f
        }
        val fixY = when {
            contentH <= vh -> (vh - contentH) / 2f - transY
            transY > 0f -> -transY
            transY + contentH < vh -> vh - (transY + contentH)
            else -> 0f
        }
        if (fixX != 0f || fixY != 0f) {
            drawMatrix.postTranslate(fixX, fixY)
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        scaleDetector.onTouchEvent(event)
        gestureDetector.onTouchEvent(event)

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                lastTouch.set(event.x, event.y)
                isDragging = true
                parent?.requestDisallowInterceptTouchEvent(currentScaleFactor > 1.02f)
            }
            MotionEvent.ACTION_POINTER_DOWN -> {
                parent?.requestDisallowInterceptTouchEvent(true)
            }
            MotionEvent.ACTION_MOVE -> {
                if (!scaleDetector.isInProgress && isDragging && currentScaleFactor > 1.02f) {
                    val dx = event.x - lastTouch.x
                    val dy = event.y - lastTouch.y
                    drawMatrix.postTranslate(dx, dy)
                    constrainTranslation()
                    imageMatrix = drawMatrix
                    lastTouch.set(event.x, event.y)
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                isDragging = false
            }
        }
        return true
    }
}
