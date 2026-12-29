import Foundation
/// The way from the screens to the engine. `call` runs a method of the Python Session and gives its answer as JSON ("null" if none).
protocol EngineBridge: AnyObject {
    func start() async throws
    func call(_ method: String, _ arguments: [Any]) async throws -> String
    func preview(_ name: String, big: Bool) async -> Data?
}
struct EngineProblem: LocalizedError { let text: String; var errorDescription: String? { text } }
