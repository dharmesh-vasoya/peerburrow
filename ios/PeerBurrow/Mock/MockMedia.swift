import AVFoundation
import Network
import UIKit

/// The invented files of the other device.
struct MockFile {
    let name: String, size: Int, seed: Int, time: Int, picture: Bool

    init(_ name: String, _ size: Int, _ seed: Int, days: Int = 0, dated: Bool = true, picture: Bool = true) {
        (self.name, self.size, self.seed, self.picture) = (name, size, seed, picture)
        let day = Calendar.current.date(byAdding: .day, value: -days, to: Calendar.current.startOfDay(for: Date()))!
        time = dated ? Int(day.timeIntervalSince1970) + 60 - seed : 0
    }

    var kind: String { name.hasSuffix("jpg") || name.hasSuffix("heic") ? "photo" : name.hasSuffix("mp4") || name.hasSuffix("avi") ? "video" : "" }

    static let all: [MockFile] = {
        var all = [MockFile("clips/sunset.mp4", 481_500, 2), MockFile("clips/old-camera.avi", 7_300_000, 3, picture: false),
                   MockFile("clips/too-old.mp4", 5_100_000, 4), MockFile("scan.heic", 1_900_000, 5, picture: false),
                   MockFile("letters/invoice.pdf", 120_400, 6), MockFile("letters/locked.docx", 48_100, 7), MockFile("readme.txt", 640, 8)]
        for i in 0..<72 {
            let folder = i % 3 == 0 ? "Mountains/" : i % 7 == 0 ? "Lakes/" : ""
            all.append(MockFile("\(folder)IMG_\(4210 - i).jpg", 1_400_000 + i * 53_117, i, days: i < 9 ? 0 : i < 17 ? 1 : i * 2))
        }
        all.append(MockFile("from-a-friend.jpg", 910_000, 80, dated: false))
        return all
    }()
}

/// Landscapes, always the same for a number.
enum MockPicture {
    private static let skies: [(UInt32, UInt32, UInt32)] = [
        (0x9CCBF7, 0xDCEBFB, 0x3C5570), (0x9FD3C3, 0xDDF1E2, 0x3E5B50), (0xFFCF8A, 0xFFF0D2, 0x6A5236),
        (0x86BCDD, 0xD6ECF5, 0x3A5A70), (0xFF9A5C, 0xFFD2A0, 0x6E4028), (0x6E4B8E, 0xD88A7A, 0x3A2450), (0x18234E, 0x5A6BA0, 0x10162E),
    ]

    static func jpeg(_ seed: Int, big: Bool) -> Data {
        let tall = seed % 4 == 1
        let size = !big ? CGSize(width: 320, height: 320) : tall ? CGSize(width: 1200, height: 1600) : CGSize(width: 1600, height: 1200)
        return image(seed, size).jpegData(compressionQuality: 0.8)!
    }

    static func image(_ seed: Int, _ size: CGSize, moved: Double = 0) -> UIImage {
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let (top, bottom, hill) = skies[seed % skies.count]
        return UIGraphicsImageRenderer(size: size, format: format).image { page in
            let paint = page.cgContext
            paint.drawLinearGradient(CGGradient(colorsSpace: nil, colors: [colour(top).cgColor, colour(bottom).cgColor] as CFArray, locations: nil)!,
                                     start: .zero, end: CGPoint(x: 0, y: size.height * 0.7), options: .drawsAfterEndLocation)
            let sun = size.width * 0.16
            colour(0xFFF6D8).setFill()
            paint.fillEllipse(in: CGRect(x: size.width * (0.2 + Double(seed * 37 % 50) / 100), y: size.height * (0.16 + moved * 0.4), width: sun, height: sun))
            for ridge in 0..<3 {
                let path = UIBezierPath(), base = size.height * (0.55 + Double(ridge) * 0.14), wave = Double(seed * 3 + ridge * 5)
                path.move(to: CGPoint(x: 0, y: size.height))
                for step in 0...80 {
                    let x = Double(step) / 80
                    path.addLine(to: CGPoint(x: size.width * x, y: base + size.height * (0.06 * sin(x * 6 + wave) + 0.03 * sin(x * 13 + wave * 2))))
                }
                path.addLine(to: CGPoint(x: size.width, y: size.height))
                colour(hill).withAlphaComponent([0.45, 0.65, 1][ridge]).setFill()
                path.fill()
            }
        }
    }

    private static func colour(_ value: UInt32) -> UIColor {
        UIColor(red: CGFloat(value >> 16 & 255) / 255, green: CGFloat(value >> 8 & 255) / 255, blue: CGFloat(value & 255) / 255, alpha: 1)
    }

