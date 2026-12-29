package com.udppunch.app

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.MediaStore
import org.json.JSONArray
import java.io.File
import java.io.IOException

/** Called from phone.py. Reads the picked folder and writes to Downloads, without storage permission. */
object Storage {
    lateinit var context: Context

    /** [[relative name, size, changed in ms, document id], ...] */
    @JvmStatic
    fun list(tree: String, limit: Int): String {
        val root = Uri.parse(tree)
        val out = JSONArray()
        val folders = ArrayDeque(listOf("" to DocumentsContract.getTreeDocumentId(root)))
        while (folders.isNotEmpty() && out.length() < limit) {
            val (path, id) = folders.removeLast()
            val children = DocumentsContract.buildChildDocumentsUriUsingTree(root, id)
            val columns = arrayOf(
                Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE,
                Document.COLUMN_SIZE, Document.COLUMN_LAST_MODIFIED,
            )
            try {
                context.contentResolver.query(children, columns, null, null, null)?.use { row ->
                    while (row.moveToNext() && out.length() < limit) {
                        val name = row.getString(1) ?: continue
                        if (name.startsWith(".") || '/' in name) continue
                        if (row.getString(2) == Document.MIME_TYPE_DIR) {
                            folders.addLast("$path$name/" to row.getString(0))
                        } else if (!row.isNull(3)) {
                            out.put(JSONArray(listOf(path + name, row.getLong(3), row.getLong(4), row.getString(0))))
                        }
                    }
                }
            } catch (_: Exception) {
                continue // this folder is gone or not allowed any more
            }
        }
        return out.toString()
    }

    @JvmStatic
    fun open(tree: String, document: String): Int {
        val uri = DocumentsContract.buildDocumentUriUsingTree(Uri.parse(tree), document)
        return context.contentResolver.openFileDescriptor(uri, "r")?.detachFd() ?: throw IOException("no file")
    }

    /** The folder's name, or nothing if we may not read it any more. */
    @JvmStatic
    fun label(tree: String): String {
        val uri = Uri.parse(tree)
        if (context.contentResolver.persistedUriPermissions.none { it.uri == uri && it.isReadPermission }) return ""
        return DocumentsContract.getTreeDocumentId(uri).substringAfter(':').ifEmpty { "whole storage" }
    }

    private fun folder(device: String, name: String) =
        "${Environment.DIRECTORY_DOWNLOADS}/UDP Punch/$device/" + name.substringBeforeLast('/', "")
            .let { if (it.isEmpty()) "" else "$it/" }

    @JvmStatic
    fun have(device: String, name: String): Boolean {
        val where = "${MediaStore.MediaColumns.RELATIVE_PATH}=? AND ${MediaStore.MediaColumns.DISPLAY_NAME}=?"
        val values = arrayOf(folder(device, name), name.substringAfterLast('/'))
        return context.contentResolver.query(
            MediaStore.Downloads.EXTERNAL_CONTENT_URI, arrayOf(MediaStore.MediaColumns._ID), where, values, null,
        )?.use { it.count > 0 } ?: false
    }

    @JvmStatic
    fun publish(from: String, device: String, name: String): String {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name.substringAfterLast('/'))
            put(MediaStore.MediaColumns.MIME_TYPE, "application/octet-stream") // keeps the name as it is
            put(MediaStore.MediaColumns.RELATIVE_PATH, folder(device, name))
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IOException("refused")
        try {
            resolver.openOutputStream(uri)!!.use { out -> File(from).inputStream().use { it.copyTo(out) } }
            resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
        } catch (error: Exception) {
            resolver.delete(ContentUris.withAppendedId(MediaStore.Downloads.EXTERNAL_CONTENT_URI, ContentUris.parseId(uri)), null, null)
            throw error
        }
        return folder(device, name) + name.substringAfterLast('/')
    }
}
