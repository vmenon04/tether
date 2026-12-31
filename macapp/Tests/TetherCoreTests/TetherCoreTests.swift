import XCTest

@testable import TetherCore

/// The same files tests/test_today.py holds the server to.
private func sample(_ name: String) throws -> Data {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .appendingPathComponent("../../../tests/samples")
    return try Data(contentsOf: root.appendingPathComponent(name))
}

private func time(_ text: String) -> Date { ISO8601DateFormatter().date(from: text)! }

final class SummaryTests: XCTestCase {
    private func values(_ rows: [Summary.Row]) -> [String] {
        rows.map { $0.unit.isEmpty ? $0.value : "\($0.value) \($0.unit)" }
    }

    func testAnOrdinaryMorning() throws {
        let today = try Today.decode(sample("today.json"))
        let now = time("2026-12-29T14:12:00Z")
        let summary = Summary(today, lastDrain: now.addingTimeInterval(-48 * 60), now: now)
        XCTAssertEqual(summary.title, "Last night")
        XCTAssertEqual(values(summary.night), ["7 h 12", "71", "62 ms", "51 bpm"])
        XCTAssertEqual(summary.night.map(\.tone), [.good, .good, .none, .none])
        XCTAssertEqual(values(summary.activity), ["88", "12 min"])
        XCTAssertEqual(summary.battery, "64%")
        XCTAssertEqual(summary.freshness, "Band read 48 min ago")
        XCTAssertNil(summary.empty)
    }

    func testAnOldNightSaysSoAndMissingNumbersAreNotZero() throws {
        let today = try Today.decode(sample("today_old.json"))
        let now = time("2026-12-29T18:00:00Z")
        let summary = Summary(today, lastDrain: now, now: now)
        XCTAssertEqual(summary.title, "Night to Sun 27 Dec")
        XCTAssertEqual(values(summary.night)[1], "–")
        XCTAssertEqual(values(summary.activity)[0], "–")
        XCTAssertFalse(summary.activity.contains { $0.label.contains("today") || $0.label.contains("yesterday") })
        // The band was read just now but had nothing new: the age of the data is what matters.
        XCTAssertEqual(summary.freshness, "Newest data 2 days ago")
        XCTAssertTrue(summary.stale)
    }

    func testBeforeTheFirstNight() throws {
        let summary = Summary(try Today.decode(sample("today_empty.json")), lastDrain: nil, now: Date())
        XCTAssertNotNil(summary.empty)
        XCTAssertNil(summary.battery)
        XCTAssertEqual(summary.freshness, "No data from the band yet")
    }

    func testHours() {
        XCTAssertEqual(Summary.hours(6.5), "6 h 30")
        XCTAssertEqual(Summary.hours(6.999), "7 h 00")  // not "6 h 60"
    }

    func testAgo() {
        let now = Date()
        func ago(_ minutes: Double) -> String { Summary.ago(now.addingTimeInterval(-minutes * 60), now) }
        XCTAssertEqual(ago(0.2), "just now")
        XCTAssertEqual(ago(-5), "just now")  // a clock that is a little ahead
        XCTAssertEqual(ago(59), "59 min ago")
        XCTAssertEqual(ago(47 * 60), "47 h ago")
        XCTAssertEqual(ago(49 * 60), "2 days ago")
    }
}

final class ServerTests: XCTestCase {
    private var folder = Folder(FileManager.default.temporaryDirectory)

