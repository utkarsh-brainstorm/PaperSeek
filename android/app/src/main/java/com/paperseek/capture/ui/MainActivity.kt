package com.paperseek.capture.ui

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.os.Bundle
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import android.view.WindowManager
import android.widget.EditText
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.FocusMeteringAction
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.AspectRatioStrategy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.paperseek.capture.R
import com.paperseek.capture.camera.SharpnessAnalyzer
import com.paperseek.capture.databinding.ActivityMainBinding
import com.paperseek.capture.export.BundleExportUi
import com.paperseek.capture.imaging.DocumentImageProcessor
import com.paperseek.capture.ml.SmartDocClassifier
import com.paperseek.capture.model.CaptureMode
import com.paperseek.capture.model.CaptureSession
import com.paperseek.capture.model.CapturedPage
import com.paperseek.capture.model.DocumentCluster
import com.paperseek.capture.model.SessionStore
import com.paperseek.capture.model.VerifiedDocType
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.io.File
import java.time.Instant
import java.util.UUID
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var cameraExecutor: ExecutorService
    private lateinit var sharpnessAnalyzer: SharpnessAnalyzer

    private var camera: Camera? = null
    private var imageCapture: ImageCapture? = null
    private var flashMode: Int = ImageCapture.FLASH_MODE_AUTO
    private var torchEnabled: Boolean = false
    private var bestShotEnabled: Boolean = true
    private var isCapturing: Boolean = false
    private var lastAnalyzedPageId: String? = null
    private var pendingSuggestedName: String? = null

    private lateinit var session: CaptureSession

    private val requestCamPerm = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) startCamera()
        else Toast.makeText(this, getString(R.string.camera_permission_needed), Toast.LENGTH_LONG).show()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        cameraExecutor = Executors.newSingleThreadExecutor()
        sharpnessAnalyzer = SharpnessAnalyzer { fq ->
            runOnUiThread {
                if (fq.isSteadyAndSharp) {
                    binding.tvSharpnessPill.text = "● Sharp & Steady"
                    binding.tvSharpnessPill.setTextColor(getColor(R.color.ps_emerald))
                } else if (fq.motionDelta >= 6.5) {
                    binding.tvSharpnessPill.text = "● Hold Still"
                    binding.tvSharpnessPill.setTextColor(getColor(R.color.ps_amber))
                } else {
                    binding.tvSharpnessPill.text = "● Focus..."
                    binding.tvSharpnessPill.setTextColor(getColor(R.color.ps_text_secondary))
                }
            }
        }

        session = SessionStore.load(this)
        setupControls()
        refreshUiState()

        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) ==
            PackageManager.PERMISSION_GRANTED
        ) {
            startCamera()
        } else {
            requestCamPerm.launch(Manifest.permission.CAMERA)
        }
    }

    override fun onResume() {
        super.onResume()
        session = SessionStore.load(this)
        refreshUiState()
    }

    override fun onDestroy() {
        super.onDestroy()
        if (isFinishing) {
            camera?.cameraControl?.enableTorch(false)
        }
        cameraExecutor.shutdown()
    }

    private fun setupControls() {
        binding.btnModeManual.setOnClickListener {
            session.mode = CaptureMode.MANUAL_CLUSTER
            SessionStore.save(this, session)
            refreshUiState()
        }

        binding.btnModeAuto.setOnClickListener {
            session.mode = CaptureMode.AUTO_INDEX
            ensureAutoClusterExists()
            SessionStore.save(this, session)
            refreshUiState()
        }

        binding.btnBestShot.setOnClickListener {
            bestShotEnabled = !bestShotEnabled
            binding.btnBestShot.text = if (bestShotEnabled) "2x Best" else "1x Fast"
            binding.btnBestShot.setTextColor(
                getColor(if (bestShotEnabled) R.color.ps_emerald else R.color.ps_text_secondary)
            )
        }

        binding.btnTorch.setOnClickListener {
            torchEnabled = !torchEnabled
            applyTorchAndFlashState()
        }

        binding.btnFlash.setOnClickListener {
            if (torchEnabled) {
                // Turning flash mode manually disables continuous torch
                torchEnabled = false
            }
            flashMode = when (flashMode) {
                ImageCapture.FLASH_MODE_AUTO -> ImageCapture.FLASH_MODE_ON
                ImageCapture.FLASH_MODE_ON -> ImageCapture.FLASH_MODE_OFF
                else -> ImageCapture.FLASH_MODE_AUTO
            }
            applyTorchAndFlashState()
        }

        binding.btnNewCluster.setOnClickListener {
            createPendingStudentCluster()
        }

        binding.btnEditClusterName.setOnClickListener {
            if (session.mode == CaptureMode.MANUAL_CLUSTER) {
                val active = session.activeCluster() ?: createPendingStudentCluster()
                renameClusterDialog(active)
            }
        }

        binding.btnSuggestName.setOnClickListener {
            val sName = pendingSuggestedName ?: return@setOnClickListener
            val active = session.activeCluster() ?: return@setOnClickListener
            applyClusterName(active, sName)
            pendingSuggestedName = null
            refreshUiState()
            showFeedbackBanner("Cluster named: $sName")
        }

        binding.clusterInfoClick.setOnClickListener {
            if (session.mode == CaptureMode.MANUAL_CLUSTER) {
                showClusterSwitchDialog()
            }
        }

        setupDocTypePillListeners()

        binding.btnShutter.setOnClickListener {
            onShutterTapped()
        }

        binding.btnReviewSession.setOnClickListener {
            startActivity(Intent(this, SessionReviewActivity::class.java))
        }

        binding.btnComplete.setOnClickListener {
            onCompleteTapped()
        }

        // Tap-to-focus & Pinch-to-zoom on 3:4 viewfinder
        var isPinching = false
        val scaleDetector = ScaleGestureDetector(
            this,
            object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
                override fun onScaleBegin(detector: ScaleGestureDetector): Boolean {
                    isPinching = true
                    return true
                }

                override fun onScale(detector: ScaleGestureDetector): Boolean {
                    val cam = camera ?: return false
                    val zState = cam.cameraInfo.zoomState.value ?: return false
                    val target = (zState.zoomRatio * detector.scaleFactor)
                        .coerceIn(zState.minZoomRatio, zState.maxZoomRatio)
                    cam.cameraControl.setZoomRatio(target)
                    return true
                }
            }
        )

        binding.tvZoomBadge.setOnClickListener {
            val cam = camera ?: return@setOnClickListener
            val minZ = cam.cameraInfo.zoomState.value?.minZoomRatio ?: 1.0f
            cam.cameraControl.setZoomRatio(minZ.coerceAtLeast(1.0f))
        }

        binding.previewView.setOnTouchListener { _, event ->
            scaleDetector.onTouchEvent(event)
            if (event.actionMasked == MotionEvent.ACTION_DOWN) {
                isPinching = false
            } else if (event.actionMasked == MotionEvent.ACTION_UP && !isPinching && !scaleDetector.isInProgress) {
                val factory = binding.previewView.meteringPointFactory
                val pt = factory.createPoint(event.x, event.y)
                val action = FocusMeteringAction.Builder(pt).build()
                camera?.cameraControl?.startFocusAndMetering(action)
            }
            true
        }
    }

    private fun applyTorchAndFlashState() {
        camera?.cameraControl?.enableTorch(torchEnabled)
        if (torchEnabled) {
            // Disable pre-capture flash bursts so shutter captures instantaneously under continuous torch
            imageCapture?.flashMode = ImageCapture.FLASH_MODE_OFF
            binding.btnTorch.text = "Torch: ON"
            binding.btnTorch.setTextColor(getColor(R.color.ps_emerald))
            binding.btnFlash.text = "Flash: Off"
            binding.btnFlash.setTextColor(getColor(R.color.ps_text_secondary))
        } else {
            imageCapture?.flashMode = flashMode
            binding.btnTorch.text = "Torch: Off"
            binding.btnTorch.setTextColor(getColor(R.color.ps_text_primary))
            binding.btnFlash.text = when (flashMode) {
                ImageCapture.FLASH_MODE_ON -> "Flash: On"
                ImageCapture.FLASH_MODE_OFF -> "Flash: Off"
                else -> "Flash: Auto"
            }
            binding.btnFlash.setTextColor(getColor(R.color.ps_text_primary))
        }
    }

    private fun ensureAutoClusterExists(): DocumentCluster {
        val existing = session.clusters.firstOrNull { it.name == "Auto_Index" }
        if (existing != null) {
            session.activeClusterId = existing.id
            return existing
        }
        val cl = DocumentCluster(
            id = UUID.randomUUID().toString(),
            name = "Auto_Index",
            createdAtIso = Instant.now().toString()
        )
        session.clusters.add(cl)
        session.activeClusterId = cl.id
        return cl
    }

    private fun refreshUiState() {
        val isManual = session.mode == CaptureMode.MANUAL_CLUSTER
        if (isManual) {
            binding.btnModeManual.setBackgroundResource(R.drawable.bg_pill)
            binding.btnModeManual.backgroundTintList =
                ContextCompat.getColorStateList(this, R.color.ps_accent_white)
            binding.btnModeManual.setTextColor(getColor(R.color.ps_bg_dark))
            binding.btnModeAuto.background = null
            binding.btnModeAuto.setTextColor(getColor(R.color.ps_text_secondary))
            binding.btnNewCluster.visibility = View.VISIBLE
            binding.tvClusterLabel.text = "ACTIVE CLUSTER (MANUAL)"
        } else {
            binding.btnModeAuto.setBackgroundResource(R.drawable.bg_pill)
            binding.btnModeAuto.backgroundTintList =
                ContextCompat.getColorStateList(this, R.color.ps_accent_white)
            binding.btnModeAuto.setTextColor(getColor(R.color.ps_bg_dark))
            binding.btnModeManual.background = null
            binding.btnModeManual.setTextColor(getColor(R.color.ps_text_secondary))
            binding.btnNewCluster.visibility = View.GONE
            binding.tvClusterLabel.text = "AUTO INDEX MODE"
            ensureAutoClusterExists()
        }

        val active = session.activeCluster()
        if (active == null) {
            binding.tvClusterName.text = "Scan Aadhar first or tap + New"
            binding.tvClusterCount.text = "0 pages"
        } else {
            binding.tvClusterName.text = active.name
            binding.tvClusterCount.text = "${active.pages.size} pages"
        }
        binding.btnEditClusterName.visibility = if (isManual && active != null) View.VISIBLE else View.GONE

        val sug = pendingSuggestedName
        if (isManual && !sug.isNullOrBlank() && active != null && active.name != sug) {
            binding.btnSuggestName.text = "Use: ${sug.take(16)}"
            binding.btnSuggestName.visibility = View.VISIBLE
        } else {
            binding.btnSuggestName.visibility = View.GONE
        }

        refreshDocTypeStripUi()

        val total = session.totalPages()
        binding.tvTotalPagesBadge.text = total.toString()
        binding.btnComplete.isEnabled = total > 0
        binding.btnComplete.alpha = if (total > 0) 1.0f else 0.45f

        val lastPage = session.lastCapturedPage()
        if (lastPage != null && File(lastPage.filePath).exists()) {
            val thumbOpts = BitmapFactory.Options().apply { inSampleSize = 8 }
            val bmp = BitmapFactory.decodeFile(lastPage.filePath, thumbOpts)
            binding.ivLastThumb.setImageBitmap(bmp)
        } else {
            binding.ivLastThumb.setImageDrawable(null)
        }
    }

    private fun startCamera() {
        val providerFuture = ProcessCameraProvider.getInstance(this)
        providerFuture.addListener({
            val provider = providerFuture.get()

            val resSelector4x3 = ResolutionSelector.Builder()
                .setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                .setResolutionStrategy(ResolutionStrategy.HIGHEST_AVAILABLE_STRATEGY)
                .build()

            val preview = Preview.Builder()
                .setResolutionSelector(resSelector4x3)
                .build()
                .also { it.setSurfaceProvider(binding.previewView.surfaceProvider) }

            val capture = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY)
                .setFlashMode(if (torchEnabled) ImageCapture.FLASH_MODE_OFF else flashMode)
                .setResolutionSelector(resSelector4x3)
                .build()
            imageCapture = capture

            val analysis = ImageAnalysis.Builder()
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                .setResolutionSelector(
                    ResolutionSelector.Builder()
                        .setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                        .build()
                )
                .build()
                .also { it.setAnalyzer(cameraExecutor, sharpnessAnalyzer) }

            try {
                provider.unbindAll()
                camera = provider.bindToLifecycle(
                    this,
                    CameraSelector.DEFAULT_BACK_CAMERA,
                    preview,
                    capture,
                    analysis
                )
                camera?.cameraInfo?.zoomState?.observe(this) { zs ->
                    val ratio = zs.zoomRatio
                    if (ratio > 1.04f) {
                        binding.tvZoomBadge.text = String.format("%.1fx  Reset", ratio)
                        binding.tvZoomBadge.visibility = View.VISIBLE
                    } else {
                        binding.tvZoomBadge.visibility = View.GONE
                    }
                }
                applyTorchAndFlashState()
            } catch (exc: Exception) {
                Toast.makeText(this, "Camera failed: ${exc.message}", Toast.LENGTH_LONG).show()
            }
        }, ContextCompat.getMainExecutor(this))
    }

    private fun promptForNewClusterName(captureAfterCreate: Boolean) {
        val input = EditText(this).apply {
            hint = "Student or Group Name (e.g. Rahul Sharma)"
            setTextColor(getColor(R.color.ps_text_primary))
            setHintTextColor(getColor(R.color.ps_text_secondary))
            setPadding(44, 32, 44, 24)
        }
        val dlg = AlertDialog.Builder(this)
            .setTitle("New Document Cluster")
            .setMessage("All upcoming captures will be added to this cluster until you tap + New again.")
            .setView(input)
            .setPositiveButton("Start Cluster") { _, _ ->
                val name = input.text.toString().trim()
                if (name.isEmpty()) {
                    Toast.makeText(this, "Cluster name cannot be empty", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                val cl = DocumentCluster(
                    id = UUID.randomUUID().toString(),
                    name = name,
                    createdAtIso = Instant.now().toString()
                )
                session.clusters.add(cl)
                session.activeClusterId = cl.id
                SessionStore.save(this, session)
                refreshUiState()
                if (captureAfterCreate) performCapture()
            }
            .setNegativeButton("Cancel", null)
            .create()
        dlg.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE)
        dlg.show()
        input.requestFocus()
    }

    private fun showClusterSwitchDialog() {
        val manualClusters = session.clusters.filter { it.name != "Auto_Index" }
        if (manualClusters.isEmpty()) {
            promptForNewClusterName(captureAfterCreate = false)
            return
        }
        val names = manualClusters.map { "${it.name} (${it.pages.size} pages)" }.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle("Switch Active Cluster")
            .setItems(names) { _, which ->
                session.activeClusterId = manualClusters[which].id
                SessionStore.save(this, session)
                refreshUiState()
            }
            .setPositiveButton("+ New Cluster") { _, _ ->
                promptForNewClusterName(captureAfterCreate = false)
            }
            .setNeutralButton("Rename Current") { _, _ ->
                session.activeCluster()?.let { renameClusterDialog(it) }
            }
            .show()
    }

    private fun isPlaceholderClusterName(name: String): Boolean {
        return name.startsWith("Student #") || name == "New Student"
    }

    private fun createPendingStudentCluster(): DocumentCluster {
        val nextNum = session.clusters.count { it.name != "Auto_Index" } + 1
        val cl = DocumentCluster(
            id = UUID.randomUUID().toString(),
            name = "Student #$nextNum",
            createdAtIso = Instant.now().toString()
        )
        session.clusters.add(cl)
        session.activeClusterId = cl.id
        pendingSuggestedName = null
        SessionStore.save(this, session)
        refreshUiState()
        return cl
    }

    private fun applyClusterName(cluster: DocumentCluster, newName: String) {
        val clean = newName.trim()
        if (clean.isEmpty()) return
        cluster.name = clean
        for (p in cluster.pages) {
            p.clusterName = clean
        }
        SessionStore.save(this, session)
    }

    private fun setupDocTypePillListeners() {
        val map = listOf(
            binding.btnDocAadhar to VerifiedDocType.AADHAR,
            binding.btnDocSamagra to VerifiedDocType.SAMAGRA,
            binding.btnDocTc to VerifiedDocType.TC,
            binding.btnDocMarksheet to VerifiedDocType.MARKSHEET,
            binding.btnDocOther to VerifiedDocType.OTHER
        )
        for ((view, docType) in map) {
            view.setOnClickListener {
                val targetPage = findTargetDocPage() ?: return@setOnClickListener
                targetPage.verifiedDocType = docType
                SessionStore.save(this, session)
                refreshDocTypeStripUi()
                showFeedbackBanner("Label set: ${docType.shortLabel}")
            }
        }
    }

    private fun findTargetDocPage(): CapturedPage? {
        val active = session.activeCluster()
        if (active != null && active.pages.isNotEmpty()) {
            return active.pages.maxByOrNull { it.timestampIso }
        }
        return session.lastCapturedPage()
    }

    private fun refreshDocTypeStripUi() {
        val target = findTargetDocPage()
        val selected = target?.verifiedDocType
        val map = listOf(
            binding.btnDocAadhar to VerifiedDocType.AADHAR,
            binding.btnDocSamagra to VerifiedDocType.SAMAGRA,
            binding.btnDocTc to VerifiedDocType.TC,
            binding.btnDocMarksheet to VerifiedDocType.MARKSHEET,
            binding.btnDocOther to VerifiedDocType.OTHER
        )
        for ((btn, dtype) in map) {
            if (selected == dtype) {
                btn.backgroundTintList = ContextCompat.getColorStateList(this, R.color.ps_emerald)
                btn.setTextColor(getColor(R.color.ps_bg_dark))
            } else {
                btn.backgroundTintList = ContextCompat.getColorStateList(this, R.color.ps_surface_elevated)
                btn.setTextColor(getColor(R.color.ps_text_secondary))
            }
        }
    }

    private fun renameClusterDialog(cluster: DocumentCluster) {
        val input = EditText(this).apply {
            setText(if (isPlaceholderClusterName(cluster.name)) "" else cluster.name)
            hint = "Enter student name..."
            setSelection(text.length)
            setPadding(44, 32, 44, 24)
        }
        val dlg = AlertDialog.Builder(this)
            .setTitle("Edit Student / Cluster Name")
            .setView(input)
            .setPositiveButton("Save") { _, _ ->
                val n = input.text.toString().trim()
                if (n.isNotEmpty()) {
                    applyClusterName(cluster, n)
                    pendingSuggestedName = null
                    refreshUiState()
                }
            }
            .setNegativeButton("Cancel", null)
            .create()
        dlg.window?.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE)
        dlg.show()
        input.requestFocus()
    }

    private fun onShutterTapped() {
        if (isCapturing) return
        if (session.mode == CaptureMode.MANUAL_CLUSTER && session.activeCluster() == null) {
            // Instant zero-popup start: create placeholder cluster and immediately capture (Aadhar auto-names it!)
            createPendingStudentCluster()
        }
        performCapture()
    }

    private fun performCapture() {
        val cap = imageCapture ?: return
        val targetCluster = if (session.mode == CaptureMode.MANUAL_CLUSTER) {
            session.activeCluster() ?: return
        } else {
            ensureAutoClusterExists()
        }

        isCapturing = true
        binding.shutterSpinner.visibility = View.VISIBLE
        binding.btnShutter.performHapticFeedback(HapticFeedbackConstants.CONTEXT_CLICK)

        lifecycleScope.launch {
            val tempCandidates = mutableListOf<File>()
            try {
                // Brief settle wait (faster when continuous torch is already lighting the page)
                val maxSettleMs = if (torchEnabled) 100L else 240L
                val settleStart = System.currentTimeMillis()
                while (sharpnessAnalyzer.latestQuality.motionDelta >= 6.5 &&
                    System.currentTimeMillis() - settleStart < maxSettleMs
                ) {
                    delay(35L)
                }

                val shotCount = if (bestShotEnabled) 2 else 1
                val tmpDir = File(cacheDir, "raw_shots").apply { mkdirs() }
                for (s in 0 until shotCount) {
                    val tmpFile = File(tmpDir, "shot_${System.currentTimeMillis()}_$s.jpg")
                    takeSinglePicture(cap, tmpFile)
                    tempCandidates.add(tmpFile)
                    if (s == 0 && shotCount > 1) delay(if (torchEnabled) 35L else 70L)
                }

                val pageNum = targetCluster.pages.size + 1
                val pagesDir = File(SessionStore.sessionDir(this@MainActivity), "pages/${targetCluster.id}")
                val destFile = File(pagesDir, "page_${UUID.randomUUID().toString().take(8)}.jpg")

                val processed = withContext(Dispatchers.Default) {
                    DocumentImageProcessor.processAndSave(tempCandidates, destFile)
                }

                val captured = CapturedPage(
                    id = UUID.randomUUID().toString(),
                    clusterId = targetCluster.id,
                    clusterName = targetCluster.name,
                    pageNumber = pageNum,
                    filePath = processed.outputFile.absolutePath,
                    width = processed.width,
                    height = processed.height,
                    sizeBytes = processed.sizeBytes,
                    sharpnessScore = processed.sharpnessScore,
                    jpegQuality = processed.jpegQuality,
                    timestampIso = Instant.now().toString()
                )
                targetCluster.pages.add(captured)
                lastAnalyzedPageId = captured.id
                SessionStore.save(this@MainActivity, session)
                refreshUiState()

                val mb = String.format("%.2f MB", processed.sizeBytes / (1024.0 * 1024.0))
                val msg = if (processed.sharpnessScore < 14.0) {
                    "Saved ($mb) · Scanning OCR..."
                } else {
                    "Saved · $mb · Classifying..."
                }
                showFeedbackBanner(msg)

                // Run lightweight ML Kit OCR + ONNX Classification + Student Name suggestion without blocking shutter!
                lifecycleScope.launch {
                    val analysis = withContext(Dispatchers.Default) {
                        SmartDocClassifier.analyzeCapturedFile(
                            this@MainActivity,
                            processed.outputFile,
                            "${targetCluster.name}_page_$pageNum.jpg"
                        )
                    }
                    captured.mlPredictedDocType = analysis.docType
                    captured.mlConfidencePct = analysis.confidencePct
                    captured.suggestedStudentName = analysis.suggestedStudentName
                    // Set green suggestion unless user already clicked an override pill while OCR ran
                    if (captured.verifiedDocType == VerifiedDocType.OTHER) {
                        captured.verifiedDocType = analysis.docType
                    }

                    val sName = analysis.suggestedStudentName
                    var autoNamedMsg = ""
                    if (session.mode == CaptureMode.MANUAL_CLUSTER && analysis.docType == VerifiedDocType.AADHAR) {
                        val hasPriorStudentAadhar = targetCluster.studentAadharCaptured ||
                            targetCluster.pages.any {
                                it.id != captured.id &&
                                    (it.verifiedDocType == VerifiedDocType.AADHAR || it.mlPredictedDocType == VerifiedDocType.AADHAR)
                            }
                        if (!hasPriorStudentAadhar) {
                            // First Aadhar in this cluster -> student's Aadhar; auto-name or suggest once
                            targetCluster.studentAadharCaptured = true
                            if (!sName.isNullOrBlank()) {
                                if (isPlaceholderClusterName(targetCluster.name)) {
                                    applyClusterName(targetCluster, sName)
                                    pendingSuggestedName = null
                                    autoNamedMsg = " · Student: $sName"
                                } else if (!targetCluster.name.equals(sName, ignoreCase = true)) {
                                    pendingSuggestedName = sName
                                }
                            }
                        } else {
                            // Subsequent Aadhar in the SAME cluster -> parent/family Aadhar; keep student's cluster name untouched!
                            autoNamedMsg = " · Parent/Family (kept ${targetCluster.name})"
                        }
                    }

                    SessionStore.save(this@MainActivity, session)
                    refreshUiState()
                    val confStr = if (analysis.confidencePct > 0.0) " (${analysis.confidencePct.toInt()}%)" else ""
                    showFeedbackBanner("${captured.verifiedDocType.shortLabel}$confStr$autoNamedMsg")
                }
            } catch (exc: Exception) {
                tempCandidates.forEach { it.delete() }
                Toast.makeText(this@MainActivity, "Capture failed: ${exc.message}", Toast.LENGTH_SHORT).show()
            } finally {
                isCapturing = false
                binding.shutterSpinner.visibility = View.GONE
            }
        }
    }

    private suspend fun takeSinglePicture(cap: ImageCapture, outFile: File) =
        suspendCancellableCoroutine { cont ->
            val opts = ImageCapture.OutputFileOptions.Builder(outFile).build()
            cap.takePicture(
                opts,
                cameraExecutor,
                object : ImageCapture.OnImageSavedCallback {
                    override fun onImageSaved(outputFileResults: ImageCapture.OutputFileResults) {
                        if (cont.isActive) cont.resume(Unit)
                    }

                    override fun onError(exception: ImageCaptureException) {
                        if (cont.isActive) cont.resumeWithException(exception)
                    }
                }
            )
        }

    private fun showFeedbackBanner(text: String) {
        binding.tvCaptureFeedback.text = text
        binding.tvCaptureFeedback.visibility = View.VISIBLE
        binding.tvCaptureFeedback.removeCallbacks(hideFeedbackRunnable)
        binding.tvCaptureFeedback.postDelayed(hideFeedbackRunnable, 2400L)
    }

    private val hideFeedbackRunnable = Runnable {
        binding.tvCaptureFeedback.visibility = View.GONE
    }

    private fun onCompleteTapped() {
        if (session.totalPages() == 0) return
        val input = EditText(this).apply {
            setText(session.sessionName)
            setSelection(session.sessionName.length)
            setPadding(44, 32, 44, 24)
        }
        AlertDialog.Builder(this)
            .setTitle("Complete & Create ZIP Bundle")
            .setMessage("Enter batch/bundle name (${session.totalPages()} pages across ${session.clusters.count { it.pages.isNotEmpty() }} group(s)).")
            .setView(input)
            .setPositiveButton("Create ZIP") { _, _ ->
                val name = input.text.toString().trim().ifEmpty { "Scan_Batch" }
                session.sessionName = name
                SessionStore.save(this, session)
                exportAndShareBundle()
            }
            .setNeutralButton("Review First") { _, _ ->
                startActivity(Intent(this, SessionReviewActivity::class.java))
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun exportAndShareBundle() {
        binding.btnComplete.isEnabled = false
        BundleExportUi.startExportFlow(this, session) {
            refreshUiState()
        }
    }
}
