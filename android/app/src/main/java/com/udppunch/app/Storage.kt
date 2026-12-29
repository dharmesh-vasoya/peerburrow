package com.udppunch.app

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageDecoder
import android.media.MediaMetadataRetriever
import android.media.ThumbnailUtils
import android.net.Uri
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.MediaStore
import android.util.Size
import org.json.JSONArray
import java.io.ByteArrayOutputStream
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

    /** A new JPEG without the details inside the original, or nothing. Small: a square. */
    @JvmStatic
    fun preview(tree: String, document: String, big: Boolean): ByteArray {
        val uri = DocumentsContract.buildDocumentUriUsingTree(Uri.parse(tree), document)
        val side = if (big) 1600 else 320
        return try {
            val video = context.contentResolver.getType(uri)?.startsWith("video/") == true
            val picture = when {
                video -> frame(uri, if (big) side else 2 * side)
                big -> decode(uri, side)
                else -> try {
                    context.contentResolver.loadThumbnail(uri, Size(side, side), null)
                } catch (_: Exception) {
                    decode(uri, 2 * side)
                }
            }
            val scale = minOf(1f, side.toFloat() / maxOf(picture.width, picture.height))
            val right = if (!big) ThumbnailUtils.extractThumbnail(picture, side, side)
            else if (scale == 1f) picture
            else Bitmap.createScaledBitmap(
                picture, maxOf(1, (picture.width * scale).toInt()), maxOf(1, (picture.height * scale).toInt()), true,
            )
            val flat = Bitmap.createBitmap(right.width, right.height, Bitmap.Config.ARGB_8888)
            Canvas(flat).apply { drawColor(Color.WHITE); drawBitmap(right, 0f, 0f, null) }
            ByteArrayOutputStream().also { flat.compress(Bitmap.CompressFormat.JPEG, if (big) 82 else 72, it) }.toByteArray()
        } catch (_: Exception) {
            ByteArray(0)
        } catch (_: OutOfMemoryError) {
            ByteArray(0)
        }
    }

    private fun frame(uri: Uri, side: Int): Bitmap = MediaMetadataRetriever().use {
        it.setDataSource(context, uri)
        it.getScaledFrameAtTime(0, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, side, side) ?: throw IOException("no picture")
    }

    /** Turned the way it was taken, at most [side] long. */
    private fun decode(uri: Uri, side: Int): Bitmap =
        ImageDecoder.decodeBitmap(ImageDecoder.createSource(context.contentResolver, uri)) { decoder, info, _ ->
            decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            val scale = side.toFloat() / maxOf(info.size.width, info.size.height)
            if (scale < 1) decoder.setTargetSize(
                maxOf(1, (info.size.width * scale).toInt()), maxOf(1, (info.size.height * scale).toInt()),
            )
        }

    /** The folder's name, or nothing if we may not read it any more. */
    @JvmStatic
    fun label(tree: String): String {
        val uri = Uri.parse(tree)
        if (context.contentResolver.persistedUriPermissions.none { it.uri == uri && it.isReadPermission }) return ""
        return DocumentsContract.getTreeDocumentId(uri).substringAfter(':').ifEmpty { "whole storage" }
    }

    private fun folder(device: String, name: String) =
        "${Environment.DIRECTORY_DOWNLOADS}/PeerBurrow/$device/" + name.substringBeforeLast('/', "")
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
