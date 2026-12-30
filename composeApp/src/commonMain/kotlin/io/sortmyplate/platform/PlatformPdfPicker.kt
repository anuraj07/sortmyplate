package io.sortmyplate.platform

const val MAX_PDF_UPLOAD_BYTES: Int = 12 * 1024 * 1024

data class PickedPdfFile(
    val fileName: String,
    val bytes: ByteArray,
    val sizeBytes: Long = bytes.size.toLong()
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is PickedPdfFile) return false
        return fileName == other.fileName && sizeBytes == other.sizeBytes && bytes.contentEquals(other.bytes)
    }

    override fun hashCode(): Int {
        var result = fileName.hashCode()
        result = 31 * result + bytes.contentHashCode()
        result = 31 * result + sizeBytes.hashCode()
        return result
    }
}

sealed interface PdfPickerResult {
    data class Selected(val file: PickedPdfFile) : PdfPickerResult
    data object Cancelled : PdfPickerResult
    data class Error(val message: String) : PdfPickerResult
}

fun validatePdfSelection(fileName: String, sizeBytes: Long): String? {
    val cleanName = fileName.trim()
    if (cleanName.isBlank() || !cleanName.lowercase().endsWith(".pdf")) {
        return "Only .pdf blood report files are supported."
    }
    if (sizeBytes <= 0L) {
        return "The selected PDF file is empty."
    }
    if (sizeBytes > MAX_PDF_UPLOAD_BYTES.toLong()) {
        val mbTenths = ((sizeBytes.toDouble() / (1024.0 * 1024.0)) * 10.0).toInt()
        val mbLabel = "${mbTenths / 10}.${mbTenths % 10}"
        return "PDF exceeds the 12 MB limit ($mbLabel MB selected). Please upload a smaller or compressed report."
    }
    return null
}

expect suspend fun pickBloodReportPdf(): PdfPickerResult
