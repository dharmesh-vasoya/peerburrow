import SwiftUI

/// While the link is being made.
struct BusyView: View {
    @EnvironmentObject private var model: Model
    @State private var asking = false

    var body: some View {
        let state = model.state
        List {
            Section {
                HStack(spacing: 14) {
                    ProgressView()
                    Text(title).font(.headline)
                }
                if !detail.isEmpty { Text(detail).foregroundColor(.faint) }
                if state.phase == "calling" && !state.wakeSent {
                    Button("Nobody there? Wake it") { asking = true }
                }
            }
            Section { LogLines(log: state.log.suffix(8)).listRowSeparator(.hidden) }
        }
        .ownPage().sheet(isPresented: $asking) { WakeDialog(device: state.device) }
    }

    private var title: String {
        switch model.state.phase {
        case "calling": return "Calling \(model.state.device)"
        case "connecting": return "Opening the connection"
        case "starting": return "Starting"
        default: return "Looking up our address"
        }
    }

    private var detail: String {
        let state = model.state
        if state.phase != "calling" { return "" }
        if state.savedKeyUsed {
            return "Waking it with the saved password. If nothing happens, the password may have changed or remote wake is off there."
        }
        if state.wakeSent { return "Waking it. If nothing happens, the password may be wrong or remote wake is off there." }
        return "Press Connect there too. No code is needed."
    }
}

private struct WakeDialog: View {
    let device: String
    @EnvironmentObject private var model: Model
    @Environment(\.dismiss) private var dismiss
    @State private var password = ""
    @State private var keep = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    SecureField("Wake password", text: $password)
                    Toggle("Remember it on this phone, encrypted", isOn: $keep)
                } header: {
                    Text("Type the wake password that was set on \(device).").font(.subheadline).foregroundColor(.faint).textCase(nil)
                }
            }
            .scrollContentBackground(.hidden).background(Color.page)
            .navigationTitle("Wake \(device)").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Wake it") {
                        model.act("wake_now", password, keep)
                        dismiss()
                    }
                    .disabled(password.isEmpty)
                }
            }
        }
        .tint(.brand).presentationDetents([.medium, .large])
    }
}

struct CodeView: View {
    @EnvironmentObject private var model: Model
    @State private var theirs = ""

    var body: some View {
        let state = model.state
        Form {
            Section {
                Text(state.code).font(.footnote.monospaced()).textSelection(.enabled).accessibilityIdentifier("our code")
                HStack(spacing: 12) {
                    ShareLink("Send", item: state.code).buttonStyle(MainButton())
                    Button("Copy") { UIPasteboard.general.string = state.code }.buttonStyle(.bordered).buttonBorderShape(.capsule)
                }
            } header: {
                VStack(alignment: .leading, spacing: 4) {
                    Text("1. Send your code to \(state.device)")
                    Text("It is not secret and works only this once.").font(.subheadline).foregroundColor(.faint)
                }
                .textCase(nil)
            }
            .headerProminence(.increased)
            Section("2. Enter the code of \(state.device)") {
                TextField("Other code", text: $theirs, axis: .vertical).lineLimit(1...4).font(.footnote.monospaced()).asTyped()
                HStack(spacing: 12) {
                    Button("Continue") { model.act("submit_code", theirs) }
                        .buttonStyle(MainButton()).disabled(theirs.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    // The button of iOS itself: it needs no permission question.
                    PasteButton(payloadType: String.self) { found in
                        Task { @MainActor in theirs = found.first ?? theirs }
                    }
                    .buttonBorderShape(.capsule)
                }
            }
            .headerProminence(.increased)
        }
        .ownPage()
    }
}

struct ConfirmView: View {
    @EnvironmentObject private var model: Model

    var body: some View {
        Form {
            Section {
                Text(number).font(.title2.monospaced().bold()).lineSpacing(6).minimumScaleFactor(0.6)
                    .frame(maxWidth: .infinity).padding(.vertical, 8).listRowBackground(Color.brandSoft)
                    .accessibilityIdentifier("safety number")
            } header: {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Is this number the same on both screens?")
                    Text("Compare every group. If they differ, somebody may have swapped a code on the way.")
                        .font(.subheadline).foregroundColor(.faint)
                }
                .textCase(nil)
            }
            .headerProminence(.increased)
            Section {
                Button("Yes, they are the same") { model.act("confirm", true) }.buttonStyle(MainButton(wide: true)).clearRow()
                Button("No, they differ") { model.act("confirm", false) }.frame(maxWidth: .infinity).padding(.vertical, 12).clearRow()
            }
        }
        .ownPage()
    }

    /// Four groups in a line.
    private var number: String {
        let groups = model.state.safety.split(separator: " ")
        return stride(from: 0, to: groups.count, by: 4)
            .map { groups[$0..<min($0 + 4, groups.count)].joined(separator: " ") }.joined(separator: "\n")
    }
}
