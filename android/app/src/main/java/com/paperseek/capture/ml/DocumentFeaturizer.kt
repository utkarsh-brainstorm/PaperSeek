package com.paperseek.capture.ml

import java.text.Normalizer
import java.util.zip.CRC32
import kotlin.math.abs
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sign
import kotlin.math.sqrt

/**
 * Bit-for-bit Kotlin port of backend/services/experimental_features.py :: featurize_document
 * so the Android capture app feeds the exact 3624-dim vector into doc_classifier.onnx.
 */
object DocumentFeaturizer {
    const val WORD_HASH_DIM = 1536
    const val CHAR_HASH_DIM = 2048
    const val STRUCT_DIM = 40
    const val DOC_FEAT_DIM = WORD_HASH_DIM + CHAR_HASH_DIM + STRUCT_DIM // 3624

    private val TOKEN_REGEX = Regex("[a-z\\u0900-\\u097f0-9]{2,}")
    private val WHITESPACE_REGEX = Regex("\\s+")
    private val REGEX_12D = Regex("(?<!\\d)\\d{4}[\\s.\\-]?\\d{4}[\\s.\\-]?\\d{4}(?!\\d)")
    private val REGEX_VID = Regex("\\bvid\\b")
    private val REGEX_9D = Regex("(?<!\\d)\\d{9}(?!\\d)")
    private val REGEX_8D = Regex("(?<!\\d)\\d{8}(?!\\d)")
    private val REGEX_DATE = Regex("\\b\\d{1,2}/\\d{1,2}/(?:19|20)\\d{2}\\b")
    private val REGEX_GRADE = Regex("\\b(?:a\\+|b\\+|c\\+|a1|a2|b1|b2|c1|c2|pass|distn)\\b")
    private val REGEX_SAMAGRA = Regex("समग्र|samagra|samgra|परिवार|सदस्य|आईडी")
    private val REGEX_AADHAR = Regex("आधार|aadhaar|aadhar|uidai|enrol|नामांकन|पहचान")
    private val REGEX_TC = Regex("स्थाना|रथाना|transfer|leaving|चरित्र|चेचक|टीका|स्कॉलर|scholar|conduct")
    private val REGEX_MARKSHEET = Regex("marks|marksheet|प्रगति|अंक|पूर्णांक|प्राप्तांक|लिखित|अर्धवार्षिक|प्रोजेक्ट|examination|session")

    private val SUBJECT_WORDS = listOf(
        "english", "hindi", "mathematics", "maths", "science",
        "social science", "sanskrit", "अंग्रेजी", "हिंदी", "गणित",
        "विज्ञान", "संस्कृत", "सामाजिक"
    )

    private val ANCHOR_PHRASES = listOf(
        "unique identification authority of india",
        "government of india aadhaar",
        "मेरा आधार मेरी पहचान",
        "भारतीय विशिष्ट पहचान प्राधिकरण",
        "your aadhaar no",
        "transfer certificate",
        "school leaving certificate",
        "स्थानान्तरण प्रमाण पत्र",
        "स्थानांतरण प्रमाण पत्र",
        "शिक्षा संहिता भाग 3 फार्म 4",
        "समग्र परिवार कार्ड",
        "समग्र सामाजिक सुरक्षा मिशन",
        "परिवार के सदस्यों की जानकारी",
        "samagra samajik suraksha",
        "marks statement cum certificate",
        "वार्षिक परीक्षा समग्र प्रगति पत्रक",
        "annual exam result",
        "high school certificate examination",
        "performance card session"
    )

    private fun hashIdx(token: String, dim: Int, salt: Int): Pair<Int, Float> {
        val bytes = "$salt:$token".toByteArray(Charsets.UTF_8)
        val crc = CRC32()
        crc.update(bytes)
        val h = crc.value
        val idx = (h % dim).toInt()
        val sgn = if (((h ushr 31) and 1L) == 0L) 1f else -1f
        return idx to sgn
    }

    private fun normalizeOcr(text: String): String {
        if (text.isEmpty()) return ""
        val nfc = Normalizer.normalize(text, Normalizer.Form.NFC).lowercase()
        return WHITESPACE_REGEX.replace(nfc, " ").trim()
    }

    private fun l2Norm(vec: FloatArray) {
        var sumSq = 0.0
        for (v in vec) sumSq += v.toDouble() * v.toDouble()
        val n = sqrt(sumSq)
        if (n > 1e-8) {
            val inv = (1.0 / n).toFloat()
            for (i in vec.indices) vec[i] *= inv
        }
    }

    private fun levenshteinDist(a: String, b: String): Int {
        val m = a.length
        val n = b.length
        if (m == 0) return n
        if (n == 0) return m
        var prev = IntArray(n + 1) { it }
        var cur = IntArray(n + 1)
        for (i in 1..m) {
            cur[0] = i
            val ca = a[i - 1]
            for (j in 1..n) {
                val cost = if (ca == b[j - 1]) 0 else 1
                cur[j] = min(min(cur[j - 1] + 1, prev[j] + 1), prev[j - 1] + cost)
            }
            val tmp = prev
            prev = cur
            cur = tmp
        }
        return prev[n]
    }

