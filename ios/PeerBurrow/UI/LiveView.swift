import SafariServices
import SwiftUI

/// While connected: the files, the chat and the web servers of the other device.
struct LiveView: View {
    @EnvironmentObject private var model: Model
    @State private var picked = ""

    var body: some View {
        let state = model.state
        let photos = state.files.filter { !$0.kind.isEmpty }
        // Until somebody picks a tab: a folder that is mostly photos opens as a gallery.
        let first = !photos.isEmpty && 2 * photos.count >= state.files.count ? "Media" : "Files"
        let tab = picked.isEmpty || picked == "Media" && photos.isEmpty ? first : picked
        TabView(selection: Binding { tab } set: { picked = $0 }) {
            if !photos.isEmpty {
                place("Media", "photo.on.rectangle") { GalleryView(all: photos) }
            }
            place("Files", "folder") { FilesView() }
            place("Chat", "bubble.left.and.bubble.right") { ChatView() }
            place("Web", "globe") { WebView() }
            place("Log", "list.bullet") { List { LogLines(log: state.log).listRowBackground(Color.card) }.listStyle(.plain).ownPage() }
        }
    }

    private func place(_ name: String, _ symbol: String, @ViewBuilder content: () -> some View) -> some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 0) {
                VStack(alignment: .leading, spacing: 4) {
                    if name != "Media" { // the gallery needs the room
                        Text("Path: \(model.state.peer)\n" + (model.state.folder.isEmpty ? "We share nothing" :
                            "Shared by us, read only: \(model.state.folder) (\(model.state.sharedCount) files)")
                            + "\nWorks while PeerBurrow is open.").foregroundColor(.faint)
                    }
                    if model.state.otherVersion {
                        Text("\(model.state.device) has version \(model.state.theirVersion), this is \(model.state.version). Update the older one.")
                            .foregroundColor(.red)
                    }
                }
                .font(.footnote).padding(.horizontal, 16).padding(.vertical, name == "Media" && !model.state.otherVersion ? 0 : 8)
                content().frame(maxHeight: .infinity)
            }
            .background(Color.page).linkBar()
        }
        .tabItem { Label(name, systemImage: symbol) }.tag(name)
    }
}

private struct FilesView: View {
    @EnvironmentObject private var model: Model

    var body: some View {
        List {
            if model.state.files.isEmpty { Text("No files here.").listRowBackground(Color.clear) }
            ForEach(model.state.files) { file in
                let download = model.state.downloads[file.name]
                Button { model.act("get", file.name) } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(file.name)
                            Text(download?.status == "failed" ? download?.note ?? "" : sizeText(file.size))
                                .font(.footnote).foregroundColor(.faint)
                        }
                        Spacer(minLength: 12)
                        Text(downloadText(download, "Download")).fontWeight(.medium).foregroundColor(.brand).monospacedDigit()
                    }
                }
                .foregroundColor(.ink).listRowBackground(Color.clear)
            }
        }
        .listStyle(.plain).ownPage()
        .safeAreaInset(edge: .bottom, spacing: 0) {
            HStack(spacing: 12) {
                Button("Download all") { model.act("get", "*") }.buttonStyle(MainButton()).disabled(model.state.files.isEmpty)
                Button("Refresh") { model.act("refresh") }.buttonStyle(.bordered).buttonBorderShape(.capsule)
                Spacer()
            }
            .padding(.horizontal, 16).padding(.vertical, 10).background(Color.page)
        }
    }
}

private struct ChatView: View {
    @EnvironmentObject private var model: Model
    @State private var text = ""

    var body: some View {
        ScrollViewReader { list in
            ScrollView {
                LazyVStack(spacing: 8) {
                    ForEach(Array(model.state.messages.enumerated()), id: \.offset) { _, message in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(message.text).textSelection(.enabled)
                            Text(message.time).font(.caption2).foregroundColor(.faint)
                        }
                        .padding(.horizontal, 14).padding(.vertical, 8)
                        .background(message.mine ? Color.brandSoft : .raised, in: RoundedRectangle(cornerRadius: 16))
                        .frame(maxWidth: 300, alignment: message.mine ? .trailing : .leading)
                        .frame(maxWidth: .infinity, alignment: message.mine ? .trailing : .leading)
                    }
                }
                .padding(.horizontal, 16).padding(.top, 8)
                Color.clear.frame(height: 1).id("end")
            }
            .ownPage()
            .onAppear { list.scrollTo("end") }
            .onChange(of: model.state.messages.count) { _ in withAnimation { list.scrollTo("end") } }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Message", text: $text, axis: .vertical).lineLimit(1...4)
                    .padding(.horizontal, 14).padding(.vertical, 9)
                    .background(Color.card, in: RoundedRectangle(cornerRadius: 20))
                    .overlay(RoundedRectangle(cornerRadius: 20).stroke(Color.faint.opacity(0.4)))
                Button("Send") { model.act("say", text) { text = "" } }
                    .buttonStyle(MainButton()).disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            .padding(.horizontal, 16).padding(.vertical, 10).background(Color.page)
        }
    }
}

private struct WebView: View {
    @EnvironmentObject private var model: Model
    @State private var site: Site?

    private struct Site: Identifiable {
        let url: URL
        var id: URL { url }
    }

    var body: some View {
        List {
            if model.state.offers.isEmpty {
                Text("No web servers. \(model.state.device) has to add one and allow this phone.").listRowBackground(Color.clear)
            }
            ForEach(model.state.offers) { offer in
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(offer.name).fontWeight(.medium)
                        Text(offer.url.isEmpty ? "Port \(String(offer.port))" : offer.url).font(.footnote).foregroundColor(.faint)
                    }
                    Spacer(minLength: 12)
                    Button("Open") { open(offer) }.buttonStyle(MainButton())
                }
                .listRowBackground(Color.clear)
            }
        }
        .listStyle(.plain).ownPage()
        .fullScreenCover(item: $site) { Safari(url: $0.url).ignoresSafeArea() }
    }

    private func open(_ offer: Offer) {
        Task {
            do {
                site = try await model.address("open_web", offer.port).map(Site.init)
                model.problem = ""
            } catch { model.problem = error.localizedDescription }
        }
    }
}

/// Safari inside our app. In the Safari app the page would stop: iOS pauses us, and with us the link.
private struct Safari: UIViewControllerRepresentable {
    let url: URL

    func makeUIViewController(context: Context) -> SFSafariViewController { SFSafariViewController(url: url) }
    func updateUIViewController(_: SFSafariViewController, context: Context) {}
}
