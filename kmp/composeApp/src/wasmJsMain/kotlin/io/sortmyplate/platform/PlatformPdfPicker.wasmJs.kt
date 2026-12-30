package io.sortmyplate.platform

import kotlinx.coroutines.suspendCancellableCoroutine
import org.khronos.webgl.ArrayBuffer
import org.khronos.webgl.Int8Array
import org.khronos.webgl.get
import kotlin.coroutines.resume

private fun smpOpenPdfPicker(
    onFile: (name: String, buffer: ArrayBuffer) -> Unit,
    onCancel: () -> Unit,
    onError: (message: String) -> Unit
): JsAny = js(
    """(() => {
        const input = document.createElement('input');
        input.type = 'file';
        input.accept = 'application/pdf,.pdf';
        input.style.position = 'fixed';
        input.style.left = '-9999px';
        input.style.top = '-9999px';
        input.style.opacity = '0';

        let finished = false;
        const cleanup = () => {
            if (input.parentNode) {
                input.parentNode.removeChild(input);
            }
        };

        input.addEventListener('change', () => {
            if (finished) return;
            finished = true;
            const file = input.files && input.files[0];
            if (!file) {
                cleanup();
                onCancel();
                return;
            }
            const name = file.name || 'blood_report.pdf';
            const size = file.size || 0;
            if (!name.toLowerCase().endsWith('.pdf')) {
                cleanup();
                onError('Only .pdf blood report files are supported.');
                return;
            }
            if (size <= 0) {
                cleanup();
                onError('The selected PDF file is empty.');
                return;
            }
            if (size > 12 * 1024 * 1024) {
                const mb = (Math.floor((size / (1024 * 1024)) * 10) / 10).toFixed(1);
                cleanup();
                onError('PDF exceeds the 12 MB limit (' + mb + ' MB selected). Please upload a smaller or compressed report.');
                return;
            }
            const reader = new FileReader();
            reader.onload = () => {
                cleanup();
                if (reader.result instanceof ArrayBuffer) {
                    onFile(name, reader.result);
                } else {
                    onError('Could not read PDF binary data.');
                }
            };
            reader.onerror = () => {
                cleanup();
                onError('Failed to read the selected PDF file.');
            };
            reader.readAsArrayBuffer(file);
        });

        input.addEventListener('cancel', () => {
            if (finished) return;
            finished = true;
            cleanup();
            onCancel();
        });

        document.body.appendChild(input);
        input.click();
        return cleanup;
    })()"""
)

private fun smpInvokeCleanup(cleanupFn: JsAny): Boolean =
    js("typeof cleanupFn === 'function' ? (cleanupFn(), true) : false")

actual suspend fun pickBloodReportPdf(): PdfPickerResult = suspendCancellableCoroutine { continuation ->
    var finished = false
    val cleanup = smpOpenPdfPicker(
        onFile = { name, arrayBuffer ->
            if (finished || !continuation.isActive) return@smpOpenPdfPicker
            finished = true
            val result = runCatching {
                val int8Array = Int8Array(arrayBuffer)
                val size = int8Array.length
                validatePdfSelection(name, size.toLong())?.let { validationError ->
                    return@runCatching PdfPickerResult.Error(validationError)
                }
                val bytes = ByteArray(size) { idx -> int8Array[idx] }
                PdfPickerResult.Selected(
                    PickedPdfFile(
                        fileName = name,
                        bytes = bytes,
                        sizeBytes = bytes.size.toLong()
                    )
                )
            }.getOrElse { error ->
                PdfPickerResult.Error("Could not process PDF file: ${error.message ?: "unknown error"}")
            }
            continuation.resume(result)
        },
        onCancel = {
            if (finished || !continuation.isActive) return@smpOpenPdfPicker
            finished = true
            continuation.resume(PdfPickerResult.Cancelled)
        },
        onError = { message ->
            if (finished || !continuation.isActive) return@smpOpenPdfPicker
            finished = true
            continuation.resume(PdfPickerResult.Error(message))
        }
    )

    continuation.invokeOnCancellation {
        finished = true
        runCatching { smpInvokeCleanup(cleanup) }
    }
}
