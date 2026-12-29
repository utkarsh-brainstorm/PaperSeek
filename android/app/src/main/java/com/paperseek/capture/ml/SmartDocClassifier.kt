package com.paperseek.capture.ml

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.TextRecognizer
import com.google.mlkit.vision.text.devanagari.DevanagariTextRecognizerOptions
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import com.paperseek.capture.model.VerifiedDocType
import kotlinx.coroutines.suspendCancellableCoroutine
import org.json.JSONObject
import java.io.File
import java.nio.FloatBuffer
import kotlin.coroutines.resume
import kotlin.math.exp
import kotlin.math.max

data class SmartScanAnalysis(
    val ocrText: String,
    val docType: VerifiedDocType,
    val confidencePct: Double,
    val suggestedStudentName: String?
)

/**
 * Lightweight on-device OCR (ML Kit Hindi+English) + ONNX 4-class Classifier
 * + Aadhar Student Name Suggester. Designed to finish in ~150-300 ms per captured page.
 */
object SmartDocClassifier {

    private var ortEnv: OrtEnvironment? = null
    private var ortSession: OrtSession? = null
    private var classes: List<String> = listOf("Aadhar", "TC", "Samagra", "Marksheet")
    private var structOffset: Int = DocumentFeaturizer.WORD_HASH_DIM + DocumentFeaturizer.CHAR_HASH_DIM
    private var structMean: FloatArray = FloatArray(0)
    private var structStd: FloatArray = FloatArray(0)
    private var temperature: Float = 1.0f
    private var loadAttempted: Boolean = false

    private val devRecognizer: TextRecognizer by lazy {
        TextRecognition.getClient(DevanagariTextRecognizerOptions.Builder().build())
    }
    private val latinRecognizer: TextRecognizer by lazy {
        TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
    }

    private val AADHAR_BOILERPLATE = Regex(
        "government\\s*of\\s*india|भारत\\s*सरकार|unique\\s*identification|uidai|भारतीय\\s*विशिष्ट|" +
            "मेरा\\s*आधार|मेरी\\s*पहचान|your\\s*aadhaar|आधार\\s*क्रमांक|enrol|नामांकन|address|पता|" +
            "c/o|s/o|d/o|w/o|to,?|signature|valid|download|issue\\s*date|print\\s*date|" +
            "madhya\\s*pradesh|dewas|kannod|khategaon|help|1947|www\\.|father|mother|पिता|माता|" +
            "husband|wife|roll\\s*no|samagra|समग्र|dise|scholar|mobile|mob\\b|information|सूचना",
        RegexOption.IGNORE_CASE
    )
    private val DOB_LINE_REGEX = Regex(
        "(?:dob|d0b|d\\.o\\.b|जन्म\\s*तिथि|year\\s*of\\s*birth|yob)[^0-9]{0,14}(?:\\d{1,2}[/\\-.]\\d{1,2}[/\\-.]\\d{4}|\\d{4})",
        RegexOption.IGNORE_CASE
    )
    private val FULL_DATE_REGEX = Regex("\\b\\d{2}[/\\-]\\d{2}[/\\-](?:19\\d\\d|20[01]\\d|202[0-2])\\b")

    @Synchronized
    private fun ensureOnnxLoaded(context: Context): Boolean {
        if (ortSession != null) return true
        if (loadAttempted) return false
        loadAttempted = true
        return try {
            val onnxBytes = context.assets.open("doc_classifier.onnx").use { it.readBytes() }
            val metaText = context.assets.open("doc_classifier_meta.json").bufferedReader().use { it.readText() }
            val meta = JSONObject(metaText)

            val clsArr = meta.optJSONArray("classes")
            if (clsArr != null) {
                classes = (0 until clsArr.length()).map { clsArr.getString(it) }
            }
            structOffset = meta.optInt("struct_offset", structOffset)
            temperature = meta.optDouble("temperature", 1.0).toFloat().coerceAtLeast(0.05f)

            meta.optJSONArray("struct_mean")?.let { arr ->
                structMean = FloatArray(arr.length()) { i -> arr.getDouble(i).toFloat() }
            }
            meta.optJSONArray("struct_std")?.let { arr ->
                structStd = FloatArray(arr.length()) { i -> arr.getDouble(i).toFloat() }
            }

            val env = OrtEnvironment.getEnvironment()
            ortEnv = env
            ortSession = env.createSession(onnxBytes, OrtSession.SessionOptions())
            true
        } catch (_: Exception) {
            false
        }
    }