    /// Twenty seconds of a sunset.
    static func video() async throws -> Data {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("sunset.mp4"), size = CGSize(width: 640, height: 360)
        try? FileManager.default.removeItem(at: file)
        let writer = try AVAssetWriter(outputURL: file, fileType: .mp4)
        writer.shouldOptimizeForNetworkUse = true
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: size.width, AVVideoHeightKey: size.height,
        ])
        let frames = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
        writer.add(input)
        writer.startWriting()
        writer.startSession(atSourceTime: .zero)
        for number in 0..<100 {
            while !input.isReadyForMoreMediaData { try await Task.sleep(nanoseconds: 5_000_000) }
            var buffer: CVPixelBuffer?
            CVPixelBufferCreate(nil, Int(size.width), Int(size.height), kCVPixelFormatType_32BGRA, nil, &buffer)
            guard let buffer else { break }
            CVPixelBufferLockBaseAddress(buffer, [])
            CGContext(data: CVPixelBufferGetBaseAddress(buffer), width: Int(size.width), height: Int(size.height), bitsPerComponent: 8,
                      bytesPerRow: CVPixelBufferGetBytesPerRow(buffer), space: CGColorSpaceCreateDeviceRGB(),
                      bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)?
                .draw(image(2, size, moved: Double(number) / 100).cgImage!, in: CGRect(origin: .zero, size: size))
            CVPixelBufferUnlockBaseAddress(buffer, [])
            frames.append(buffer, withPresentationTime: CMTime(value: CMTimeValue(number), timescale: 5))
        }
        input.markAsFinished()
        await writer.finishWriting()
        return try Data(contentsOf: file)
    }
}

/// A small web server on this device, like the ones of the real engine: a page and a video.
final class MockServer: @unchecked Sendable {
    private(set) var port: UInt16 = 0
    private var listener: NWListener?
    private lazy var video = Task { try await MockPicture.video() }

    func start() async throws {
        let options = NWParameters.tcp
        options.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: .any)
        let listener = try NWListener(using: options)
        self.listener = listener
        listener.newConnectionHandler = { [weak self] guest in
            guest.start(queue: .global())
            self?.read(guest, Data())
        }
        listener.start(queue: .global())
        while listener.port == nil || listener.port == .any { try await Task.sleep(nanoseconds: 20_000_000) }
        port = listener.port!.rawValue
    }

    private func read(_ guest: NWConnection, _ before: Data) {
        guest.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, ended, _ in
            let all = before + (data ?? Data())
            guard let self, let end = all.range(of: Data("\r\n\r\n".utf8)) else {
                if ended { guest.cancel() } else { self?.read(guest, all) }
                return
            }
            let request = String(decoding: all[..<end.lowerBound], as: UTF8.self)
            Task {
                let answer = await self.answer(request)
                guest.send(content: answer, contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { _ in guest.cancel() })
            }
        }
    }

    private func answer(_ request: String) async -> Data {
        let path = request.split(separator: " ").dropFirst().first ?? "/"
        if path.hasPrefix("/broken") { return head("200 OK", "video/x-msvideo", 9) + Data("no video.".utf8) }
        if path.hasPrefix("/video"), let all = try? await video.value {
            guard let range = request.lowercased().range(of: #"range: bytes=\d+-\d*"#, options: .regularExpression) else {
                return head("200 OK", "video/mp4", all.count) + all
            }
            let ends = request.lowercased()[range].dropFirst("range: bytes=".count).split(separator: "-").compactMap { Int($0) }
            let first = min(ends[0], all.count), stop = min(ends.count > 1 ? ends[1] + 1 : all.count, all.count)
            return head("206 Partial Content", "video/mp4", stop - first, "Content-Range: bytes \(first)-\(stop - 1)/\(all.count)\r\n") + all[first..<stop]
        }
        let page = Data("""
        <!doctype html><meta name=viewport content="width=device-width"><title>Notes</title>
        <body style="font:18px -apple-system;margin:24px"><h1>Notes of the other device</h1><p>This page came through the link.</p>
        """.utf8)
        return head("200 OK", "text/html; charset=utf-8", page.count) + page
    }

    private func head(_ status: String, _ kind: String, _ length: Int, _ more: String = "") -> Data {
        Data("HTTP/1.1 \(status)\r\nContent-Type: \(kind)\r\nContent-Length: \(length)\r\nAccept-Ranges: bytes\r\n\(more)Connection: close\r\n\r\n".utf8)
    }
}
