import AVFoundation
import Foundation
import ImageIO
import Security
import UIKit
import UniformTypeIdentifiers

/// A folder that the person picked. The token is a text to keep; it still works after a restart of the app.
enum SharedFolder {
    private static let lock = NSLock()
    private static var open: [String: [URL]] = [:]

    /// For the URL that the document picker gave.
    static func token(for url: URL) throws -> String {
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        return try url.bookmarkData().base64EncodedString()
    }

    /// The folder's name, or nothing if we may not read it any more.
    static func label(_ token: String) -> String { url(token)?.lastPathComponent ?? "" }

    private static func url(_ token: String) -> URL? {
        guard let data = Data(base64Encoded: token), !data.isEmpty else { return nil }
        var old = false
        return try? URL(resolvingBookmarkData: data, bookmarkDataIsStale: &old)
    }

    fileprivate static func start(_ token: String) -> String? {
        guard let url = url(token) else { return nil }
        // False for a folder of our own, which needs no permission. If it was refused, reading fails.
        let access = url.startAccessingSecurityScopedResource()
        guard (try? FileManager.default.contentsOfDirectory(atPath: url.path)) != nil else {
            if access { url.stopAccessingSecurityScopedResource() }
            return nil
        }
        if access { lock.withLock { open[url.path, default: []].append(url) } }
        return url.path
    }

    fileprivate static func stop(_ path: String) {
        lock.withLock { open[path]?.popLast() }?.stopAccessingSecurityScopedResource()
    }
}

/// The key for saved wake passwords. It stays on this phone and opens only while the phone is unlocked.
enum KeychainKey {
    private static let item: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword, kSecAttrService: "com.udppunch.app", kSecAttrAccount: "saved-wake-passwords",
    ]
    private static let lock = NSLock()

    static func get(create: Bool) -> Data? {
        lock.withLock {
            var found: CFTypeRef?
            let status = SecItemCopyMatching(item.merging([kSecReturnData: true]) { $1 } as CFDictionary, &found)
            if status == errSecSuccess { return found as? Data }
            guard status == errSecItemNotFound, create else { return nil }
            var key = Data(count: 32)
            guard key.withUnsafeMutableBytes({ SecRandomCopyBytes(kSecRandomDefault, 32, $0.baseAddress!) }) == errSecSuccess
            else { return nil }
            let new = item.merging([
                kSecValueData: key, kSecAttrAccessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
            ]) { $1 }
            return SecItemAdd(new as CFDictionary, nil) == errSecSuccess ? key : nil
        }
    }
}

/// Small pictures of our own files for the other device.
enum Preview {
    private static let pixels = 250_000_000

    /// A new JPEG without the details inside the original, or nothing. Small: a square.
    static func make(_ path: String, video: Bool, big: Bool) -> Data? {
        let url = URL(fileURLWithPath: path), side = big ? 1600 : 320
        guard let picture = video ? frame(url, big ? side : 2 * side) : photo(url, big ? side : 2 * side) else { return nil }
        let width = CGFloat(picture.width), height = CGFloat(picture.height), room = CGFloat(side)
        let scale = big ? min(1, room / max(width, height)) : room / min(width, height)
        let drawn = CGSize(width: max(1, (width * scale).rounded()), height: max(1, (height * scale).rounded()))
        let size = big ? drawn : CGSize(width: room, height: room)
        guard let sheet = CGContext(
            data: nil, width: Int(size.width), height: Int(size.height), bitsPerComponent: 8, bytesPerRow: 0,
            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
        ) else { return nil }
        sheet.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
        sheet.fill(CGRect(origin: .zero, size: size))
        sheet.interpolationQuality = .high
        sheet.draw(picture, in: CGRect(
            x: (size.width - drawn.width) / 2, y: (size.height - drawn.height) / 2, width: drawn.width, height: drawn.height
        ))
        let out = NSMutableData()
        guard let flat = sheet.makeImage(),
              let file = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(file, flat, [kCGImageDestinationLossyCompressionQuality: big ? 0.82 : 0.72] as CFDictionary)
        return CGImageDestinationFinalize(file) ? out as Data : nil
    }

    /// Turned the way it was taken, at most `side` long.
    private static func photo(_ url: URL, _ side: Int) -> CGImage? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
              let about = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = about[kCGImagePropertyPixelWidth] as? Int, let height = about[kCGImagePropertyPixelHeight] as? Int,
              width > 0, height > 0, width <= pixels / height else { return nil }
        return CGImageSourceCreateThumbnailAtIndex(source, 0, [
            kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: side,
        ] as CFDictionary)
    }

    private static func frame(_ url: URL, _ side: Int) -> CGImage? {
        let maker = AVAssetImageGenerator(asset: AVURLAsset(url: url))
        maker.appliesPreferredTrackTransform = true
        maker.maximumSize = CGSize(width: side, height: side)
        return try? maker.copyCGImage(at: .zero, actualTime: nil)
    }
}

// MARK: - Called by python_host.c, from threads of Python

private func copy(_ data: Data?, _ size: UnsafeMutablePointer<Int>) -> UnsafeMutablePointer<UInt8>? {
    guard let data, !data.isEmpty, let out = malloc(data.count)?.assumingMemoryBound(to: UInt8.self) else { return nil }
    data.copyBytes(to: out, count: data.count)
    size.pointee = data.count
    return out
}

@_cdecl("ios_open_folder")
func openFolder(_ token: UnsafePointer<CChar>) -> UnsafeMutablePointer<CChar>? {
    autoreleasepool { SharedFolder.start(String(cString: token)).flatMap { strdup($0) } }
}

@_cdecl("ios_close_folder")
func closeFolder(_ path: UnsafePointer<CChar>) {
    autoreleasepool { SharedFolder.stop(String(cString: path)) }
}

@_cdecl("ios_preview")
func preview(_ path: UnsafePointer<CChar>, _ video: Int32, _ big: Int32, _ size: UnsafeMutablePointer<Int>) -> UnsafeMutablePointer<UInt8>? {
    autoreleasepool { copy(Preview.make(String(cString: path), video: video != 0, big: big != 0), size) }
}

@_cdecl("ios_secret")
func secret(_ create: Int32, _ size: UnsafeMutablePointer<Int>) -> UnsafeMutablePointer<UInt8>? {
    autoreleasepool { copy(KeychainKey.get(create: create != 0), size) }
}