    private suspend fun recognizeBitmap(recognizer: TextRecognizer, bmp: Bitmap): String =
        suspendCancellableCoroutine { cont ->
            val img = InputImage.fromBitmap(bmp, 0)
            recognizer.process(img)
                .addOnSuccessListener { result ->
                    if (cont.isActive) cont.resume(result.text ?: "")
                }
                .addOnFailureListener {
                    if (cont.isActive) cont.resume("")
                }
        }

    private fun decodeForFastOcr(file: File): Bitmap? {
        if (!file.exists()) return null
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.absolutePath, bounds)
        val maxDim = max(bounds.outWidth, bounds.outHeight)
        var sample = 1
        while (maxDim / sample > 1400) {
            sample *= 2
        }
        val opts = BitmapFactory.Options().apply { inSampleSize = sample }
        return BitmapFactory.decodeFile(file.absolutePath, opts)
    }

    suspend fun analyzeCapturedFile(context: Context, imageFile: File, displayName: String): SmartScanAnalysis {
        val bmp = decodeForFastOcr(imageFile) ?: return SmartScanAnalysis("", VerifiedDocType.OTHER, 0.0, null)
        return try {
            var ocrText = recognizeBitmap(devRecognizer, bmp).trim()
            if (ocrText.length < 18) {
                val latin = recognizeBitmap(latinRecognizer, bmp).trim()
                if (latin.length > ocrText.length) ocrText = latin
            }
            val (predicted, conf) = classifyOcrText(context, ocrText, displayName)
            val suggestedName = if (predicted == VerifiedDocType.AADHAR || predicted == VerifiedDocType.SAMAGRA) {
                extractSuggestedStudentName(ocrText, predicted)
            } else {
                null
            }
            SmartScanAnalysis(ocrText, predicted, conf, suggestedName)
        } finally {
            bmp.recycle()
        }
    }

    fun classifyOcrText(context: Context, ocrText: String, filename: String): Pair<VerifiedDocType, Double> {
        val clean = ocrText.trim()
        if (clean.length < 15) return VerifiedDocType.OTHER to 0.0

        // Fast explicit non-4-class exclusion check first (caste/domicile/birth/migration/bank passbook)
        val low = clean.lowercase()
        val nonTarget = Regex(
            "migration\\s*certificate|birth\\s*certificate|जन्म\\s*प्रमाण|caste\\s*certificate|जाति\\s*प्रमाण|" +
                "domicile|मूल\\s*निवासी|income\\s*certificate|आय\\s*प्रमाण|pass\\s*book|ifsc|bank\\s*account|बी[\\-\\s]?121"
        )
        if (nonTarget.containsMatchIn(low)) {
            return VerifiedDocType.OTHER to 70.0
        }

        if (ensureOnnxLoaded(context)) {
            val sess = ortSession
            val env = ortEnv
            if (sess != null && env != null) {
                try {
                    val feat = DocumentFeaturizer.featurizeDocument(clean, filename)
                    if (structMean.isNotEmpty() && structMean.size == structStd.size && structOffset + structMean.size == feat.size) {
                        for (i in structMean.indices) {
                            feat[structOffset + i] = (feat[structOffset + i] - structMean[i]) / max(structStd[i], 1e-5f)
                        }
                    }
                    val inputName = sess.inputNames.first()
                    val tensor = OnnxTensor.createTensor(env, FloatBuffer.wrap(feat), longArrayOf(1L, feat.size.toLong()))
                    val res = tensor.use { t ->
                        sess.run(mapOf(inputName to t)).use { out ->
                            @Suppress("UNCHECKED_CAST")
                            (out[0].value as Array<FloatArray>)[0]
                        }
                    }

                    // Temperature-scaled softmax
                    val scaled = res.map { (it / temperature).toDouble() }
                    val maxLogit = scaled.maxOrNull() ?: 0.0
                    val exps = scaled.map { exp(it - maxLogit) }
                    val sumExp = exps.sum().coerceAtLeast(1e-9)
                    val probs = exps.map { it / sumExp }

                    var bestIdx = 0
                    var bestProb = -1.0
                    for (i in probs.indices) {
                        if (probs[i] > bestProb) {
                            bestProb = probs[i]
                            bestIdx = i
                        }
                    }
                    val confPct = (bestProb * 100.0)
                    val rawCls = classes.getOrElse(bestIdx) { "Other" }
                    val mapped = VerifiedDocType.fromWire(rawCls)
                    return if (confPct >= 52.0) mapped to confPct else VerifiedDocType.OTHER to confPct
                } catch (_: Exception) {
                    // fallback below
                }
            }
        }

        // Fallback keyword heuristics when ONNX asset is unavailable
        return when {
            Regex("transfer\\s*certificate|स्थानान्तरण|रथानान्तरण|school\\s*leaving|sbs[\\-\\s]?613").containsMatchIn(low) ->
                VerifiedDocType.TC to 80.0
            Regex("marksheet|प्रगति\\s*पत्रक|अंक\\s*सूची|annual\\s*exam|राज्य\\s*शिक्षा").containsMatchIn(low) ->
                VerifiedDocType.MARKSHEET to 80.0
            Regex("समग्र\\s*पोर्टल|परिवार\\s*आईडी|family\\s*id|samagra|sssm").containsMatchIn(low) ->
                VerifiedDocType.SAMAGRA to 80.0
            Regex("aadhaar|aadhar|आधार|uidai|unique\\s*identification|मेरा\\s*आधार").containsMatchIn(low) ->
                VerifiedDocType.AADHAR to 80.0
            else -> VerifiedDocType.OTHER to 45.0
        }
    }

    /**
     * Extract clean student name from Aadhar OCR lines (right above DOB / Gender)
     * so first scan auto-suggests the cluster name without manual typing.
     */
    fun extractSuggestedStudentName(ocrText: String, docType: VerifiedDocType): String? {
        if (docType != VerifiedDocType.AADHAR) return null
        val lines = ocrText.lines().map { it.trim() }.filter { it.isNotEmpty() }
        if (lines.isEmpty()) return null

        var dobIdx = -1
        for (i in lines.indices) {
            if (DOB_LINE_REGEX.containsMatchIn(lines[i]) || FULL_DATE_REGEX.containsMatchIn(lines[i])) {
                dobIdx = i
                break
            }
        }

        val searchRange = if (dobIdx > 0) {
            max(0, dobIdx - 5) until dobIdx
        } else {
            lines.indices
        }

        val candidates = mutableListOf<String>()
        for (i in searchRange.reversed()) {
            val ln = lines[i]
            if (AADHAR_BOILERPLATE.containsMatchIn(ln)) continue
            if (Regex("\\d{3,}").containsMatchIn(ln)) continue
            if (ln.length < 3 || ln.length > 42) continue
            if (Regex("^[A-Za-z][A-Za-z .'-]{2,}$").matches(ln)) {
                candidates.add(ln)
            }
        }
        val rawBest = candidates.firstOrNull() ?: return null
        val cleaned = rawBest.trim(' ', ':', ';', '-', '|', '.', ',', '\'', '"')
            .replace(Regex("\\s+"), " ")
        if (cleaned.length < 3) return null
        // Title case uppercase Aadhar names ("RAHUL KUMAR SHARMA" -> "Rahul Kumar Sharma")
        return cleaned.split(" ").joinToString(" ") { w ->
            w.lowercase().replaceFirstChar { ch -> ch.uppercase() }
        }
    }
}
