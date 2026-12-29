import SwiftUI

/// The other device's photos and videos, to look through like the gallery of a phone.
struct GalleryView: View {
    let all: [RemoteFile]
    @EnvironmentObject private var model: Model
    @State private var pick = "All"
    @State private var columns = 3
    @State private var zoomed: CGFloat = 1

    /// What to show: a name on the screen, and what belongs to it.
    private struct Pick { let name: String; let has: (RemoteFile) -> Bool }
    private struct Day { let title: String; var files: [RemoteFile] }

    var body: some View {
        let sorted = all.sorted { $0.time > $1.time }
        let picks = self.picks(sorted)
        let chosen = picks.first { $0.name == pick } ?? picks[0]
        let photos = sorted.filter(chosen.has)
        VStack(spacing: 0) {
            if picks.count > 1 {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(picks, id: \.name) { one in chip(one.name, one.name == chosen.name) }
                    }
                    .padding(.horizontal, 16).padding(.vertical, 8)
                }
            }
            ScrollView {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 2), count: columns), spacing: 2) {
                    ForEach(days(photos), id: \.title) { day in
                        Section {
                            ForEach(day.files) { file in
                                Button {
                                    model.photos = photos
                                    model.opened = file.name
                                } label: { SmallPreview(file: file) }
                                .buttonStyle(.plain).accessibilityLabel(file.short)
                            }
                        } header: {
                            Text(day.title).font(.headline).frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.leading, 16).padding(.top, 18).padding(.bottom, 8)
                        }
                    }
                }
                Text(count(photos)).font(.footnote).foregroundColor(.faint).padding(24)
            }
            .accessibilityIdentifier("gallery")
            .simultaneousGesture(pinch)
        }
        .animation(.easeInOut(duration: 0.2), value: columns)
        .ownPage()
    }

    /// Two fingers change the size of the squares.
    private var pinch: some Gesture {
        MagnificationGesture().onChanged { scale in
            let zoom = scale / zoomed
            if zoom > 1.3 { step(-1, scale) } else if zoom < 0.77 { step(1, scale) }
        }
        .onEnded { _ in zoomed = 1 }
    }

    private func step(_ more: Int, _ scale: CGFloat) {
        columns = min(max(columns + more, 2), 7)
        zoomed = scale
    }

    private func chip(_ name: String, _ on: Bool) -> some View {
        Button { pick = name } label: {
            Text(name).font(.subheadline.weight(.medium)).lineLimit(1).foregroundColor(on ? .ink : .faint)
                .padding(.horizontal, 14).padding(.vertical, 7)
                .background(on ? Color.brandSoft : .clear, in: Capsule())
                .overlay(Capsule().stroke(on ? Color.clear : .faint.opacity(0.5)))
        }
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private func picks(_ sorted: [RemoteFile]) -> [Pick] {
        var found: [Pick] = [Pick(name: "All") { _ in true }]
        if Set(sorted.map(\.kind)).isSuperset(of: ["photo", "video"]) {
            found.append(Pick(name: "Photos") { $0.kind == "photo" })
            found.append(Pick(name: "Videos") { $0.kind == "video" })
        }
        var albums: [String] = []
        for file in sorted where !albums.contains(file.album) { albums.append(file.album) }
        func short(_ album: String) -> String { album.components(separatedBy: "/").last ?? album }
        if albums.count > 1 {
            for album in albums where !album.isEmpty {
                let clear = !found.contains { $0.name == short(album) } && albums.filter { short($0) == short(album) }.count == 1
                found.append(Pick(name: clear ? short(album) : album + "/") { $0.album == album })
            }
        }
        return found
    }

    /// Under their dates, or their months when the squares are small.
    private func days(_ photos: [RemoteFile]) -> [Day] {
        var days: [Day] = [], places: [String: Int] = [:], titles: [Date: String] = [:]
        for file in photos {
            let day = file.time == 0 ? .distantPast : Calendar.current.startOfDay(for: Date(timeIntervalSince1970: TimeInterval(file.time)))
            let title = titles[day] ?? dayTitle(file.time, wholeMonth: columns > 4)
            titles[day] = title
            if let place = places[title] { days[place].files.append(file) } else {
                places[title] = days.count
                days.append(Day(title: title, files: [file]))
            }
        }
        return days
    }

    private func count(_ photos: [RemoteFile]) -> String {
        let videos = photos.filter { $0.kind == "video" }.count
        return [(photos.count - videos, "photo"), (videos, "video")].filter { $0.0 > 0 }
            .map { "\($0.0) \($0.1)\($0.0 == 1 ? "" : "s")" }.joined(separator: ", ")
    }
}

func dayTitle(_ time: Int, wholeMonth: Bool) -> String {
    if time == 0 { return "Without a date" }
    let day = Date(timeIntervalSince1970: TimeInterval(time)), calendar = Calendar.current
    let format = DateFormatter()
    format.locale = Locale(identifier: "en_GB")
    if wholeMonth { format.dateFormat = "MMMM yyyy" }
    else if calendar.isDateInToday(day) { return "Today" }
    else if calendar.isDateInYesterday(day) { return "Yesterday" }
    else { format.dateFormat = calendar.isDate(day, equalTo: Date(), toGranularity: .year) ? "EEEE, d MMMM" : "d MMMM yyyy" }
    return format.string(from: day)
}

/// A square picture of the other device's file, or its name, if there is room, while there is none.
struct SmallPreview: View {
    let file: RemoteFile
    var square = true
    @EnvironmentObject private var model: Model
    @State private var picture: UIImage?
    @State private var none = false

    var body: some View {
        Color.raised.aspectRatio(square ? 1 : nil, contentMode: .fit)
            .overlay {
                if let picture {
                    Image(uiImage: picture).resizable().scaledToFill()
                } else if none {
                    GeometryReader { square in
                        if square.size.width > 85 { // up to four columns
                            Text(file.short).font(.footnote).lineLimit(3).multilineTextAlignment(.center).padding(8)
                                .frame(width: square.size.width, height: square.size.height)
                        }
                    }
                }
            }
            .overlay(alignment: .bottomLeading) {
                if file.kind == "video" {
                    Image(systemName: "play.fill").font(.system(size: 9)).foregroundColor(.white)
                        .padding(.horizontal, 6).padding(.vertical, 4)
                        .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 6)).padding(4)
                }
            }
            .clipped().contentShape(Rectangle())
            .task(id: file) {
                let found = await model.preview(file.name, big: false)
                if Task.isCancelled { return }
                (picture, none) = (found, found == nil)
            }
    }
}
