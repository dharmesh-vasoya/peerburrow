import Foundation

func makeBridge() -> EngineBridge {
    if CommandLine.arguments.contains("-new") { // tests begin with an app that was never used
        Bookmark.forget("folder")
        Bookmark.forget("wake folder")
    }
    if CommandLine.arguments.contains("-shared") {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("Holiday pictures")
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        _ = try? Bookmark.save(folder, "folder")
    }
    return MockBridge()
}

/// An engine that invents everything. "windows" answers by itself, "linux-pc" must be woken
/// (password: open sesame), "old-laptop" has an old version, no photos, and loses the link once.
actor MockBridge: EngineBridge {
    private var state: [String: Any] = [
        "phase": "idle", "reason": "", "device": "", "folder": "", "shared_count": 0, "code": "", "safety": "", "peer": "",
        "wake_sent": false, "saved_key_used": false, "version": "1.4", "their_version": "", "other_version": false,
        "messages": [[String: Any]](), "remote_version": 0,
    ]
    private var devices = ["linux-pc", "old-laptop", "windows"]
    private var wake: [String: Any] = ["password_set": false, "folder": "", "devices": [String](), "remembered": ["windows"]]
    private var log: [[String: String]] = []
    private var downloads: [String: [String: Any]] = [:]
    private var files: [MockFile] = []
    private var offers: [[String: Any]] = []
    private var run = 0
    private let server = MockServer()

    func start() async throws {
        if CommandLine.arguments.contains("-new") { devices = [] }
        try await server.start()
        note("Ready, using helper servers only while connecting")
    }

    func preview(_ name: String, big: Bool) async -> Data? {
        guard let file = files.first(where: { $0.name == name }), file.picture else { return Data() }
        return MockPicture.jpeg(file.seed, big: big)
    }

    func call(_ method: String, _ arguments: [Any]) async throws -> String {
        let text = arguments.first as? String ?? ""
        switch method {
        case "state_json":
            var now = state
            now["log"] = log
            now["downloads"] = downloads.map { $1.merging(["name": $0]) { a, _ in a } }
            now["offers"] = offers
            return json(json(now)) // the engine answers with a text that is JSON itself
        case "devices_json": return json(json(devices))
        case "wake_settings_json": return json(json(wake))
        case "remote_files_json":
            return json(json(files.map { ["name": $0.name, "size": $0.size, "kind": $0.kind, "time": $0.time] as [String: Any] }))
        case "begin": try begin(text, arguments, paired: false)
        case "connect": try begin(text, arguments, paired: true)
        case "submit_code":
            guard text.hasPrefix("PB1") else { throw EngineProblem(text: "Code not accepted: this is not a complete code.") }
            state["safety"] = "20931 48817 03562 77140 91526 30088 64213 15907 42650 08834 57391 26048"
            state["phase"] = "confirm"
        case "confirm":
            state["safety"] = ""
            state["phase"] = "code"
            if arguments.first as? Bool == true {
                let device = state["device"] as? String ?? ""
                devices = Set(devices + [device]).sorted()
                note("\(device) accepted, its key is saved")
                connecting()
            } else { note("Safety numbers differ: refused, nothing saved") }
        case "wake_now":
            state["wake_sent"] = true
            note("Waking \(state["device"] ?? "")")
            if text == "open sesame" {
                if arguments.last as? Bool == true, let device = state["device"] as? String { remember(device, true) }
                later(1.5) { $0.connecting() }
            }
        case "disconnect":
            run += 1
            state["phase"] = "ended"
            state["reason"] = "disconnected by you"
            (files, offers, downloads) = ([], [], [:])
            note("Ended: disconnected by you")
        case "say":
            say(true, text)
            later(1) { $0.say(false, "Got it: \(text)") }
        case "get": get(text)
        case "refresh": note("List of files asked for again")
        case "open_web":
            let port = arguments.first as? Int ?? 0
            let url = "http://\(state["device"] ?? "device").localhost:\(server.port)/"
            offers = offers.map { $0["port"] as? Int == port ? $0.merging(["url": url]) { _, new in new } : $0 }
            return json(url)
        case "play":
            if text == "clips/too-old.mp4" { throw EngineProblem(text: "To play videos, \(state["device"] ?? "") needs version 1.3 or newer. You can download it.") }
            return json("http://127.0.0.1:\(server.port)/\(text.hasSuffix("avi") ? "broken" : "video")/clip")
        case "set_wake_password":
            if !text.isEmpty && text.count < 8 { throw EngineProblem(text: "The password needs at least 8 characters.") }
            wake["password_set"] = !text.isEmpty
            if text.isEmpty { wake["devices"] = [String]() }
            note(text.isEmpty ? "Remote wake is off" : "Remote wake password set")
        case "allow_wake":
            let on = arguments.last as? Bool == true
            if on && wake["password_set"] as? Bool != true { throw EngineProblem(text: "Set a wake password first.") }
            var allowed = Set(wake["devices"] as? [String] ?? [])
            if on { allowed.insert(text) } else { allowed.remove(text) }
            wake["devices"] = allowed.sorted()
            note("\(text) \(on ? "may" : "may not") wake this device")
        case "forget_wake_password": remember(text, false)
        case "forget":
            devices.removeAll { $0 == text }
            wake["devices"] = (wake["devices"] as? [String] ?? []).filter { $0 != text }
            note("\(text) forgotten: it has no access any more")
        default: throw EngineProblem(text: "The mock does not know \(method).")
        }
        return "null"
    }

    // ------------------------------------------------------------ what happens later

    private func begin(_ device: String, _ arguments: [Any], paired: Bool) throws {
        if device.range(of: "^[A-Za-z0-9_-]+$", options: .regularExpression) == nil {
            throw EngineProblem(text: "Give the other device a short name: letters, digits, - and _ only.")
        }
        run += 1
        let folder = URL(fileURLWithPath: arguments.last as? String ?? "").lastPathComponent
        let shares = (arguments.last as? String ?? "") != ""
        state.merge(["phase": "preparing", "device": device, "reason": "", "folder": shares ? folder : "", "messages": [[String: Any]](),
                     "shared_count": shares ? 12 : 0, "wake_sent": false, "saved_key_used": false, "their_version": "", "other_version": false,
                     "code": "PB1-Zm9yIHRlc3Rpbmcgb25seSwgdGhpcyBpcyBub3QgYSBrZXkgYW5kIG5vdCBhbiBhZGRyZXNzLCBqdXN0IHNvbWUgdGV4dA"]) { $1 }
        note(shares ? "Sharing, read only: \(folder)" : "Sharing nothing, only receiving")
        later(0.8) { mock in
            mock.state["phase"] = paired ? "calling" : "code"
            if paired { mock.note("Calling \(device)") }
            if paired && device != "linux-pc" { mock.later(2) { $0.connecting() } }
        }
    }

    private func connecting() {
        state["phase"] = "connecting"
        later(1) { $0.connected() }
    }

    private func connected() {
        let device = state["device"] as? String ?? "", old = device == "old-laptop"
        state.merge(["phase": "connected", "peer": "192.0.2.10:40000 (internet)", "their_version": old ? "1.2" : "1.4", "other_version": old,
                     "remote_version": (state["remote_version"] as? Int ?? 0) + 1]) { $1 }
        files = old ? [MockFile("notes.txt", 812, 0), MockFile("report.pdf", 2_345_678, 1)] : MockFile.all
        offers = old ? [] : [["port": 8080, "name": "Notes", "url": ""], ["port": 8443, "name": "Router page", "url": ""]]
        note("Connected to \(device) at 192.0.2.10:40000 (internet), encrypted")
        note("\(device) has version \(old ? "1.2" : "1.4")")
        if !old { say(false, "Hello, the pictures of the mountains are in the folder.") }
        if old {
            later(4) { mock in
                mock.state["phase"] = "reconnecting"
                mock.note("Link to \(device) lost, trying again for a minute. Messages wait, downloads pause.")
                mock.later(5) { $0.state["phase"] = "connected" }
            }
        }
    }

    private func get(_ name: String) {
        for file in files where name == "*" || file.name == name {
            if downloads[file.name]?["status"] as? String == "saved" { continue }
            downloads[file.name] = ["status": "waiting", "percent": 0, "note": ""]
            if file.name == "letters/locked.docx" {
                later(0.5) { $0.downloads[file.name] = ["status": "failed", "percent": 0, "note": "The file cannot be read there."] }
                continue
            }
            for step in 1...5 {
                later(Double(step) * 0.6) {
                    $0.downloads[file.name] = ["status": step == 5 ? "saved" : "running", "percent": step * 20, "note": ""]
                }
            }
        }
    }

    private func later(_ seconds: Double, _ work: @escaping (isolated MockBridge) -> Void) {
        let now = run
        Task {
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
            if now == run { work(self) }
        }
    }

    private func remember(_ device: String, _ on: Bool) {
        let others = (wake["remembered"] as? [String] ?? []).filter { $0 != device }
        wake["remembered"] = on ? others + [device] : others
        note(on ? "Wake password of \(device) saved, encrypted" : "Saved wake password of \(device) deleted")
    }

    private func say(_ mine: Bool, _ text: String) {
        let time = Date().formatted(date: .omitted, time: .shortened)
        state["messages"] = (state["messages"] as? [[String: Any]] ?? []) + [["mine": mine, "text": text, "time": time]]
    }

    private func note(_ text: String) {
        let format = DateFormatter()
        format.dateFormat = "HH:mm:ss"
        log.append(["time": format.string(from: Date()), "text": text])
    }

    private func json(_ value: Any) -> String {
        (try? JSONSerialization.data(withJSONObject: value, options: .fragmentsAllowed)).map { String(decoding: $0, as: UTF8.self) } ?? "null"
    }
}
