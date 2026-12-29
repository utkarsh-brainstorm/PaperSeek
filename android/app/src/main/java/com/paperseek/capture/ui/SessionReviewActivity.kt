package com.paperseek.capture.ui

import android.graphics.BitmapFactory
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.paperseek.capture.databinding.ActivityReviewBinding
import com.paperseek.capture.databinding.ItemClusterBinding
import com.paperseek.capture.databinding.ItemPageThumbBinding
import com.paperseek.capture.export.BundleExportUi
import com.paperseek.capture.model.CaptureSession
import com.paperseek.capture.model.CapturedPage
import com.paperseek.capture.model.DocumentCluster
import com.paperseek.capture.model.SessionStore
import com.paperseek.capture.model.VerifiedDocType
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

class SessionReviewActivity : AppCompatActivity() {

    private lateinit var binding: ActivityReviewBinding
    private lateinit var session: CaptureSession
    private var searchQuery: String = ""

    private val timeFmt = DateTimeFormatter.ofPattern("HH:mm:ss")
        .withZone(ZoneId.systemDefault())

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityReviewBinding.inflate(layoutInflater)
        setContentView(binding.root)

        session = SessionStore.load(this)
        binding.rvClusters.layoutManager = LinearLayoutManager(this)

        binding.btnBackCamera.setOnClickListener { finish() }

