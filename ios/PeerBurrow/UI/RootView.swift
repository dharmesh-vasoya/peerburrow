import SwiftUI

struct RootView: View {
    @EnvironmentObject private var model: Model

    var body: some View {
        let state = model.state
        Group {
            if state.live {
                LiveView()
            } else if state.resting && state.phase != "starting" {
                NavigationStack(path: $model.pages) {
                    HomeView().navigationDestination(for: Page.self) { page in
                        switch page {
                        case .pair: PairView()
                        case .wake: WakeView()
                        }
                    }
                }
            } else {
                NavigationStack {
                    Group {
                        switch state.phase {
                        case "code": CodeView()
                        case "confirm": ConfirmView()
                        default: BusyView()
                        }
                    }
                    .linkBar()
                }
            }
        }
        .fullScreenCover(isPresented: Binding { model.opened != nil } set: { if !$0 { model.opened = nil } }) {
            ViewerView(photos: model.photos, name: model.opened ?? "")
        }
        .onChange(of: model.pages) { _ in model.problem = "" }
    }
}

/// A dot and a few words: how the link is.
struct StatusLine: View {
    @EnvironmentObject private var model: Model

    var body: some View {
        HStack(spacing: 6) {
            Circle().fill(status.1).frame(width: 8, height: 8)
            Text(status.0).foregroundColor(.faint)
        }
        .accessibilityElement(children: .combine)
    }

    private var status: (String, Color) {
        switch model.state.phase {
        case "connected": return ("Connected, encrypted", .good)
        case "reconnecting": return ("Link lost, trying again", .waiting)
        case "idle", "ended", "starting": return ("Not connected", .faint)
        default: return ("Connecting", .waiting)
        }
    }
}

extension View {
    /// The other device, how the link is, and the way out.
    func linkBar() -> some View { modifier(LinkBar()) }
}

private struct LinkBar: ViewModifier {
    @EnvironmentObject private var model: Model

    func body(content: Content) -> some View {
        content.navigationBarTitleDisplayMode(.inline).toolbar {
            ToolbarItem(placement: .principal) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(model.state.resting ? "PeerBurrow" : model.state.device).font(.headline).lineLimit(1)
                    StatusLine().font(.caption)
                }
            }
            ToolbarItem(placement: .navigationBarTrailing) {
                if !model.state.resting {
                    Button("Disconnect") { model.act("disconnect") { model.pages = [] } }
                }
            }
        }
    }
}

struct LogLine: View {
    let entry: Entry

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(entry.time).foregroundColor(.faint).monospacedDigit()
            Text(entry.text)
        }
        .font(.footnote)
    }
}

/// The newest lines first.
struct LogLines: View {
    let log: [Entry]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(log.enumerated().reversed()), id: \.offset) { LogLine(entry: $0.element) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
