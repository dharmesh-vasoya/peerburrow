import SwiftUI

@main
struct PeerBurrowApp: App {
    @StateObject private var model = Model(makeBridge())

    var body: some Scene {
        WindowGroup {
            RootView().environmentObject(model).tint(.brand).task { await model.run() }
        }
    }
}
