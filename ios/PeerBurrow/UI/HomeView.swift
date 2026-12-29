import SwiftUI

struct HomeView: View {
    @EnvironmentObject private var model: Model
    @State private var managing: Managed?

    private struct Managed: Identifiable { let id: String }

    var body: some View {
        let state = model.state
        List {
            Section {
                ForEach(state.devices, id: \.self) { name in
                    HStack {
                        Button { managing = Managed(id: name) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(name).fontWeight(.medium)
                                Text(state.wake.devices.contains(name) ? "May wake this phone" : "Tap for settings")
                                    .font(.footnote).foregroundColor(.faint)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain).accessibilityIdentifier("device \(name)")
                        Button("Connect") { model.act("connect", name, model.folder) }
                            .buttonStyle(MainButton()).accessibilityIdentifier("connect \(name)")
                    }
                }
                NavigationLink("Pair a new device", value: Page.pair).foregroundColor(.brand)
            } header: {
                VStack(alignment: .leading, spacing: 12) {
                    VStack(alignment: .leading, spacing: 6) {
                        StatusLine()
                        if !state.reason.isEmpty {
                            Text(state.reason.prefix(1).uppercased() + state.reason.dropFirst()).foregroundColor(.faint)
                        }
                    }
                    .font(.subheadline)
                    Text("Devices")
                    if state.devices.isEmpty {
                        Text("Pair your computer or another phone to begin.").font(.subheadline).foregroundColor(.faint)
                    }
                }
                .textCase(nil)
            }
            .headerProminence(.increased)

            FolderSection()

            Section("Remote wake") {
                Text(state.wake.passwordSet && !state.wake.devices.isEmpty
                     ? "On for \(state.wake.devices.joined(separator: ", ")), while PeerBurrow is open"
                     : "Off. No device can connect while you are away.").foregroundColor(.faint)
                NavigationLink("Set up", value: Page.wake).foregroundColor(.brand)
            }
            .headerProminence(.increased)

            Section {
                LogLines(log: state.log.suffix(40)).listRowSeparator(.hidden)
            } header: {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Version \(state.version)").font(.footnote).foregroundColor(.faint)
                    Text("Activity")
                }
                .textCase(nil)
            }
            .headerProminence(.increased)
        }
        .ownPage().navigationTitle("PeerBurrow")
        .sheet(item: $managing) { DeviceView(name: $0.id) }
    }
}

/// The settings of one paired device.
private struct DeviceView: View {
    let name: String
    @EnvironmentObject private var model: Model
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("May wake this phone while PeerBurrow is open", isOn: Binding {
                        model.state.wake.devices.contains(name)
                    } set: { on in
                        if !model.state.wake.passwordSet { dismiss() } // the page below says what is missing
                        model.act("allow_wake", name, on)
                    })
                    if model.state.wake.remembered.contains(name) {
                        Button("Delete the saved wake password") { model.act("forget_wake_password", name) }
                    }
                }
                Section {
                    Button("Forget device", role: .destructive) {
                        dismiss()
                        model.act("forget", name)
                    }
                }
            }
            .scrollContentBackground(.hidden).background(Color.page)
            .navigationTitle(name).navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
        .tint(.brand).presentationDetents([.medium, .large])
    }
}

private struct FolderSection: View {
    @EnvironmentObject private var model: Model
    @State private var choosing = false

    var body: some View {
        Section("Folder to share, read only") {
            let label = SharedFolder.label(model.folder)
            Text(label.isEmpty ? "Nothing is shared" : label).foregroundColor(.faint)
            Button("Choose folder") { choosing = true }
                .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { result in
                    if case .success(let url) = result { model.share(url) }
                }
            if !model.folder.isEmpty { Button("Share nothing") { model.share(nil) } }
        }
        .headerProminence(.increased)
    }
}

struct PairView: View {
    @EnvironmentObject private var model: Model
    @State private var name = ""

    var body: some View {
        Form {
            Section {
                TextField("windows", text: $name).asTyped().accessibilityLabel("Name for the other device")
            } header: {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Needed once per device. Open this app on both. Each shows a code for the other, and a number to compare.")
                        .font(.subheadline)
                    Text("Name for the other device").font(.footnote)
                }
                .foregroundColor(.faint).textCase(nil)
            }
            FolderSection()
            Button("Start pairing") { model.act("begin", name, model.folder) { model.pages = [] } }
                .buttonStyle(MainButton(wide: true)).clearRow()
        }
        .ownPage().navigationTitle("Pair a new device").navigationBarTitleDisplayMode(.inline)
    }
}

struct WakeView: View {
    @EnvironmentObject private var model: Model
    @State private var password = ""

    var body: some View {
        let state = model.state
        Form {
            Section {
                SecureField("New wake password, at least 8 characters", text: $password)
            } header: {
                Text("Lets chosen devices connect to this phone while you are away. They must be paired, allowed one by one, "
                     + "and know this password. Works while PeerBurrow is open.")
                    .font(.subheadline).foregroundColor(.faint).textCase(nil)
            }
            FolderSection()
            Section {
                Button(state.wake.passwordSet ? "Change password and folder" : "Set password") {
                    model.act("set_wake_password", password, model.folder) { password = "" }
                }
                .buttonStyle(MainButton(wide: true)).disabled(password.isEmpty).clearRow()
                if state.wake.passwordSet {
                    Button("Turn off for all devices") { model.act("set_wake_password", "") }
                        .frame(maxWidth: .infinity).clearRow()
                }
            }
            if state.wake.passwordSet {
                Section("Who may wake this phone") {
                    if state.devices.isEmpty { Text("Pair a device first.").foregroundColor(.faint) }
                    ForEach(state.devices, id: \.self) { name in
                        Toggle(name, isOn: Binding { state.wake.devices.contains(name) } set: { model.act("allow_wake", name, $0) })
                    }
                }
                .headerProminence(.increased)
            }
            Section("When PeerBurrow is not open") {
                Text("iOS pauses apps soon after you leave them or the screen locks. Then a link ends and nobody can wake this phone. "
                     + "Keep PeerBurrow open on the screen to be reached.").foregroundColor(.faint)
            }
            .headerProminence(.increased)
        }
        .ownPage().navigationTitle("Remote wake").navigationBarTitleDisplayMode(.inline)
    }
}

extension View {
    /// A button that stands in a form without a box around it.
    func clearRow() -> some View {
        listRowBackground(Color.clear).listRowInsets(EdgeInsets()).listRowSeparator(.hidden)
    }
}
