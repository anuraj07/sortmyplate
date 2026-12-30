package io.sortmyplate.platform

import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.usePinned
import kotlinx.coroutines.suspendCancellableCoroutine
import platform.Foundation.NSData
import platform.Foundation.NSFileManager
import platform.Foundation.NSFileSize
import platform.Foundation.NSNumber
import platform.Foundation.NSURL
import platform.Foundation.dataWithContentsOfURL
import platform.UIKit.UIAdaptivePresentationControllerDelegateProtocol
import platform.UIKit.UIApplication
import platform.UIKit.UIDocumentPickerDelegateProtocol
import platform.UIKit.UIDocumentPickerViewController
import platform.UIKit.UIPresentationController
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene
import platform.UIKit.presentationController
import platform.UniformTypeIdentifiers.UTTypePDF
import platform.darwin.NSObject
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_main_queue
import platform.posix.memcpy
import kotlin.coroutines.resume

private var activePdfPicker: UIDocumentPickerViewController? = null
private var activePdfDelegate: PdfPickerDelegate? = null

private class PdfPickerDelegate(
    private val onResult: (PdfPickerResult) -> Unit
) : NSObject(), UIDocumentPickerDelegateProtocol, UIAdaptivePresentationControllerDelegateProtocol {

    override fun documentPicker(
        controller: UIDocumentPickerViewController,
        didPickDocumentsAtURLs: List<*>
    ) {
        val url = didPickDocumentsAtURLs.firstOrNull() as? NSURL
        if (url == null) {
            onResult(PdfPickerResult.Cancelled)
            return
        }
        onResult(readPdfFromNsUrl(url))
    }

    override fun documentPickerWasCancelled(controller: UIDocumentPickerViewController) {
        onResult(PdfPickerResult.Cancelled)
    }

    override fun presentationControllerDidDismiss(presentationController: UIPresentationController) {
        onResult(PdfPickerResult.Cancelled)
    }
}

@OptIn(ExperimentalForeignApi::class)
private fun readPdfFromNsUrl(url: NSURL): PdfPickerResult {
    val accessing = url.startAccessingSecurityScopedResource()
    return try {
        val fileName = url.lastPathComponent?.takeIf { it.isNotBlank() } ?: "blood_report.pdf"
        val filePath = url.path

        if (!filePath.isNullOrBlank()) {
            val attrs = NSFileManager.defaultManager.attributesOfItemAtPath(filePath, error = null)
            val fileSize = (attrs?.get(NSFileSize) as? NSNumber)?.longLongValue
            if (fileSize != null) {
                validatePdfSelection(fileName, fileSize)?.let { validationError ->
                    return PdfPickerResult.Error(validationError)
                }
            }
        }

        val data = NSData.dataWithContentsOfURL(url)
            ?: return PdfPickerResult.Error("Could not read the selected PDF file.")
        val lengthLong = data.length.toLong()
        validatePdfSelection(fileName, lengthLong)?.let { validationError ->
            return PdfPickerResult.Error(validationError)
        }

        val bytes = nsDataToByteArray(data)
        PdfPickerResult.Selected(
            PickedPdfFile(
                fileName = fileName,
                bytes = bytes,
                sizeBytes = bytes.size.toLong()
            )
        )
    } catch (t: Throwable) {
        PdfPickerResult.Error("Could not read PDF: ${t.message ?: "unknown error"}")
    } finally {
        if (accessing) {
            url.stopAccessingSecurityScopedResource()
        }
    }
}

@OptIn(ExperimentalForeignApi::class)
private fun nsDataToByteArray(data: NSData): ByteArray {
    val length = data.length.toInt()
    if (length <= 0) return ByteArray(0)
    val bytes = ByteArray(length)
    val srcPtr = data.bytes ?: return ByteArray(0)
    bytes.usePinned { pinned ->
        memcpy(pinned.addressOf(0), srcPtr, data.length)
    }
    return bytes
}

private fun findTopViewController(): UIViewController? {
    val app = UIApplication.sharedApplication
    val window = app.connectedScenes
        .filterIsInstance<UIWindowScene>()
        .flatMap { it.windows }
        .filterIsInstance<UIWindow>()
        .firstOrNull { it.isKeyWindow() }
        ?: @Suppress("DEPRECATION") (app.keyWindow ?: app.windows.firstOrNull() as? UIWindow)

    var top = window?.rootViewController ?: return null
    while (true) {
        val next = top.presentedViewController ?: break
        top = next
    }
    return top
}

actual suspend fun pickBloodReportPdf(): PdfPickerResult = suspendCancellableCoroutine { continuation ->
    var resumed = false
    fun finish(result: PdfPickerResult) {
        if (resumed) return
        resumed = true
        activePdfPicker = null
        activePdfDelegate = null
        if (continuation.isActive) {
            continuation.resume(result)
        }
    }

    dispatch_async(dispatch_get_main_queue()) {
        val presenter = findTopViewController()
        if (presenter == null) {
            finish(PdfPickerResult.Error("Unable to present the PDF picker on this screen."))
            return@dispatch_async
        }

        val delegate = PdfPickerDelegate { result ->
            finish(result)
        }
        val picker = UIDocumentPickerViewController(
            forOpeningContentTypes = listOf(UTTypePDF),
            asCopy = true
        )
        picker.allowsMultipleSelection = false
        picker.delegate = delegate
        picker.presentationController?.delegate = delegate

        activePdfDelegate = delegate
        activePdfPicker = picker
        presenter.presentViewController(picker, animated = true, completion = null)
    }

    continuation.invokeOnCancellation {
        dispatch_async(dispatch_get_main_queue()) {
            activePdfPicker?.dismissViewControllerAnimated(true, completion = null)
            activePdfPicker = null
            activePdfDelegate = null
        }
    }
}
