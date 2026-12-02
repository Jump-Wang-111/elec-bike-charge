package com.jumpwang.evcharge

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.net.Uri
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.io.InputStream

/** 二维码里认出来的码: type 是 QrCode.TYPE_DEVICE(设备码)或 TYPE_CHANNEL(插口码); code 是那一串数字 */
data class QrCode(val type: String, val code: String) {
    companion object {
        const val TYPE_DEVICE = "device"      // 整台设备的码: 链接里 q= 后面的; 查的时候 qrCodeType=device
        const val TYPE_CHANNEL = "channel"    // 单个插口的码: 链接里 c= 后面的; 查的时候 qrCodeType=channel
    }
}

/** 从相册图片中识别充电桩二维码, 取出设备码或插口号 */
object QrDecode {

    /** 尝试多种方式解码（原图/缩放/旋转/二值化），返回二维码原始文本 */
    fun decodeRaw(uri: Uri, resolver: (Uri) -> InputStream?): String? {
        val bmp = decodeScaled(uri, resolver) ?: return null
        val candidates = mutableListOf<Bitmap>(bmp)
        // 旋转90/180/270的副本
        for (deg in listOf(90, 180, 270)) {
            val m = Matrix().apply { postRotate(deg.toFloat()) }
            candidates.add(Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, m, true))
        }
        for (c in candidates) {
            readQr(c)?.let { return it }
        }
        return null
    }

    /** 解码并取出设备码或插口号 */
    fun decodeQr(uri: Uri, resolver: (Uri) -> InputStream?): QrCode? =
        decodeRaw(uri, resolver)?.let { extract(it) }

    private fun decodeScaled(
        uri: Uri,
        resolver: (Uri) -> InputStream?,
        maxDim: Int = 2000,
    ): Bitmap? = try {
        val ins = resolver(uri) ?: return null
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeStream(ins, null, opts)
        ins.close()
        var sample = 1
        while (opts.outWidth / sample > maxDim || opts.outHeight / sample > maxDim) sample *= 2
        val ins2 = resolver(uri) ?: return null
        val o2 = BitmapFactory.Options().apply { inSampleSize = sample }
        val b = BitmapFactory.decodeStream(ins2, null, o2)
        ins2.close()
        b
    } catch (e: Exception) {
        null
    }

    private fun readQr(bmp: Bitmap): String? {
        return try {
            val pixels = IntArray(bmp.width * bmp.height)
            bmp.getPixels(pixels, 0, bmp.width, 0, 0, bmp.width, bmp.height)
            val src = RGBLuminanceSource(bmp.width, bmp.height, pixels)
            val reader = QRCodeReader()
            val hints = mapOf(DecodeHintType.TRY_HARDER to true)
            val tries = listOf(
                BinaryBitmap(HybridBinarizer(src)),
                BinaryBitmap(HybridBinarizer(src.invert())),
            )
            var result: String? = null
            for (t in tries) {
                try {
                    result = reader.decode(t, hints).text
                    break
                } catch (_: Exception) {
                }
            }
            result
        } catch (e: Exception) {
            null
        }
    }

    /**
     * 从二维码内容里取出码。平台的二维码是链接 http://wx.99cda.com/cda-wx/wb.do?w=…&q=<设备号> 或 …&c=<插口号>
     * (桩上每个插口贴的是 c= 的那种); 两种都指向一台桩, 只是查的时候类型不同。
     * 不带链接的纯数字只当设备码: 两种码光看数字分不出来
     */
    fun extract(content: String): QrCode? {
        val t = content.trim()
        if (t.matches(Regex("^0?4\\d{14,15}$"))) return QrCode(QrCode.TYPE_DEVICE, t)
        if (!t.contains("wb.do")) return null
        Regex("[?&]q=(\\d{12,20})").find(t)?.let { return QrCode(QrCode.TYPE_DEVICE, it.groupValues[1]) }
        Regex("[?&]c=(\\d{12,20})").find(t)?.let { return QrCode(QrCode.TYPE_CHANNEL, it.groupValues[1]) }
        return null
    }
}
