import AVFoundation
import CryptoKit
import UniformTypeIdentifiers
import XCTest
@testable import PeerBurrow

/// Runs on a simulator in GitHub Actions. The larger part is in engine_test.py and in the tests that all apps share.
final class EngineTests: XCTestCase {
    private let bridge = PythonBridge()

    override func setUp() async throws {
        continueAfterFailure = false
        try await bridge.start()
        let folder = Bundle(for: EngineTests.self).resourcePath! + "/python"
        XCTAssertNil(try Python.call("site", "addsitedir", folder))
    }

    // MARK: - Tests written in Python

    func testCryptoAndSystem() async throws { try await python("engine_test.CryptoTest", "engine_test.SystemTest") }
    func testTwoDevices() async throws { try await python("engine_test.TwoDevicesTest") }
    func testSharedSession() async throws { try await python("test_session") }
    func testSharedMeet() async throws { try await python("test_meet") }
    func testSharedPunch() async throws { try await python("test_punch") }
    func testSharedStreams() async throws { try await python("test_streams") }
    func testSharedMedia() async throws { try await python("test_media") }

    private func python(_ modules: String...) async throws {
        let data = try await Python.run("run", ["modules": modules], module: "engine_test")
        let report = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(data)) as? [String: Any])
        print(report["report"] ?? "")
        XCTAssertEqual(report["ok"] as? Bool, true, report["report"] as? String ?? "")
        XCTAssertGreaterThan(report["ran"] as? Int ?? 0, 0)
        // Without a network the tests would skip themselves and prove nothing.
        XCTAssertEqual((report["skipped"] as? [String])?.filter { $0.contains("needs a network") }, [])
    }

    // MARK: - The whole way: Swift, Python, the link, and another device

    func testAppWithAnotherDevice() async throws {
        let files = FileManager.default
        let room = files.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let ours = room.appendingPathComponent("Our photos"), theirs = room.appendingPathComponent("theirs")
        for folder in [ours, theirs] { try files.createDirectory(at: folder, withIntermediateDirectories: true) }
        try picture(1200, 800, UTType.jpeg, ours.appendingPathComponent("photo.jpg"))
        try picture(500, 900, UTType.png, ours.appendingPathComponent("tall.png"))
        try await film(ours.appendingPathComponent("film.mp4"))
        try Data("no picture".utf8).write(to: ours.appendingPathComponent("broken.jpg"))
        let big = Data((0..<3_000_000).map { _ in UInt8.random(in: 0...255) })
        try big.write(to: theirs.appendingPathComponent("big.bin"))
        try files.copyItem(at: ours.appendingPathComponent("film.mp4"), to: theirs.appendingPathComponent("film.mp4"))
        let received = files.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("PeerBurrow/other")
        try? files.removeItem(at: received)

        // Problems arrive as text.
        await problem("Not connected.") { try await self.bridge.call("say", ["x"]) }
        await problem("This folder is no longer available. Choose it again.") {
            try await self.bridge.call("begin", ["other", "bm90IGEgYm9va21hcms="])
        }
        let nobody = try await read("devices_json") as? [String]
        XCTAssertEqual(nobody, [])

        let token = try SharedFolder.token(for: ours)
        XCTAssertEqual(SharedFolder.label(token), "Our photos")
        let none = try await bridge.call("begin", ["other", token])
        XCTAssertEqual(none, "null")
        let code = try await Python.run("begin_other", ["home": room.appendingPathComponent("home").path, "folder": theirs.path],
                                        module: "engine_test")
        try await phase("code")
        _ = try await bridge.call("submit_code", [String(decoding: XCTUnwrap(code), as: UTF8.self)])
        try await other("submit_code", [try await state()["code"] as! String])
        try await phase("confirm")
        let safety = try await state()["safety"] as? String
        let theirSafety = try await other(read: "safety") as? String
        XCTAssertEqual(safety, theirSafety)
        _ = try await bridge.call("confirm", [true])
        try await other("confirm", [true])
        try await phase("connected")
        let label = try await state()["folder"] as? String
        XCTAssertEqual(label, "Our photos")

        // A download lands in the folder that the Files app shows.
        try await until("their list") { (try await self.read("remote_files_json") as? [Any])?.count == 2 }
        _ = try await bridge.call("get", ["big.bin"])
        try await until("the download") {
            (try await self.state()["downloads"] as? [[String: Any]])?.first?["status"] as? String == "saved"
        }
        let got = try Data(contentsOf: received.appendingPathComponent("big.bin"))
        XCTAssertEqual(SHA256.hash(data: got), SHA256.hash(data: big))

        // The other device sees our photos and the video, made here by iOS.
        try await until("our list") { (try await self.other(read: "shared_count") as? Int) == 2 }
        for (name, large, width, height) in [
            ("photo.jpg", false, 320, 320), ("photo.jpg", true, 1200, 800), ("tall.png", true, 500, 900), ("film.mp4", false, 320, 320),
        ] {
            let data = try await theirPreview(name, large)
            XCTAssertTrue(PythonBridge.isPreview(data), name)
            let image = try XCTUnwrap(UIImage(data: data)?.cgImage)
            XCTAssertEqual([image.width, image.height], [width, height], name)
        }
        let broken = try await theirPreview("broken.jpg", false)
        XCTAssertTrue(broken.isEmpty)
        XCTAssertFalse(PythonBridge.isPreview(try Data(contentsOf: ours.appendingPathComponent("tall.png"))))

        // We play their video through 127.0.0.1, which App Transport Security has to allow.
        let played = try await read("play", ["film.mp4"]) as? String
        let address = try XCTUnwrap(played)
        XCTAssertTrue(address.hasPrefix("http://127.0.0.1:"))
        var request = URLRequest(url: try XCTUnwrap(URL(string: address)))
        request.setValue("bytes=10-109", forHTTPHeaderField: "Range")
        let (part, answer) = try await URLSession.shared.data(for: request)
        XCTAssertEqual((answer as? HTTPURLResponse)?.statusCode, 206)
        XCTAssertEqual(part, try Data(contentsOf: theirs.appendingPathComponent("film.mp4"))[10..<110])
        let playable = try await AVURLAsset(url: request.url!).load(.isPlayable, .duration)
        XCTAssertTrue(playable.0)
        XCTAssertEqual(playable.1.seconds, 1, accuracy: 0.2)

        // A short look at another app keeps the link.
        await notify(UIApplication.didEnterBackgroundNotification)
        try await Task.sleep(nanoseconds: 1_500_000_000)
        await notify(UIApplication.willEnterForegroundNotification)
        try await phase("connected")

        // iOS is about to stop the app: the other device hears of it at once.
        _ = try await Python.run("pause")
        try await phase("ended")
        let reason = try await other(read: "reason") as? String
        XCTAssertEqual(reason, "the other side left")
        _ = try await Python.run("resume")
        let paired = try await read("devices_json") as? [String]
        XCTAssertEqual(paired, ["other"])
        // Without a link there is nothing to wait for: the helper servers are left at once, and used again later.
        await notify(UIApplication.didEnterBackgroundNotification)
        try await until("the pause") { try await self.paused() }
        await notify(UIApplication.willEnterForegroundNotification)
        try await until("going on") { try await !self.paused() }
        _ = try await bridge.call("forget", ["other"])
        _ = try await bridge.call("back_to_start", [])
    }

    // MARK: - Tools

    @MainActor
    private func notify(_ name: Notification.Name) { NotificationCenter.default.post(name: name, object: nil) }

    private func paused() async throws -> Bool {
        try await Python.run("is_paused", module: "engine_test") == Data("yes".utf8)
    }

    private func json(_ text: String) throws -> Any {
        try JSONSerialization.jsonObject(with: Data(text.utf8), options: .fragmentsAllowed)
    }

    private func read(_ method: String, _ arguments: [Any] = []) async throws -> Any {
        try json(await bridge.call(method, arguments))
    }

    private func state() async throws -> [String: Any] {
        let state = try await read("state_json") as? [String: Any]
        return try XCTUnwrap(state)
    }

    @discardableResult
    private func other(_ method: String = "", _ arguments: [Any] = [], read: String = "phase") async throws -> Any {
        let data = try await Python.run("other_does", ["method": method, "arguments": arguments, "read": read], module: "engine_test")
        return try json(String(decoding: XCTUnwrap(data), as: UTF8.self))
    }

    private func theirPreview(_ name: String, _ big: Bool) async throws -> Data {
        for _ in 0..<100 {
            if let data = try await Python.run("other_preview", ["name": name, "big": big], module: "engine_test") { return data }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        throw EngineProblem(text: "no answer for \(name)")
    }

    private func phase(_ wanted: String) async throws {
        try await until(wanted) {
            let here = try await self.state()["phase"] as? String, there = try await self.other() as? String
            return here == wanted && there == wanted
        }
    }

    private func until(_ what: String, _ check: () async throws -> Bool) async throws {
        for _ in 0..<300 {
            if try await check() { return }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        let now = try await bridge.call("state_json", [])
        XCTFail("Waited in vain for \(what): \(now)")
    }

    private func problem(_ text: String, _ work: () async throws -> String) async {
        do {
            let answer = try await work()
            XCTFail("No problem, but \(answer)")
        } catch { XCTAssertEqual(error.localizedDescription, text) }
    }

    private func picture(_ width: Int, _ height: Int, _ type: UTType, _ url: URL) throws {
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let image = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: format).image { sheet in
            UIColor.systemTeal.setFill()
            sheet.fill(CGRect(x: 0, y: 0, width: width / 2, height: height))
        }
        try XCTUnwrap(type == .png ? image.pngData() : image.jpegData(compressionQuality: 0.9)).write(to: url)
    }

    /// One second in one colour.
    private func film(_ url: URL) async throws {
        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: 640, AVVideoHeightKey: 480,
        ])
        let frames = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
        writer.add(input)
        XCTAssertTrue(writer.startWriting())
        writer.startSession(atSourceTime: .zero)
        var frame: CVPixelBuffer?
        CVPixelBufferCreate(nil, 640, 480, kCVPixelFormatType_32BGRA, nil, &frame)
        for number in 0..<10 {
            while !input.isReadyForMoreMediaData { try await Task.sleep(nanoseconds: 10_000_000) }
            XCTAssertTrue(frames.append(frame!, withPresentationTime: CMTime(value: CMTimeValue(number), timescale: 10)))
        }
        input.markAsFinished()
        writer.endSession(atSourceTime: CMTime(value: 1, timescale: 1))
        await writer.finishWriting()
        XCTAssertEqual(writer.status, .completed)
    }
}