    override func setUpWithError() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        folder = Folder(url)
    }

    override func tearDownWithError() throws {
        try FileManager.default.removeItem(at: folder.url)
    }

    private func write(_ name: String, _ text: String) throws {
        try Data(text.utf8).write(to: folder.url.appendingPathComponent(name))
    }

    /// As src/tether/mac/install.py writes it.
    private func install() throws {
        try write("install.json", """
            {"schema": 1, "version": "0.21.0", "api_url": "http://localhost:8001",
             "grafana_url": "http://localhost:3001/grafana/"}
            """)
    }

    private func status(_ code: Int, _ body: Data) async -> Status {
        await Server(folder: folder, get: { url in
            XCTAssertEqual(url.absoluteString, "http://localhost:8001/api/today")
            return (body, code)
        }).status()
    }

    func testWithoutAnInstallNothingIsAsked() async {
        let status = await Server(folder: folder, get: { _ in fatalError() }).status()
        XCTAssertEqual(status, .notInstalled)
    }

    func testReady() async throws {
        try install()
        // As State.save writes it, microseconds and all.
        try write("auto-drain-state.json", #"{"last_success": "2026-12-29T13:24:00.123456+00:00", "alerted": {}}"#)
        XCTAssertEqual(folder.drainState().lastSuccess, time("2026-12-29T13:24:00Z"))
        let status = await status(200, try sample("today.json"))
        guard case .ready(let summary, _) = status else { return XCTFail("\(status)") }
        XCTAssertTrue(summary.freshness.hasPrefix("Band read"))
    }

    func testProblems() async throws {
        try install()
        let unavailable = await status(503, Data(#"{"status": "unavailable"}"#.utf8))
        XCTAssertEqual(unavailable, .down)
        let nonsense = await status(200, Data("<html>".utf8))
        XCTAssertEqual(nonsense, .down)
        let newer = await status(200, Data(#"{"schema": 2, "nothing": "else"}"#.utf8))
        XCTAssertEqual(newer, .appTooOld)
        let offline = await Server(folder: folder, get: { _ in throw URLError(.cannotConnectToHost) }).status()
        XCTAssertEqual(offline, .down)
    }

    func testItAsksSoonerWhileSomethingIsWrong() {
        XCTAssertLessThan(delay(after: .down), 60)
    }

    func testOnlyTheServersPagesStayInTheWindow() {
        let server = URL(string: "http://localhost:8000")!
        func stays(_ text: String) -> Bool { staysInWindow(URL(string: text)!, server: server) }
        XCTAssertTrue(stays("http://localhost:8000/trends?days=7"))
        XCTAssertFalse(stays("http://localhost:3001/grafana/"))
        XCTAssertFalse(stays("https://github.com/vmenon04/tether"))
        XCTAssertFalse(stays("file:///etc/passwd"))
    }
}

final class DrainTests: XCTestCase {
    private let now = time("2026-12-29T14:00:00Z")
    private func ago(_ hours: Double) -> Date { now.addingTimeInterval(-hours * 3600) }

    private func warnings(
        _ code: String? = "drained", read: Double? = 1, today: Today? = nil, down: Double? = nil,
        versions: (String?, String?) = ("1.0.0", "1.0.0")
    ) -> [Warning] {
        Warning.all(
            drain: DrainState(lastSuccess: read.map(ago), lastOutcomeCode: code), today: today,
            serverDownSince: down.map(ago), appVersion: versions.0, serverVersion: versions.1, now: now)
    }

    func testAnOrdinaryDayHasNoWarnings() throws {
        XCTAssertEqual(warnings(today: try Today.decode(sample("today.json"))), [])
        // A band that is away, or was never read, is no reason for one either.
        for code in ["out_of_range", "unreachable", "incomplete", "stopped", "error", nil] {
            XCTAssertEqual(warnings(code), [])
            XCTAssertEqual(warnings(code, read: nil), [])
        }
    }

    func testWarningsAndTheirOrder() throws {
        let old = try Today.decode(sample("today_old.json"))  // newest data 27 Dec 12:00, battery 12%
        XCTAssertEqual(
            warnings("stale_bond", read: 49, today: old, down: 1, versions: ("1.0.0", "1.1.0")),
            [.staleBond, .serverDown, .notRead(days: 2), .battery(12), .versionsDiffer])
        XCTAssertEqual(warnings("restore_failed"), [.restoreFailed])
        XCTAssertEqual(warnings("no_permission"), [.noPermission])
        XCTAssertEqual(warnings("no_transfer"), [.noTransfer])
        XCTAssertEqual(warnings(down: 0.01), [])  // it may be starting
        XCTAssertEqual(warnings(versions: (nil, "1.1.0")), [])
    }

    func testABandThatRecordsNothing() throws {
        let old = try Today.decode(sample("today_old.json"))
        let since = Warning.nothingRecorded(since: time("2026-12-27T12:00:00Z"))
        XCTAssertEqual(warnings(read: 1, today: old), [since, .battery(12)])
        XCTAssertEqual(warnings(read: 0.2, today: old), [.battery(12)])  // still being taken in
        XCTAssertEqual(warnings(read: 47, today: old), [.battery(12)])  // read 3 h after the data
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/New_York")!
        XCTAssertTrue(since.text(calendar: calendar).contains("since Sunday 07:00."))
    }

    func testNotificationsRepeatAfterTwentyHours() {
        let all: [Warning] = [.noPermission, .battery(12), .versionsDiffer]
        XCTAssertEqual(dueNotifications(all, sent: [:], now: now), [.noPermission, .battery(12)])
        XCTAssertEqual(
            dueNotifications(all, sent: ["permission": ago(21), "battery": ago(19)], now: now),
            [.noPermission])
    }

    /// Kept in step with the names in src/tether/band/autodrain.py by tests/test_autodrain.py.
    func testRequests() {
        XCTAssertEqual(DrainRequest.scheduled.arguments, ["scripts/auto_drain.py"])
        XCTAssertEqual(DrainRequest.clock.arguments, ["scripts/auto_drain.py", "--clock"])
        let reread = DrainRequest.reread(weeks: 2, confirmation: "typed")
        XCTAssertEqual(reread.arguments, ["scripts/auto_drain.py", "--now", "--reread-hours", "336"])
        XCTAssertEqual(reread.input, "typed\n")
        XCTAssertEqual(DrainRequest.now.input, "")
        XCTAssertNil(note(on: "drained"))
        XCTAssertNotNil(note(on: "out_of_range"))
    }
}

final class DrainFilesTests: XCTestCase {
    private var folder = Folder(FileManager.default.temporaryDirectory)

    override func setUpWithError() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        folder = Folder(url)
    }

    override func tearDownWithError() throws { try FileManager.default.removeItem(at: folder.url) }

    private func write(_ name: String, _ text: String) throws {
        try Data(text.utf8).write(to: folder.url.appendingPathComponent(name))
    }

    func testDrainsStartByThemselvesOnlyAfterOneAndWithoutTheWhoopApp() throws {
        XCTAssertFalse(folder.drainsAutomatically())
        try write("auto-drain-config.json", #"{"repo": "/x", "restore": false}"#)
        XCTAssertFalse(folder.drainsAutomatically())
        try write("auto-drain-state.json", #"{"last_success": "2026-12-29T13:24:00.5+00:00"}"#)
        XCTAssertTrue(folder.drainsAutomatically())
        try write("auto-drain-config.json", #"{"repo": "/x", "restore": true}"#)
        XCTAssertFalse(folder.drainsAutomatically())
        try write("auto-drain-config.json", #"{"repo": "/x"}"#)  // the script then restores
        XCTAssertFalse(folder.drainsAutomatically())
    }

    func testProgress() throws {
        func progress(_ pid: Int32, _ phase: String, _ pages: String) throws -> DrainProgress? {
            try write("drain-progress.json", """
                {"pid": \(pid), "started_at": "2026-12-29T14:00:00.123456+00:00", "phase": "\(phase)",
                 "pages_pending": \(pages), "chunks": 3, "megabytes": 0.1}
                """)
            return folder.drainProgress()
        }
        XCTAssertNil(folder.drainProgress())
        let mine = getpid(), start = time("2026-12-29T14:00:00Z")
        XCTAssertEqual(try progress(mine, "scanning", "null")?.text(now: start), "Looking for the band")
        let reading = try progress(mine, "reading", "5000")
        XCTAssertEqual(reading?.text(now: start), "Reading the band, about 7 min left")
        XCTAssertEqual(reading?.text(now: start.addingTimeInterval(900)), "Reading the band, almost done")
        XCTAssertEqual(
            try progress(mine, "reading", "120000")?.text(now: start), "Reading the band, about 3 h left")
        XCTAssertNil(try progress(999_999, "reading", "5000"))  // left behind by a killed run
    }
}

final class SetupTests: XCTestCase {
    func testPairThenRead() {
        var setup = Setup()
        setup.whoopApp = true
        setup.busy = "Looking"
        setup.ended(.clock, code: "unreachable")
        XCTAssertEqual(setup.step, .pair)
        XCTAssertNil(setup.busy)
        XCTAssertEqual(setup.problem?.text, note(on: "unreachable"))
        setup.ended(.clock, code: "no_permission")
        XCTAssertEqual(setup.problem?.fix, .openPrivacySettings)
        setup.ended(.clock, code: "clock_set")
        XCTAssertEqual(setup.step, .read)
        XCTAssertNil(setup.problem)
        setup.ended(.reread(weeks: 1, confirmation: "reread"), code: "incomplete")
        XCTAssertEqual(setup.step, .read)
        XCTAssertNotNil(setup.problem)
        setup.ended(.now, code: "drained")
        XCTAssertEqual(setup.step, .done)
        XCTAssertTrue(setup.whoopApp)
    }

    func testEveryEndingSaysSomething() {
        for code in ["error", "busy", "stale_bond", "no_transfer", "restore_failed", "unknown", nil] {
            var setup = Setup()
            setup.ended(.now, code: code)
            XCTAssertFalse(setup.problem?.text.isEmpty ?? true, code ?? "nil")
        }
    }

    func testDuration() {
        XCTAssertEqual(Setup.duration(weeks: 1), "about 45 minutes")
        XCTAssertEqual(Setup.duration(weeks: 2), "about 1½ hours")
        XCTAssertEqual(Setup.duration(weeks: 3), "about 2½ hours")
    }
}