        binding.etSearchClusters.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                searchQuery = s?.toString()?.trim().orEmpty()
                binding.btnClearSearch.visibility = if (searchQuery.isNotEmpty()) View.VISIBLE else View.GONE
                renderList()
            }
            override fun afterTextChanged(s: Editable?) {}
        })

        binding.btnClearSearch.setOnClickListener {
            binding.etSearchClusters.setText("")
        }

        binding.btnExportShare.setOnClickListener {
            if (session.totalPages() == 0) {
                Toast.makeText(this, "No captured pages yet", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            binding.btnExportShare.isEnabled = false
            BundleExportUi.startExportFlow(this, session) {
                binding.btnExportShare.isEnabled = true
            }
        }

        binding.btnClearSession.setOnClickListener {
            AlertDialog.Builder(this)
                .setTitle("Start Fresh Session?")
                .setMessage("This clears all captured clusters and pages from the current session.")
                .setPositiveButton("Clear") { _, _ ->
                    session = SessionStore.clear(this, session.mode)
                    renderList()
                }
                .setNegativeButton("Cancel", null)
                .show()
        }

        renderList()
    }

    private fun latestTimestamp(cl: DocumentCluster): String {
        return cl.pages.maxOfOrNull { it.timestampIso } ?: cl.createdAtIso
    }

    private fun renderList() {
        val total = session.totalPages()
        val nonEmpty = session.clusters.filter { it.pages.isNotEmpty() }
        // Latest captured cluster on top, older clusters below
        val sortedLatestFirst = nonEmpty.sortedByDescending { latestTimestamp(it) }
        val filtered = if (searchQuery.isEmpty()) {
            sortedLatestFirst
        } else {
            sortedLatestFirst.filter { it.name.contains(searchQuery, ignoreCase = true) }
        }

        binding.tvReviewSubtitle.text = if (searchQuery.isEmpty()) {
            "$total pages · ${nonEmpty.size} cluster(s) · Latest on top"
        } else {
            "Showing ${filtered.size} of ${nonEmpty.size} cluster(s)"
        }
        binding.rvClusters.adapter = ClusterAdapter(filtered)
    }

    private inner class ClusterAdapter(
        private val items: List<DocumentCluster>
    ) : RecyclerView.Adapter<ClusterAdapter.VH>() {

        inner class VH(val b: ItemClusterBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val b = ItemClusterBinding.inflate(LayoutInflater.from(parent.context), parent, false)
            return VH(b)
        }

        override fun getItemCount() = items.size

        override fun onBindViewHolder(holder: VH, position: Int) {
            val cluster = items[position]
            val totalMb = cluster.pages.sumOf { it.sizeBytes } / (1024.0 * 1024.0)
            val latestTime = try {
                timeFmt.format(Instant.parse(latestTimestamp(cluster)))
            } catch (_: Exception) {
                ""
            }
            holder.b.tvItemClusterName.text = cluster.name
            holder.b.tvItemClusterMeta.text =
                String.format("%d pages · %.2f MB%s", cluster.pages.size, totalMb, if (latestTime.isNotEmpty()) " · $latestTime" else "")

            holder.b.btnActivateCluster.setOnClickListener {
                session.activeClusterId = cluster.id
                SessionStore.save(this@SessionReviewActivity, session)
                finish()
            }

            holder.b.rvClusterPages.layoutManager =
                LinearLayoutManager(this@SessionReviewActivity, LinearLayoutManager.HORIZONTAL, false)
            holder.b.rvClusterPages.adapter = PageThumbAdapter(cluster)
        }
    }

    private inner class PageThumbAdapter(
        private val cluster: DocumentCluster
    ) : RecyclerView.Adapter<PageThumbAdapter.PVH>() {

        // Show newest captures first in review strip without changing stored capture order
        private val pagesLatestFirst = cluster.pages.sortedByDescending { it.timestampIso }

        inner class PVH(val b: ItemPageThumbBinding) : RecyclerView.ViewHolder(b.root)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): PVH {
            val b = ItemPageThumbBinding.inflate(LayoutInflater.from(parent.context), parent, false)
            return PVH(b)
        }

        override fun getItemCount() = pagesLatestFirst.size

        override fun onBindViewHolder(holder: PVH, position: Int) {
            val pg = pagesLatestFirst[position]
            val opts = BitmapFactory.Options().apply { inSampleSize = 6 }
            val bmp = BitmapFactory.decodeFile(pg.filePath, opts)
            holder.b.ivPageThumb.setImageBitmap(bmp)

            val mb = String.format("%.1fMB", pg.sizeBytes / (1024.0 * 1024.0))
            holder.b.tvPageMeta.text = "#${pg.pageNumber} · $mb · Q${pg.jpegQuality}"
            holder.b.tvPageDocType.text = pg.verifiedDocType.shortLabel
            holder.b.tvPageDocType.setOnClickListener {
                val allTypes = VerifiedDocType.entries.toTypedArray()
                val labels = allTypes.map { it.shortLabel }.toTypedArray()
                AlertDialog.Builder(this@SessionReviewActivity)
                    .setTitle("Document Type (#${pg.pageNumber})")
                    .setItems(labels) { _, which ->
                        pg.verifiedDocType = allTypes[which]
                        SessionStore.save(this@SessionReviewActivity, session)
                        notifyItemChanged(holder.bindingAdapterPosition)
                    }
                    .show()
            }

            holder.b.ivPageThumb.setOnClickListener {
                showFullPagePreview(pg)
            }

            holder.b.btnDeletePage.setOnClickListener {
                File(pg.filePath).delete()
                cluster.pages.removeAll { it.id == pg.id }
                SessionStore.save(this@SessionReviewActivity, session)
                renderList()
            }
        }
    }

    private fun showFullPagePreview(pg: CapturedPage) {
        val opts = BitmapFactory.Options().apply { inSampleSize = 2 }
        val bmp = BitmapFactory.decodeFile(pg.filePath, opts)
        val displayH = (resources.displayMetrics.heightPixels * 0.65).toInt()
        val iv = ZoomableImageView(this).apply {
            setImageBitmap(bmp)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                displayH
            )
            setPadding(12, 12, 12, 12)
        }
        AlertDialog.Builder(this)
            .setTitle("${pg.clusterName} · #${pg.pageNumber} (${pg.width}x${pg.height})")
            .setMessage("Pinch to zoom · Double-tap to toggle 2.5x")
            .setView(iv)
            .setPositiveButton("Close", null)
            .show()
    }
}
