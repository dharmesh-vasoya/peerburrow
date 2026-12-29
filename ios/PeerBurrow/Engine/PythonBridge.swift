import Foundation
import ImageIO
import UIKit

/// For the screens, which do not know what is behind the bridge.
func makeBridge() -> EngineBridge { PythonBridge() }

/// The one running engine: the Python files that all apps share, inside this app.
final class PythonBridge: EngineBridge {
    /// Python can start only once in a program, so this is shared by all bridges.
    private static let engine = Task.detached {
        try await Python.start()
        try await startSession()
        await PauseInBackground.begin()
    }

    func start() async throws { try await Self.engine.value }

    /// The answer of a method that ends with _json, or of any other, is JSON. A folder is what SharedFolder.token gave.
    func call(_ method: String, _ arguments: [Any]) async throws -> String {
        try await start()
        return try Self.answer(await Python.run("call", ["method": method, "arguments": arguments]))
    }

    /// Waits for a small picture of a file of the other device. Nil if there is none.
    func preview(_ name: String, big: Bool) async -> Data? {
        guard (try? await start()) != nil else { return nil }
        while !Task.isCancelled {
            guard let data = try? await Python.run("preview", ["name": name, "big": big]) else {
                // On its way. Asking again also says that it is still on the screen.
                try? await Task.sleep(nanoseconds: 150_000_000)
                continue
            }
            return Self.isPreview(data) ? data : nil
        }
        return nil
    }

    /// Only a JPEG of a size that we would have made ourselves.
    static func isPreview(_ data: Data) -> Bool {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              CGImageSourceGetType(source) as String? == "public.jpeg",
              let about = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = about[kCGImagePropertyPixelWidth] as? Int, let height = about[kCGImagePropertyPixelHeight] as? Int
        else { return false }
        return (1...1600).contains(width) && (1...1600).contains(height)
    }

    private static func startSession() async throws {
        let files = FileManager.default
        var keys = try files.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appendingPathComponent("keys", isDirectory: true)
        try files.createDirectory(at: keys, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        // No backup: the secret key must not leave this phone.
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try keys.setResourceValues(values)
        let received = try files.url(for: .documentDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appendingPathComponent("PeerBurrow", isDirectory: true)
        try files.createDirectory(at: received, withIntermediateDirectories: true)
        _ = try answer(await Python.run("start", [
            "keys": keys.path, "received": received.path,
            "certificates": Bundle.main.bundlePath + "/app/cacert.pem",
        ]))
    }

    private static func answer(_ data: Data?) throws -> String {
        let text = String(decoding: data ?? Data(), as: UTF8.self)
        guard text.hasPrefix("+") else { throw EngineProblem(text: String(text.dropFirst())) }
        return String(text.dropFirst())
    }
}

enum Python {
    private static let work = DispatchQueue(label: "engine", qos: .userInitiated, attributes: .concurrent)

    static func start() async throws {
        try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, Error>) in
            // A thread of its own, because loading modules needs more stack than a queue has.
            let thread = Thread {
                let app = Bundle.main.bundlePath
                let library = app + "/python/lib/python3.13"
                let places: [String] = [library, library + "/lib-dynload", library + "/site-packages", app + "/app"]
                let paths: [UnsafeMutablePointer<CChar>?] = places.map { strdup($0) }
                defer { paths.forEach { free($0) } }
                if let problem = host_start(app + "/python", paths.map { UnsafePointer($0) }, Int32(paths.count)) {
                    done.resume(throwing: EngineProblem(text: "The engine did not start: " + String(cString: problem)))
                    return
                }
                done.resume(with: Result { _ = try call("phone", "loaded", "") })
            }
            thread.stackSize = 8 << 20
            thread.start()
        }
    }

    /// Runs a function of phone.py away from the main thread. Nil if it gave None.
    static func run(_ function: String, _ what: [String: Any] = [:], module: String = "phone") async throws -> Data? {
        guard JSONSerialization.isValidJSONObject(what) else { throw EngineProblem(text: "This cannot be passed to the engine.") }
        let text = String(decoding: try JSONSerialization.data(withJSONObject: what), as: UTF8.self)
        return try await withCheckedThrowingContinuation { done in
            work.async { done.resume(with: Result { try call(module, function, text) }) }
        }
    }

    /// Waits, so never from the main thread.
    static func call(_ module: String, _ function: String, _ text: String) throws -> Data? {
        var data: UnsafeMutablePointer<UInt8>?
        var size = 0
        let result = Int(host_call(module, function, text, &data, &size))
        defer { free(data) }
        if result == HOST_NOTHING { return nil }
        guard result == HOST_ANSWER, let data else { throw EngineProblem(text: "Something went wrong in the engine.") }
        return Data(bytes: data, count: size)
    }
}

/// iOS stops apps that are not on the screen after about half a minute. The link is ended cleanly before that,
/// so the other device knows. Waiting for remote wake goes on when the app is opened again.
@MainActor
enum PauseInBackground {
    private static var away = false
    private static var last: Task<Void, Never>?  // pause and resume, one after the other

    static func begin() {
        let center = NotificationCenter.default
        center.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { left() }
        }
        center.addObserver(forName: UIApplication.willEnterForegroundNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { cameBack() }
        }
    }

    static func left() {
        away = true
        let app = UIApplication.shared
        var permit = UIBackgroundTaskIdentifier.invalid
        let end = {
            if permit != .invalid { app.endBackgroundTask(permit) }
            permit = .invalid
        }
        permit = app.beginBackgroundTask(withName: "End the link") { end() }
        let before = last
        last = Task {
            await before?.value
            // A short look at another app does no harm, for example to send a code.
            while away, app.backgroundTimeRemaining > 8, let busy = try? await Python.run("busy"), !busy.isEmpty {
                try? await Task.sleep(nanoseconds: 500_000_000)
            }
            if away { _ = try? await Python.run("pause") }
            end()
        }
    }

    static func cameBack() {
        away = false
        let before = last
        last = Task {
            await before?.value
            _ = try? await Python.run("resume")
        }
    }
}
