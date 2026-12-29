import AVKit
import SwiftUI

/// The pages of the viewer, made with the scroll views of UIKit: they know how to
/// tell a swipe to the next page from moving a photo that was made larger.
struct PhotoPages: UIViewControllerRepresentable {
    let photos: [RemoteFile]
    @Binding var name: String
    let playing: URL?
    let preview: (String) async -> UIImage?
    let tap: () -> Void
    let play: () -> Void
    let close: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIViewController(context: Context) -> UIPageViewController {
        let pages = UIPageViewController(transitionStyle: .scroll, navigationOrientation: .horizontal, options: [.interPageSpacing: 12])
        pages.dataSource = context.coordinator
        pages.delegate = context.coordinator
        return pages
    }

    func updateUIViewController(_ pages: UIPageViewController, context: Context) {
        context.coordinator.parent = self
        if (pages.viewControllers?.first as? PhotoPage)?.file.name != name, let file = photos.first(where: { $0.name == name }) {
            pages.setViewControllers([context.coordinator.page(file)], direction: .forward, animated: false)
        }
        (pages.viewControllers?.first as? PhotoPage)?.show(video: playing)
    }

    final class Coordinator: NSObject, UIPageViewControllerDataSource, UIPageViewControllerDelegate {
        var parent: PhotoPages

        init(_ parent: PhotoPages) { self.parent = parent }

        func page(_ file: RemoteFile) -> PhotoPage {
            PhotoPage(file, preview: parent.preview, tap: { [weak self] in self?.parent.tap() },
                      play: { [weak self] in self?.parent.play() }, close: { [weak self] in self?.parent.close() })
        }

        private func neighbour(_ page: UIViewController, _ step: Int) -> UIViewController? {
            guard let file = (page as? PhotoPage)?.file, let place = parent.photos.firstIndex(where: { $0.name == file.name }),
                  parent.photos.indices.contains(place + step) else { return nil }
            return self.page(parent.photos[place + step])
        }

        func pageViewController(_: UIPageViewController, viewControllerBefore page: UIViewController) -> UIViewController? { neighbour(page, -1) }
        func pageViewController(_: UIPageViewController, viewControllerAfter page: UIViewController) -> UIViewController? { neighbour(page, 1) }

        func pageViewController(_ pages: UIPageViewController, didFinishAnimating _: Bool, previousViewControllers _: [UIViewController],
                                transitionCompleted done: Bool) {
            if done, let page = pages.viewControllers?.first as? PhotoPage { parent.name = page.file.name }
        }
    }
}

/// Two fingers or a double tap make it larger, a finger moves it then. Pulled down, it closes.
final class PhotoPage: UIViewController, UIScrollViewDelegate, UIGestureRecognizerDelegate {
    let file: RemoteFile
    private let preview: (String) async -> UIImage?
    private let tap, play, close: () -> Void
    private let scroll = UIScrollView(), picture = UIImageView(), words = UILabel(), wait = UIActivityIndicatorView(style: .large)
    private var button: UIButton?
    private var loading: Task<Void, Never>?
    private var player: AVPlayerViewController?
    private var watching: [NSObjectProtocol] = []
    private var status: NSKeyValueObservation?

