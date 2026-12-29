import XCTest

/// Walks through every screen with the invented device and keeps a picture of each.
final class ScreenTests: XCTestCase {
    private var app = XCUIApplication()

    override func setUp() {
        continueAfterFailure = false
    }

    private func launch(_ arguments: String...) {
        app.launchArguments = arguments
        app.launch()
        XCTAssert(app.staticTexts["Not connected"].waitForExistence(timeout: 20))
    }

    private func shot(_ name: String) {
        let picture = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        picture.name = name
        picture.lifetime = .keepAlways
        add(picture)
    }

    private func text(_ part: String) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@ AND elementType IN {48, 9}", part)).firstMatch
    }

    private func see(_ part: String, _ seconds: TimeInterval = 10, line: UInt = #line) {
        XCTAssert(text(part).waitForExistence(timeout: seconds), "not on the screen: \(part)", line: line)
    }

    private func gone(_ element: XCUIElement, _ seconds: TimeInterval = 10, line: UInt = #line) {
        let away = expectation(for: NSPredicate(format: "exists == false"), evaluatedWith: element)
        XCTAssertEqual(XCTWaiter.wait(for: [away], timeout: seconds), .completed, "still there: \(element)", line: line)
    }

    /// Scrolls down until it can be tapped.
    private func find(_ element: XCUIElement, line: UInt = #line) -> XCUIElement {
        for _ in 0..<8 where !(element.exists && element.isHittable) { app.swipeUp(velocity: .slow) }
        XCTAssert(element.exists && element.isHittable, "not found: \(element)", line: line)
        return element
    }

    private func openGallery() {
        app.buttons["connect windows"].tap()
        see("Connected, encrypted")
        XCTAssert(app.buttons["IMG_4210.jpg"].waitForExistence(timeout: 10))
    }

    private var place: XCUIElement { app.staticTexts["place"] }

    // ------------------------------------------------------------

    func testPairing() {
        launch("-new")
        see("Pair your computer or another phone to begin.")
        see("Nothing is shared")
        shot("01 first start")

        app.buttons["Pair a new device"].tap()
        let name = app.textFields["Name for the other device"]
        XCTAssert(name.waitForExistence(timeout: 5))
        name.tap()
        name.typeText("my pc")
        find(app.buttons["Start pairing"]).tap()
        see("Give the other device a short name")
        shot("02 pair, with a problem")
        text("Give the other device a short name").tap()
        gone(text("Give the other device a short name"))

        app.buttons["Choose folder"].tap()
        let cancel = app.buttons["Cancel"]
        XCTAssert(cancel.waitForExistence(timeout: 20))
        sleep(2)
        shot("03 choose folder")
        cancel.tap()

        name.tap()
        name.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 5) + "windows")
        find(app.buttons["Start pairing"]).tap()
        see("1. Send your code to windows")
        XCTAssertFalse(app.buttons["Continue"].isEnabled)
        app.buttons["Copy"].tap()
        app.buttons["Send"].tap()
        XCTAssert(app.otherElements["ActivityListView"].waitForExistence(timeout: 30))
        sleep(2)
        shot("04 share sheet")
        let close = app.buttons["Close"].exists ? app.buttons["Close"] : app.buttons["header.closeButton"]
        if close.exists { close.tap() } else { app.swipeDown(velocity: .fast) }
        sleep(1)

        let other = app.descendants(matching: .any).matching(NSPredicate(format: "elementType IN {49, 52} AND placeholderValue == 'Other code'")).firstMatch
        XCTAssert(other.waitForExistence(timeout: 5))
        other.tap()
        other.typeText("nonsense")
        app.buttons["Continue"].tap()
        see("Code not accepted")
        app.buttons["Paste"].tap()
        sleep(1)
        shot("05 codes")
        app.buttons["Continue"].tap()
        see("Is this number the same on both screens?")
        shot("06 safety number")
        app.buttons["No, they differ"].tap()
        see("1. Send your code to windows")
        app.buttons["Paste"].tap()
        sleep(1)
        app.buttons["Continue"].tap()
        app.buttons["Yes, they are the same"].tap()
        see("Connected, encrypted")
        app.buttons["Disconnect"].firstMatch.tap()
        see("Disconnected by you")
        XCTAssert(app.buttons["connect windows"].exists)
    }

    func testHomeAndWakeSettings() {
        launch("-shared")
        see("Holiday pictures")
        shot("10 home")
        app.buttons["device windows"].tap()
        XCTAssert(app.buttons["Done"].waitForExistence(timeout: 5))
        shot("11 device")
        app.switches.firstMatch.switches.firstMatch.tap()
        see("Set a wake password first.") // the sheet closes and the page says why
        shot("12 problem on home")
        app.buttons["device windows"].tap()
        app.buttons["Delete the saved wake password"].tap()
        gone(app.buttons["Delete the saved wake password"])
        app.buttons["Done"].tap()

        find(app.buttons["Set up"]).tap()
        let password = app.secureTextFields.firstMatch
        XCTAssert(password.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Set password"].isEnabled)
        password.tap()
        password.typeText("short")
        find(app.buttons["Set password"]).tap()
        see("The password needs at least 8 characters.")
        password.tap()
        password.typeText("long enough 1")
        find(app.buttons["Set password"]).tap()
        XCTAssert(app.buttons["Change password and folder"].waitForExistence(timeout: 5))
        shot("13 remote wake")
        find(app.switches["linux-pc"].switches.firstMatch).tap()
        app.swipeUp()
        see("iOS pauses apps")
        shot("14 remote wake, below")
        app.navigationBars.buttons.firstMatch.tap()
        see("On for linux-pc, while PeerBurrow is open")
        app.swipeUp()
        see("Version 1.4")
        shot("15 home, below")
        app.swipeDown()
        app.swipeDown()
        see("May wake this phone")
        find(app.buttons["Set up"]).tap()
        find(app.buttons["Turn off for all devices"]).tap()
        gone(app.buttons["Turn off for all devices"])
        app.navigationBars.buttons.firstMatch.tap()
        see("Off. No device can connect")
        app.swipeDown()
        find(app.buttons["Share nothing"]).tap()
        see("Nothing is shared")
        app.swipeDown()
        app.buttons["device old-laptop"].tap()
        app.buttons["Forget device"].tap()
        gone(app.buttons["connect old-laptop"])
    }

    func testWakeDialog() {
        launch()
        app.buttons["connect linux-pc"].tap()
        see("Calling linux-pc")
        see("Press Connect there too. No code is needed.")
        shot("20 calling")
        app.buttons["Nobody there? Wake it"].tap()
        let password = app.secureTextFields["Wake password"]
        XCTAssert(password.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Wake it"].isEnabled)
        password.tap()
        password.typeText("open sesame")
        app.switches.firstMatch.switches.firstMatch.tap()
        shot("21 wake dialog")
        app.buttons["Wake it"].tap()
        see("Waking it. If nothing happens")
        see("Connected, encrypted")
        app.buttons["Disconnect"].firstMatch.tap()
        see("Disconnected by you")
        app.buttons["device linux-pc"].tap()
        XCTAssert(app.buttons["Delete the saved wake password"].waitForExistence(timeout: 5)) // it was remembered
    }

    func testTabs() {
        launch("-shared")
        openGallery()
        app.tabBars.buttons["Files"].tap()
        see("Shared by us, read only: Holiday pictures (12 files)")
        text("readme.txt").tap()
        see("%")
        shot("30 files")
        see("Saved")
        text("letters/locked.docx").tap()
        see("The file cannot be read there.")
        see("Not saved")
        app.buttons["Refresh"].tap()
        app.buttons["Download all"].tap()
        see("%")
        shot("31 download all")

        app.tabBars.buttons["Chat"].tap()
        see("Hello, the pictures")
        let field = app.descendants(matching: .any).matching(NSPredicate(format: "elementType IN {49, 52} AND placeholderValue == 'Message'")).firstMatch
        field.tap()
        field.typeText("Thank you")
        app.buttons["Send"].tap()
        see("Got it: Thank you")
        shot("32 chat")
        app.swipeDown()

        app.tabBars.buttons["Web"].tap()
        see("Port 8080")
        shot("33 web")
        app.buttons["Open"].firstMatch.tap()
        XCTAssert(app.buttons["Done"].waitForExistence(timeout: 20) || app.buttons["Close"].waitForExistence(timeout: 5))
        sleep(6)
        shot("34 web page")
        see("This page came through the link.", 5)
        (app.buttons["Done"].exists ? app.buttons["Done"] : app.buttons["Close"]).tap()
        see("http://127.0.0.1:")
        shot("35 web, opened")

        app.tabBars.buttons["Log"].tap()
        see("Connected to windows at")
        shot("36 log")
        app.tabBars.buttons["Media"].tap()
        XCTAssert(app.buttons["IMG_4210.jpg"].waitForExistence(timeout: 5))
    }

    func testOldVersionAndLostLink() {
        launch()
        app.buttons["connect old-laptop"].tap()
        see("old-laptop has version 1.2, this is 1.4. Update the older one.")
        XCTAssertFalse(app.tabBars.buttons["Media"].exists)
        see("We share nothing")
        see("Link lost, trying again")
        shot("40 link lost")
        app.tabBars.buttons["Web"].tap()
        see("No web servers. old-laptop has to add one and allow this phone.")
        see("Connected, encrypted")
    }

    func testGallery() {
        launch()
        openGallery()
        see("Today")
        sleep(2)
        XCTAssert(app.staticTexts["old-camera.avi"].exists)
        shot("50 gallery")
        let first = app.buttons["IMG_4210.jpg"], wide = first.frame.width
        app.windows.firstMatch.pinch(withScale: 2, velocity: 2)
        sleep(1)
        XCTAssertGreaterThan(first.frame.width, wide * 1.3)
        shot("51 two columns")
        for _ in 0..<4 { app.buttons["IMG_4209.jpg"].pinch(withScale: 0.4, velocity: -2) }
        sleep(1)
        let month = DateFormatter()
        month.locale = Locale(identifier: "en_GB")
        month.dateFormat = "MMMM yyyy"
        see(month.string(from: Date()))
        XCTAssertLessThan(first.frame.width, wide / 2)
        XCTAssertFalse(app.staticTexts["old-camera.avi"].exists) // no room for names
        shot("52 seven columns, by month")
        for _ in 0..<3 { app.swipeUp(velocity: .fast) }
        see("74 photos, 3 videos")
        see("Without a date")
        shot("53 the end")
        app.buttons["Videos"].tap()
        see("3 videos")
        shot("54 videos")
        app.buttons["Mountains"].tap()
        see("24 photos")
        app.buttons["Photos"].tap()
        app.buttons["All"].tap()
        XCTAssert(first.waitForExistence(timeout: 5))
    }

    func testViewer() {
        launch()
        openGallery()
        app.buttons["IMG_4210.jpg"].tap()
        XCTAssert(place.waitForExistence(timeout: 5))
        XCTAssert(place.label.contains("IMG_4210.jpg"))
        let before = place.label
        sleep(2)
        shot("60 viewer")
        app.swipeLeft()
        sleep(1)
        XCTAssertNotEqual(place.label, before)
        app.swipeRight()
        sleep(1)
        XCTAssertEqual(place.label, before)

        let photo = app.images["photo"].firstMatch, size = photo.frame.width
        photo.doubleTap()
        sleep(1)
        XCTAssertGreaterThan(photo.frame.width, size * 2)
        shot("61 double tap")
        app.windows.firstMatch.swipeLeft(velocity: .slow) // moves the photo, not the page
        XCTAssertEqual(place.label, before)
        photo.doubleTap()
        sleep(1)
        XCTAssertEqual(photo.frame.width, size, accuracy: 2)
        photo.pinch(withScale: 2, velocity: 2)
        sleep(1)
        XCTAssertGreaterThan(photo.frame.width, size * 1.3)
        photo.doubleTap()
        sleep(1)

        photo.tap()
        gone(place)
        shot("62 without controls")
        photo.tap()
        XCTAssert(place.waitForExistence(timeout: 5))
        app.buttons["Show IMG_4209.jpg"].tap()
        XCTAssert(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'IMG_4209.jpg'")).firstMatch.waitForExistence(timeout: 5))
        app.buttons["Download original"].tap()
        XCTAssert(app.buttons["Saved"].waitForExistence(timeout: 10))
        shot("63 downloaded")

        let middle = app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.4))
        middle.press(forDuration: 0.05, thenDragTo: app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.45)))
        sleep(1)
        XCTAssert(place.exists) // too short to close it
        middle.press(forDuration: 0.05, thenDragTo: app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.75)))
        gone(place)
        shot("64 closed again")

        app.buttons["scan.heic"].tap()
        see("No preview. You can still download the file.")
        shot("65 no preview")
        app.buttons["Close"].tap()
        gone(place)
    }

    func testVideo() {
        launch()
        openGallery()
        app.buttons["Videos"].tap()
        app.buttons["sunset.mp4"].tap()
        XCTAssert(app.buttons["Play"].waitForExistence(timeout: 5))
        sleep(1)
        shot("70 video")
        app.buttons["Play"].tap()
        gone(app.buttons["Download original"])
        sleep(8)
        shot("71 video plays")
        XCTAssert(app.buttons["Close"].firstMatch.exists)
        XCTAssertFalse(text("This phone cannot play this video").exists)
        app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        sleep(1)
        shot("72 player controls")
        // Moving the time must not turn the page.
        let bar = { (x: Double) in self.app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: x, dy: 0.933)) }
        // The player hides its bar by itself after some seconds, and then a drag there does turn the page.
        sleep(6)
        app.windows.firstMatch.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.3)).tap()
        bar(0.7).press(forDuration: 0.1, thenDragTo: bar(0.25))
        sleep(1)
        XCTAssert(place.label.contains("sunset.mp4"))
        XCTAssertFalse(app.buttons["Download original"].exists)
        shot("72b time moved")
        app.swipeLeft()
        XCTAssert(app.buttons["Download original"].waitForExistence(timeout: 5))
        app.buttons["Show old-camera.avi"].tap()
        app.buttons["Play"].tap()
        see("This phone cannot play this video. You can still download it.", 20)
        shot("73 cannot play")
        app.swipeLeft()
        XCTAssert(app.buttons["Download original"].waitForExistence(timeout: 5))
        app.buttons["Show too-old.mp4"].tap()
        app.buttons["Play"].tap()
        see("needs version 1.3 or newer")
        shot("74 problem with a video")
    }

    /// The workflow turns the simulator dark for this one.
    func testDarkAndLarge() {
        app.launchArguments = ["-shared", "-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityL"]
        app.launch()
        XCTAssert(app.buttons["connect windows"].waitForExistence(timeout: 20))
        shot("80 home, dark and large text")
        app.buttons["connect windows"].tap()
        see("Connected, encrypted")
        app.tabBars.buttons["Files"].tap()
        sleep(1)
        shot("81 files, dark and large text")
        app.tabBars.buttons["Chat"].tap()
        sleep(1)
        shot("82 chat, dark and large text")
    }
}
