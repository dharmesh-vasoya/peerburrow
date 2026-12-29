import SwiftUI

/// One photo or video on the whole screen.
struct ViewerView: View {
    let photos: [RemoteFile]
    @State var name: String
    @EnvironmentObject private var model: Model
    @State private var controls = true
    @State private var playing: URL?
    @State private var trouble = ""

    var body: some View {
        let place = photos.firstIndex { $0.name == name } ?? 0
        ZStack {
            Color.black.ignoresSafeArea()
            PhotoPages(photos: photos, name: $name, playing: playing, preview: { await model.preview($0, big: true) },
                       tap: { withAnimation(.easeInOut(duration: 0.2)) { controls.toggle() } }, play: play, close: close)
                .ignoresSafeArea()
            if photos.indices.contains(place) {
                VStack(spacing: 0) {
                    if controls || playing != nil { top(photos[place], place) }
                    Spacer()
                    if controls && playing == nil { bottom(photos[place], place) }
                }
            }
        }
        .foregroundColor(.white)
        .statusBarHidden(!controls && playing == nil)
        .persistentSystemOverlays(controls ? .automatic : .hidden)
        .preferredColorScheme(.dark)
        .onChange(of: name) { _ in (playing, trouble) = (nil, "") }
    }

    private func close() { model.opened = nil }

    private func play() {
        let wanted = name
        Task {
            do {
                let address = try await model.address("play", wanted)
                if wanted == name { (playing, trouble) = (address, "") }
            } catch { if wanted == name { (trouble, controls) = (error.localizedDescription, true) } }
        }
    }

    private func top(_ file: RemoteFile, _ place: Int) -> some View {
        HStack(spacing: 14) {
            Button("Close", action: close).tint(.white)
            VStack(alignment: .leading, spacing: 1) {
                Text(dayTitle(file.time, wholeMonth: false)).font(.headline)
                Text("\(place + 1) of \(photos.count)   \(file.short)   \(sizeText(file.size))").font(.footnote).lineLimit(1)
                    .accessibilityIdentifier("place")
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16).padding(.vertical, 8)
        .background(LinearGradient(colors: [.black.opacity(0.7), .clear], startPoint: .top, endPoint: .bottom).ignoresSafeArea())
    }

    private func bottom(_ file: RemoteFile, _ place: Int) -> some View {
        VStack(spacing: 12) {
            if !trouble.isEmpty { Text(trouble).multilineTextAlignment(.center).padding(.horizontal, 16) }
            ScrollViewReader { strip in
                ScrollView(.horizontal, showsIndicators: false) {
                    LazyHStack(spacing: 2) {
                        ForEach(photos) { one in
                            Button { name = one.name } label: {
                                SmallPreview(file: one, words: false, square: false).frame(width: 40, height: 52)
                                    .overlay(Rectangle().strokeBorder(.white, lineWidth: one.name == name ? 2 : 0))
                            }
                            .buttonStyle(.plain).accessibilityLabel("Show \(one.short)")
                        }
                    }
                }
                .frame(height: 52)
                .onAppear { strip.scrollTo(name, anchor: .center) }
                .onChange(of: name) { now in withAnimation { strip.scrollTo(now, anchor: .center) } }
            }
            Button(downloadText(model.state.downloads[file.name], "Download original")) { model.act("get", file.name) }
                .buttonStyle(MainButton()).padding(.bottom, 8)
        }
        .padding(.top, 24)
        .background(LinearGradient(colors: [.clear, .black.opacity(0.8)], startPoint: .top, endPoint: .bottom).ignoresSafeArea())
    }
}
