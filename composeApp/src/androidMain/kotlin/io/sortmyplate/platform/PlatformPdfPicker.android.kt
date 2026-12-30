package io.sortmyplate.platform

import android.app.Activity
import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.lang.ref.WeakReference
import kotlin.coroutines.resume

internal object AndroidPdfPickerHolder {
    private var activityRef: WeakReference<Activity>? = null
    private var launcher: ActivityResultLauncher<Array<String>>? = null
    private var pendingUriCallback: ((Uri?) -> Unit)? = null

    fun register(activity: ComponentActivity) {
        activityRef = WeakReference(activity)
        launcher = activity.registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
            val callback = pendingUriCallback
            pendingUriCallback = null
            callback?.invoke(uri)
        }
    }

    fun setActivity(activity: Activity) {
        activityRef = WeakReference(activity)
    }

    fun unregister(activity: Activity) {
        if (activityRef?.get() === activity) {
            activityRef = null
            launcher = null
            pendingUriCallback?.invoke(null)
            pendingUriCallback = null
        }
    }

    fun currentContext(): Context? {
        val candidate = activityRef?.get() ?: return null
        return if (!candidate.isFinishing && !candidate.isDestroyed) candidate.applicationContext else null
    }

    fun launch(callback: (Uri?) -> Unit): String? {
        val currentLauncher = launcher
            ?: return "PDF picker is not ready yet. Please try again."
        pendingUriCallback?.invoke(null)
        pendingUriCallback = callback
        return try {
            currentLauncher.launch(arrayOf("application/pdf"))
            null
        } catch (t: Throwable) {
            pendingUriCallback = null
            "Unable to open document picker: ${t.message ?: "unknown error"}"
        }
    }

    fun cancelIfMatches(callback: (Uri?) -> Unit) {
        if (pendingUriCallback === callback) {
            pendingUriCallback = null
        }
    }
}

actual suspend fun pickBloodReportPdf(): PdfPickerResult {
    var launchFailure: String? = null
    val selectedUri = suspendCancellableCoroutine<Uri?> { continuation ->
        val callback: (Uri?) -> Unit = { uri ->
            if (continuation.isActive) {
                continuation.resume(uri)
            }
        }
        val launchError = AndroidPdfPickerHolder.launch(callback)
        if (launchError != null) {
            launchFailure = launchError
            if (continuation.isActive) {
                continuation.resume(null)
            }
            return@suspendCancellableCoroutine
        }
        continuation.invokeOnCancellation {
            AndroidPdfPickerHolder.cancelIfMatches(callback)
        }
    }
    launchFailure?.let { return PdfPickerResult.Error(it) }
    if (selectedUri == null) return PdfPickerResult.Cancelled

    val context = AndroidPdfPickerHolder.currentContext()
        ?: return PdfPickerResult.Error("App context unavailable while reading PDF.")

    return withContext(Dispatchers.IO) {
        runCatching {
            val resolver = context.contentResolver
            val mimeType = resolver.getType(selectedUri)?.lowercase()
            var displayName = ""
            var reportedSize = -1L

            resolver.query(
                selectedUri,
                arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE),
                null,
                null,
                null
            )?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (nameIdx >= 0 && !cursor.isNull(nameIdx)) {
                        displayName = cursor.getString(nameIdx).orEmpty()
                    }
                    val sizeIdx = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (sizeIdx >= 0 && !cursor.isNull(sizeIdx)) {
                        reportedSize = cursor.getLong(sizeIdx)
                    }
                }
            }

            if (displayName.isBlank()) {
                displayName = if (mimeType == "application/pdf") {
                    "blood_report.pdf"
                } else {
                    selectedUri.lastPathSegment?.substringAfterLast('/').orEmpty()
                }
            }
            if (!displayName.lowercase().endsWith(".pdf") && mimeType == "application/pdf") {
                displayName = "$displayName.pdf"
            }

            val sizeToCheck = if (reportedSize >= 0L) reportedSize else 1L
            validatePdfSelection(displayName, sizeToCheck)?.let { validationError ->
                return@runCatching PdfPickerResult.Error(validationError)
            }

            val bytes = resolver.openInputStream(selectedUri)?.use { input ->
                val out = ByteArrayOutputStream()
                val buffer = ByteArray(16 * 1024)
                var totalRead = 0L
                while (true) {
                    val read = input.read(buffer)
                    if (read <= 0) break
                    totalRead += read
                    if (totalRead > MAX_PDF_UPLOAD_BYTES.toLong()) {
                        val validationError = validatePdfSelection(displayName, totalRead)
                            ?: "PDF exceeds the 12 MB limit."
                        return@runCatching PdfPickerResult.Error(validationError)
                    }
                    out.write(buffer, 0, read)
                }
                out.toByteArray()
            } ?: return@runCatching PdfPickerResult.Error("Could not open the selected PDF file.")

            validatePdfSelection(displayName, bytes.size.toLong())?.let { validationError ->
                return@runCatching PdfPickerResult.Error(validationError)
            }

            PdfPickerResult.Selected(
                PickedPdfFile(
                    fileName = displayName,
                    bytes = bytes,
                    sizeBytes = bytes.size.toLong()
                )
            )
        }.getOrElse { error ->
            PdfPickerResult.Error("Could not read PDF: ${error.message ?: "unknown error"}")
        }
    }
}
