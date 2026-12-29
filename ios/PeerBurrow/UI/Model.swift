import SwiftUI

struct Entry: Hashable { var time = "", text = "" }
struct Message: Hashable { var mine = false, text = "", time = "" }
/// time: when it was last changed, in seconds, or 0.
struct RemoteFile: Hashable, Identifiable {
    var name = "", size = 0, kind = "", time = 0
    var id: String { name }
    var short: String { name.components(separatedBy: "/").last ?? name }
    var album: String { name.components(separatedBy: "/").dropLast().joined(separator: "/") }
}
struct Download: Hashable { var status = "", percent = 0, note = "" }
struct Offer: Hashable, Identifiable {
    var port = 0, name = "", url = ""
    var id: Int { port }
}
struct Wake: Equatable { var passwordSet = false, devices: [String] = [], remembered: [String] = [] }

/// What the engine says, as plain data.
struct EngineState: Equatable {
    var phase = "starting", reason = "", device = "", folder = "", sharedCount = 0
    var code = "", safety = "", peer = "", wakeSent = false, savedKeyUsed = false
    var version = "", theirVersion = "", otherVersion = false
    var messages: [Message] = [], downloads: [String: Download] = [:], log: [Entry] = []
    var files: [RemoteFile] = [], offers: [Offer] = [], devices: [String] = []
    var wake = Wake()
    var filesVersion = -1

    var resting: Bool { ["idle", "ended", "starting"].contains(phase) }
    var live: Bool { phase == "connected" || phase == "reconnecting" }
}

/// Reads one JSON object. What is missing, for example in another version of the engine, is empty.
private struct Fields {
    let all: [String: Any]
    init(_ value: Any?) { all = value as? [String: Any] ?? [:] }
    func text(_ name: String) -> String { all[name] as? String ?? "" }
    func number(_ name: String) -> Int { all[name] as? Int ?? 0 }
    func flag(_ name: String) -> Bool { all[name] as? Bool ?? false }
    func texts(_ name: String) -> [String] { all[name] as? [String] ?? [] }
    func list(_ name: String) -> [Fields] { (all[name] as? [Any] ?? []).map(Fields.init) }
}

private func json(_ text: String) -> Any? {
    try? JSONSerialization.jsonObject(with: Data(text.utf8), options: .fragmentsAllowed)
}

enum Page: Hashable { case pair, wake }

/// Asks the engine what is new and runs what the buttons do.
@MainActor
final class Model: ObservableObject {
    @Published private(set) var state = EngineState()
    @Published var problem = ""
    @Published var pages: [Page] = []
    /// What is open in the viewer, and what one can swipe to.
    @Published var opened: String?
    var photos: [RemoteFile] = []
    /// The folder to share, picked in the file chooser. A text that the engine can open, or nothing.
    @Published private(set) var folder = UserDefaults.standard.string(forKey: "folder") ?? ""

    private let bridge: EngineBridge
    private var last: Task<Void, Never>?

    init(_ bridge: EngineBridge) {
        self.bridge = bridge
    }

    func run() async {
        do { try await bridge.start() } catch {
            problem = error.localizedDescription
            return
        }
        while !Task.isCancelled {
            await refresh()
            try? await Task.sleep(nanoseconds: 300_000_000)
        }
    }

    /// Runs what a button does. The problem, if any, is shown on top of the page.
    func act(_ name: String, _ arguments: Any..., then: (() -> Void)? = nil) {
        Task {
            do {
                _ = try await bridge.call(name, arguments)
                problem = ""
                if name != "say" { closeKeyboard() } // it would hide the result
                await refresh()
                then?()
            } catch {
                problem = error.localizedDescription
                await refresh()
            }
        }
    }

    /// For methods that answer with an address.
    func address(_ method: String, _ argument: Any) async throws -> URL? {
        let answer = json(try await bridge.call(method, [argument])) as? String ?? ""
        await refresh()
        return URL(string: answer)
    }

    /// Waits for a small picture of a file of the other device. Nil if there is none.
    func preview(_ name: String, big: Bool) async -> UIImage? {
        guard let data = await bridge.preview(name, big: big) else { return nil }
        return await UIImage(data: data)?.byPreparingForDisplay()
    }

    func share(_ url: URL?) {
        do {
            folder = try url.map(SharedFolder.token) ?? ""
            UserDefaults.standard.set(folder, forKey: "folder")
        } catch { problem = "This folder is no longer available. Choose it again." }
    }

    // ------------------------------------------------------------ reading

    /// One after the other, so that an old answer never replaces a newer one.
    private func refresh() async {
        let before = last
        let task = Task {
            await before?.value
            guard let new = try? await read(bridge, state) else { return }
            if new != state { state = new }
            if !new.live && opened != nil { opened = nil }
        }
        last = task
        await task.value
    }

    private func closeKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }
}

/// Not on the main thread: a long list of files takes a moment.
private func read(_ bridge: EngineBridge, _ old: EngineState) async throws -> EngineState {
    func ask(_ name: String) async throws -> Any? {
        json(try await bridge.call(name, []))
    }
    let now = Fields(try await ask("state_json")), wake = Fields(try await ask("wake_settings_json"))
    var new = EngineState()
    new.phase = now.text("phase")
    new.reason = now.text("reason")
    new.device = now.text("device")
    new.folder = now.text("folder")
    new.sharedCount = now.number("shared_count")
    new.code = now.text("code")
    new.safety = now.text("safety")
    new.peer = now.text("peer")
    new.wakeSent = now.flag("wake_sent")
    new.savedKeyUsed = now.flag("saved_key_used")
    new.version = now.text("version")
    new.theirVersion = now.text("their_version")
    new.otherVersion = now.flag("other_version")
    new.messages = now.list("messages").map { Message(mine: $0.flag("mine"), text: $0.text("text"), time: $0.text("time")) }
    new.downloads = Dictionary(now.list("downloads").map {
        ($0.text("name"), Download(status: $0.text("status"), percent: $0.number("percent"), note: $0.text("note")))
    }, uniquingKeysWith: { $1 })
    new.log = now.list("log").map { Entry(time: $0.text("time"), text: $0.text("text")) }
    new.offers = now.list("offers").map { Offer(port: $0.number("port"), name: $0.text("name"), url: $0.text("url")) }
    new.devices = try await ask("devices_json") as? [String] ?? []
    new.wake = Wake(passwordSet: wake.flag("password_set"), devices: wake.texts("devices"), remembered: wake.texts("remembered"))
    guard new.live else { return new }
    new.filesVersion = now.number("remote_version")
    if new.filesVersion == old.filesVersion {
        new.files = old.files
    } else {
        new.files = (try await ask("remote_files_json") as? [Any] ?? []).map(Fields.init).map {
            RemoteFile(name: $0.text("name"), size: $0.number("size"), kind: $0.text("kind"), time: $0.number("time"))
        }
    }
    return new
}