    private fun partialRatio01(needle: String, haystack: String): Float {
        if (needle.isEmpty() || haystack.isEmpty()) return 0f
        if (haystack.contains(needle)) return 1f
        val win = needle.length
        if (haystack.length <= win) {
            val d = levenshteinDist(needle, haystack)
            return (1f - d.toFloat() / max(1, needle.length + haystack.length)).coerceIn(0f, 1f)
        }
        // Fast sliding character window over candidate anchors
        var best = 0f
        val step = max(1, win / 6)
        var i = 0
        while (i <= haystack.length - win) {
            val sub = haystack.substring(i, min(haystack.length, i + win))
            val d = levenshteinDist(needle, sub)
            val ratio = (1f - d.toFloat() / max(1, needle.length)).coerceIn(0f, 1f)
            if (ratio > best) best = ratio
            if (best > 0.94f) break
            i += step
        }
        return best
    }

    fun featurizeDocument(text: String, filename: String = ""): FloatArray {
        val norm = normalizeOcr(text)
        val combined = "${normalizeOcr(filename)} $norm".trim()
        val lines = text.lines().map { it.trim() }.filter { it.isNotEmpty() }

        val wVec = FloatArray(WORD_HASH_DIM)
        val tokens = TOKEN_REGEX.findAll(combined).map { it.value }.toList()
        for (i in tokens.indices) {
            val tok = tokens[i]
            val (idx, sgn) = hashIdx(tok, WORD_HASH_DIM, 11)
            wVec[idx] += sgn
            if (i + 1 < tokens.size) {
                val bg = "${tok}_${tokens[i + 1]}"
                val (bIdx, bSgn) = hashIdx(bg, WORD_HASH_DIM, 29)
                wVec[bIdx] += 0.85f * bSgn
            }
        }
        for (i in wVec.indices) {
            wVec[i] = sign(wVec[i]) * ln(1f + abs(wVec[i]))
        }
        l2Norm(wVec)

        val cVec = FloatArray(CHAR_HASH_DIM)
        val maxTok = min(450, tokens.size)
        for (tIdx in 0 until maxTok) {
            val padded = "<${tokens[tIdx]}>"
            val tLen = padded.length
            for (n in 3..5) {
                if (tLen < n) continue
                for (pos in 0..(tLen - n)) {
                    val cg = padded.substring(pos, pos + n)
                    val (idx, sgn) = hashIdx(cg, CHAR_HASH_DIM, 53 + n)
                    cVec[idx] += sgn
                }
            }
        }
        for (i in cVec.indices) {
            cVec[i] = sign(cVec[i]) * ln(1f + abs(cVec[i]))
        }
        l2Norm(cVec)

        val sVec = FloatArray(STRUCT_DIM)
        val nChars = max(1, norm.length).toFloat()
        var nDigits = 0
        var nDev = 0
        var nLat = 0
        var nUpper = 0
        for (ch in text) {
            if (ch.isDigit()) nDigits++
            if (ch in '\u0900'..'\u097F') nDev++
            if (ch in 'a'..'z' || ch in 'A'..'Z') nLat++
            if (ch in 'A'..'Z') nUpper++
        }

        sVec[0] = (ln(1.0 + norm.length) / 10.0).toFloat()
        sVec[1] = (ln(1.0 + tokens.size) / 7.0).toFloat()
        sVec[2] = (ln(1.0 + lines.size) / 6.0).toFloat()
        sVec[3] = nDigits / nChars
        sVec[4] = nDev / nChars
        sVec[5] = nLat / nChars
        sVec[6] = nUpper / max(1, nLat).toFloat()
        sVec[7] = min(1f, REGEX_12D.findAll(text).count() / 3f)
        sVec[8] = min(1f, REGEX_VID.findAll(norm).count() / 2f)
        sVec[9] = min(1f, REGEX_9D.findAll(text).count() / 6f)
        sVec[10] = min(1f, REGEX_8D.findAll(text).count() / 3f)
        sVec[11] = min(1f, text.count { it == '[' } / 6f)
        sVec[12] = min(1f, REGEX_DATE.findAll(text).count() / 5f)
        sVec[13] = min(1f, text.count { it == '%' } / 4f)
        sVec[14] = min(1f, SUBJECT_WORDS.count { norm.contains(it) } / 5f)
        sVec[15] = min(1f, REGEX_GRADE.findAll(norm).count() / 5f)
        sVec[16] = min(1f, REGEX_SAMAGRA.findAll(norm).count() / 5f)
        sVec[17] = min(1f, REGEX_AADHAR.findAll(norm).count() / 5f)
        sVec[18] = min(1f, REGEX_TC.findAll(norm).count() / 5f)
        sVec[19] = min(1f, REGEX_MARKSHEET.findAll(norm).count() / 5f)
        sVec[20] = if ((norm.contains("sssm") || norm.contains("samagra") || norm.contains("समग्र")) &&
            (norm.contains("परिवार") || norm.contains("सदस्य"))
        ) 1f else 0f

        val probe = if (norm.length > 1600) norm.substring(0, 1600) else norm
        for (k in ANCHOR_PHRASES.indices) {
            if (21 + k >= STRUCT_DIM) break
            sVec[21 + k] = partialRatio01(ANCHOR_PHRASES[k], probe)
        }

        val out = FloatArray(DOC_FEAT_DIM)
        wVec.copyInto(out, 0)
        cVec.copyInto(out, WORD_HASH_DIM)
        sVec.copyInto(out, WORD_HASH_DIM + CHAR_HASH_DIM)
        return out
    }
}
