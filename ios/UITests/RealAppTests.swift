import XCTest

/// The real screens on the real engine. Everything else about the screens is tested with the invented device in Mock.
final class RealAppTests: XCTestCase {
    func testPairingShowsOurCode() {
        continueAfterFailure = false
        let app = XCUIApplication()
        func see(_ part: String, _ seconds: TimeInterval) {
            let text = app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", part)).firstMatch
            let there = text.waitForExistence(timeout: seconds)
            let picture = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            picture.name = part
            picture.lifetime = .keepAlways
            add(picture)
            XCTAssert(there, "not on the screen: \(part)")
        }
        app.launch()
        see("Pair your computer or another phone to begin.", 60)
        app.buttons["Pair a new device"].tap()
        let name = app.textFields["Name for the other device"]
        XCTAssert(name.waitForExistence(timeout: 10))
        name.tap()
        name.typeText("windows")
        let start = app.buttons["Start pairing"]
        for _ in 0..<5 where !(start.exists && start.isHittable) { app.swipeUp(velocity: .slow) }
        start.tap()
        see("UP1-", 40) // made by the engine, with the address that a public server told it
        app.buttons["Disconnect"].tap()
        see("Not connected", 20)
    }
}