    init(_ file: RemoteFile, preview: @escaping (String) async -> UIImage?, tap: @escaping () -> Void,
         play: @escaping () -> Void, close: @escaping () -> Void) {
        (self.file, self.preview, self.tap, self.play, self.close) = (file, preview, tap, play, close)
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { nil }

    override func viewDidLoad() {
        super.viewDidLoad()
        scroll.delegate = self
        scroll.maximumZoomScale = 6
        scroll.contentInsetAdjustmentBehavior = .never
        scroll.showsVerticalScrollIndicator = false
        scroll.showsHorizontalScrollIndicator = false
        picture.contentMode = .scaleAspectFit
        picture.isAccessibilityElement = true
        picture.accessibilityLabel = file.short
        picture.accessibilityIdentifier = "photo"
        words.textColor = .white
        words.font = .preferredFont(forTextStyle: .footnote)
        words.adjustsFontForContentSizeCategory = true
        words.textAlignment = .center
        words.numberOfLines = 0
        wait.color = .white
        view.addSubview(scroll)
        scroll.addSubview(picture)
        view.addSubview(words)
        view.addSubview(wait)
        if file.kind == "video" {
            var look = UIButton.Configuration.filled()
            look.title = "Play"
            look.image = UIImage(systemName: "play.fill")
            look.imagePadding = 8
            look.cornerStyle = .capsule
            look.baseBackgroundColor = UIColor(.brand)
            look.baseForegroundColor = UIColor(.onBrand)
            look.contentInsets = NSDirectionalEdgeInsets(top: 12, leading: 22, bottom: 12, trailing: 22)
            let button = UIButton(configuration: look, primaryAction: UIAction { [play] _ in play() })
            view.addSubview(button)
            self.button = button
        }
        let twice = UITapGestureRecognizer(target: self, action: #selector(tappedTwice))
        twice.numberOfTapsRequired = 2
        let once = UITapGestureRecognizer(target: self, action: #selector(tapped))
        once.require(toFail: twice)
        let pull = UIPanGestureRecognizer(target: self, action: #selector(pulled))
        pull.delegate = self
        [twice, once, pull].forEach(scroll.addGestureRecognizer)
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        if scroll.bounds.size != view.bounds.size { // the first time, or the phone was turned
            scroll.zoomScale = 1
            scroll.frame = view.bounds
            picture.frame = scroll.bounds
            scroll.contentSize = scroll.bounds.size
        }
        let middle = CGPoint(x: view.bounds.midX, y: view.bounds.midY)
        let room = view.bounds.insetBy(dx: 24, dy: 0).size
        words.bounds.size = words.sizeThatFits(room)
        words.center = middle
        wait.center = middle
        button?.sizeToFit()
        button?.center = middle
        player?.view.frame = view.bounds.inset(by: UIEdgeInsets(
            top: view.safeAreaInsets.top + 56, left: view.safeAreaInsets.left, bottom: view.safeAreaInsets.bottom, right: view.safeAreaInsets.right))
    }

    // Only what is on the screen is asked for.
    override func viewWillAppear(_ animated: Bool) {
        super.viewWillAppear(animated)
        guard picture.image == nil else { return }
        wait.startAnimating()
        loading = Task { [weak self, preview, file] in
            let found = await preview(file.name)
            if Task.isCancelled { return }
            self?.wait.stopAnimating()
            self?.picture.image = found
            if found == nil && file.kind != "video" { self?.say("No preview. You can still download the file.") }
        }
    }

    override func viewDidDisappear(_ animated: Bool) {
        super.viewDidDisappear(animated)
        loading?.cancel()
        show(video: nil)
    }

    private func say(_ text: String) {
        words.text = text
        view.setNeedsLayout()
    }

    // ------------------------------------------------------------ fingers

    func viewForZooming(in _: UIScrollView) -> UIView? { picture }

    @objc private func tapped() { tap() }

    @objc private func tappedTwice(_ finger: UITapGestureRecognizer) {
        if scroll.zoomScale > 1.01 {
            scroll.setZoomScale(1, animated: true)
        } else {
            let at = finger.location(in: picture), size = CGSize(width: scroll.bounds.width / 2.5, height: scroll.bounds.height / 2.5)
            scroll.zoom(to: CGRect(x: at.x - size.width / 2, y: at.y - size.height / 2, width: size.width, height: size.height), animated: true)
        }
    }

    func gestureRecognizerShouldBegin(_ gesture: UIGestureRecognizer) -> Bool {
        guard let speed = (gesture as? UIPanGestureRecognizer)?.velocity(in: view) else { return true }
        return scroll.zoomScale <= 1.01 && speed.y > 1.5 * abs(speed.x)
    }

    @objc private func pulled(_ finger: UIPanGestureRecognizer) {
        let down = max(0, finger.translation(in: view).y)
        switch finger.state {
        case .changed: scroll.transform = CGAffineTransform(translationX: 0, y: down)
        case .ended where down > view.bounds.height * 0.12: close()
        case .ended, .cancelled, .failed: UIView.animate(withDuration: 0.2) { self.scroll.transform = .identity }
        default: break
        }
    }

    // ------------------------------------------------------------ video

    /// Plays while the video arrives. The address leads to our own engine on this phone.
    /// iOS keeps the screen awake while it plays, and pauses it when the app is left.
    func show(video address: URL?) {
        guard address != (player?.player?.currentItem?.asset as? AVURLAsset)?.url else { return }
        stop()
        guard let address else { return }
        try? AVAudioSession.sharedInstance().setCategory(.playback) // with sound, also when the phone is set to silent
        let item = AVPlayerItem(url: address), shown = AVPlayerViewController()
        shown.player = AVPlayer(playerItem: item)
        shown.allowsPictureInPicturePlayback = false // iOS would need the app to run in the background
        status = item.observe(\.status) { [weak self] item, _ in
            if item.status == .failed { DispatchQueue.main.async { self?.failed(item) } }
        }
        watching = [NotificationCenter.default.addObserver(forName: .AVPlayerItemFailedToPlayToEndTime, object: item, queue: .main) { [weak self] _ in
            self?.failed(item)
        }]
        addChild(shown)
        view.insertSubview(shown.view, belowSubview: words)
        shown.didMove(toParent: self)
        player = shown
        button?.isHidden = true
        scroll.isHidden = true
        wait.stopAnimating()
        view.setNeedsLayout()
        shown.player?.play()
    }

    private func failed(_ item: AVPlayerItem) {
        guard item == player?.player?.currentItem else { return }
        player?.view.isHidden = true
        say("This phone cannot play this video. You can still download it.")
    }

    private func stop() {
        guard let old = player else { return }
        watching.forEach(NotificationCenter.default.removeObserver)
        (watching, status, player) = ([], nil, nil)
        old.player?.pause()
        old.player?.replaceCurrentItem(with: nil)
        old.willMove(toParent: nil)
        old.view.removeFromSuperview()
        old.removeFromParent()
        button?.isHidden = false
        scroll.isHidden = false
        say("")
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }
}
