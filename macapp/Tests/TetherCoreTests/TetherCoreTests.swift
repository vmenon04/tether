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
    private let start = Date(timeIntervalSince1970: 1_800_000_000)

    private func progress(_ phase: String, refused: Bool = false, pages: Int? = nil) throws -> DrainProgress {
        let json = """
            {"pid": 1, "phase": "\(phase)", "started_at": "2027-01-15T08:00:00+00:00",
             "pages_pending": \(pages.map(String.init) ?? "null"), "refused": \(refused)}
            """
        return try decoder().decode(DrainProgress.self, from: Data(json.utf8))
    }

    private func today(newest: Date?, night: Bool) throws -> Today {
        let name = night ? "today.json" : "today_empty.json"
        var json = String(decoding: try sample(name), as: UTF8.self)
        let value = newest.map { "\"\(ISO8601DateFormatter().string(from: $0))\"" } ?? "null"
        json = json.replacingOccurrences(
            of: #""newest_data_at": [^,]*"#, with: "\"newest_data_at\": \(value)", options: .regularExpression)
        return try Today.decode(Data(json.utf8))
    }

    private func read() -> Setup {
        var setup = Setup()
        setup.step = .read
        setup.started(.now)
        setup.ended(.now, code: "drained", now: start)
        return setup
    }

    func testPairing() throws {
        var setup = Setup()
        setup.step = .pair
        setup.started(.pair)
        XCTAssertEqual(setup.pairing, .looking)
        func after(_ seconds: Double, _ phase: String, refused: Bool = false) throws -> Setup.Pairing? {
            setup.follow(try progress(phase, refused: refused), now: start.addingTimeInterval(seconds))
            return setup.pairing
        }
        XCTAssertEqual(try after(5, "scanning"), .looking)
        XCTAssertEqual(try after(31, "scanning"), .stillLooking)
        XCTAssertEqual(try after(33, "found"), .found)
        XCTAssertEqual(try after(34, "pairing"), .accepting)
        XCTAssertEqual(try after(36, "scanning", refused: true), .refused)
        XCTAssertEqual(try after(38, "permission", refused: true), .permission)
        setup.ended(.pair, code: "unreachable", now: start)
        XCTAssertEqual(setup.step, .pair)
        XCTAssertFalse(setup.running)
        XCTAssertNotNil(setup.problem)
        setup.started(.pair)
        XCTAssertNil(setup.problem)
        setup.ended(.pair, code: "clock_set", now: start)
        XCTAssertEqual(setup.step, .read)
    }

    func testStoppingThePairingIsNoProblem() {
        var setup = Setup()
        setup.step = .pair
        setup.started(.pair)
        setup.ended(.pair, code: "stopped", now: start)
        XCTAssertEqual(setup.step, .pair)
        XCTAssertNil(setup.problem)
    }

    func testReading() throws {
        var setup = Setup()
        setup.step = .read
        setup.started(.reread(weeks: 3, confirmation: "reread"))
        setup.follow(try progress("reading", pages: 8000), now: start.addingTimeInterval(300))  // of 600
        XCTAssertEqual(setup.reading, Setup.Reading(fraction: 0.5, minutesLeft: 5))
        setup.follow(try progress("reading", pages: 8000), now: start.addingTimeInterval(900))
        XCTAssertEqual(setup.reading, Setup.Reading(fraction: 0.98, minutesLeft: 1))
        setup.ended(.reread(weeks: 3, confirmation: "reread"), code: "incomplete", now: start)
        XCTAssertEqual(setup.step, .read)
        XCTAssertNotNil(setup.problem)
    }

    func testTheFirstNightIsTheOneJustRead() throws {
        var setup = read()
        XCTAssertTrue(setup.waiting)
        // An earlier import: older numbers are not the first night.
        setup.received(try today(newest: start.addingTimeInterval(-86400), night: true), now: start)
        XCTAssertTrue(setup.waiting)
        setup.received(try today(newest: start.addingTimeInterval(-600), night: true), now: start)
        XCTAssertNotNil(setup.today)
        XCTAssertFalse(setup.waiting)
    }

    func testWithoutANightItDoesNotWaitForEver() throws {
        var setup = read()
        setup.received(try today(newest: start.addingTimeInterval(-600), night: false), now: start)
        XCTAssertTrue(setup.noNight)
        setup = read()
        setup.received(try today(newest: nil, night: false), now: start.addingTimeInterval(60))
        XCTAssertTrue(setup.waiting)
        setup.gaveUp(now: start.addingTimeInterval(7 * 60))
        XCTAssertTrue(setup.noNight)
    }

    func testOnlyTheSetupsOwnRequestsMoveIt() {
        var setup = Setup()
        setup.started(.now)  // the dropdown's button, with the setup still at its first step
        setup.ended(.now, code: "drained", now: start)
        XCTAssertEqual(setup, Setup())
    }

    func testEveryEndingSaysSomething() {
        for code in ["error", "busy", "stale_bond", "no_transfer", "restore_failed", "unknown", nil] {
            var setup = Setup()
            setup.step = .read
            setup.started(.now)
            setup.ended(.now, code: code, now: start)
            XCTAssertFalse(setup.problem?.text.isEmpty ?? true, code ?? "nil")
        }
    }
}

final class BackupTests: XCTestCase {
    private let now = time("2026-12-29T12:00:00Z")
    private func ago(_ hours: Double) -> Date { now.addingTimeInterval(-hours * 3600) }

    func testReadsWhatTheCommandWrote() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: url) }
        let folder = Folder(url)
        XCTAssertNil(folder.backupFolder())
        XCTAssertEqual(folder.backupState(), BackupState())
        try Data(#"{"folder": "/Volumes/Disk/Tether Backup/ab12", "recipient": "age1x"}"#.utf8)
            .write(to: url.appendingPathComponent("backup-config.json"))
        let state = #"""
            {"last_success": "2026-12-29T10:00:00+00:00", "last_attempt": "2026-12-29T11:00:00+00:00",
             "code": "folder_missing", "copied": 70, "total": 71, "settings": "f"}
            """#
        try Data(state.utf8).write(to: url.appendingPathComponent("backup-state.json"))
        XCTAssertEqual(folder.backupFolder()?.lastPathComponent, "ab12")
        XCTAssertNil(folder.recoveryWords())
        let words = url.appendingPathComponent("recovery-words")
        try FileManager.default.createDirectory(at: words, withIntermediateDirectories: true)
        try Data("a-b-c-d-e-f-g-h-i-j\n".utf8).write(to: words.appendingPathComponent("ab12.txt"))
        XCTAssertEqual(folder.recoveryWords()?.text, "a-b-c-d-e-f-g-h-i-j")
        XCTAssertEqual(
            folder.backupState(),
            BackupState(lastSuccess: ago(2), lastAttempt: ago(1), code: "folder_missing", copied: 70, total: 71))
    }

    func testWhenABackupIsDue() {
        func due(_ success: Double?, _ attempt: Double?, drain: Double?) -> Bool {
            BackupState(lastSuccess: success.map(ago), lastAttempt: attempt.map(ago))
                .due(lastDrain: drain.map(ago), now: now)
        }
        XCTAssertTrue(due(nil, nil, drain: nil))
        XCTAssertFalse(due(3, 3, drain: 5))
        XCTAssertTrue(due(3, 3, drain: 1))
        XCTAssertFalse(due(3, 3, drain: 0.01))  // still settling
        XCTAssertTrue(due(25, 25, drain: 30))
        XCTAssertFalse(due(25, 0.1, drain: 1))  // just tried
    }

    func testWarnings() {
        func warnings(_ code: String?, success: Double?) -> [Warning] {
            Warning.all(
                drain: DrainState(), today: nil, serverDownSince: nil, appVersion: nil, serverVersion: nil,
                backup: BackupState(lastSuccess: success.map(ago), code: code), now: now)
        }
        XCTAssertEqual(warnings("done", success: 100), [])
        XCTAssertEqual(warnings("running", success: 100), [])
        XCTAssertEqual(warnings("folder_missing", success: 30), [])  // a disk that is away for a day
        XCTAssertEqual(warnings("no_space", success: 1), [.backupFull])
        let gone = warnings("folder_missing", success: 96)
        XCTAssertEqual(gone, [.notBackedUp(since: ago(96), folderGone: true)])
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        XCTAssertEqual(
            gone[0].text(calendar: calendar),
            "Not backed up since Friday 25 December. The backup folder can't be found. Is the disk connected?")
        XCTAssertEqual(gone[0].fix?.action, .setUpBackup)
    }

    func testTheSetup() {
        let cloud = BackupSetup.Place(.iCloud, URL(fileURLWithPath: "/a"))
        var setup = BackupSetup(places: [cloud])
        XCTAssertEqual(setup.chosen, cloud)
        for path in ["/b", "/c"] { setup.add(.init(.folder, URL(fileURLWithPath: path))) }
        XCTAssertEqual(setup.places.map(\.url.path), ["/a", "/c"])  // one folder of your own at a time
        XCTAssertEqual(setup.chosen?.url.path, "/c")
        setup.started()
        setup.answered(Data(#"{"code": "no_access", "text": "Not there."}"#.utf8))
        XCTAssertEqual([setup.problem, setup.words?.text], ["Not there.", nil])
        XCTAssertEqual(setup.step, .place)
        setup.started()
        XCTAssertNil(setup.problem)
        setup.answered(Data())
        XCTAssertNotNil(setup.problem)
        setup.started()
        setup.answered(Data(#"{"words": "a-b-c-d-e-f-g-h-i-j"}"#.utf8))
        XCTAssertEqual(setup.step, .words)
        XCTAssertEqual(setup.words?.spoken, "a b c d e f g h i j")
        XCTAssertNil(RecoveryWords("a-b"))
    }

    func testTheReminder() {
        func remind(_ days: Double, saved: Bool = false) -> Bool {
            RecoveryWords.remind(turnedOn: ago(days * 24), saved: saved, now: now)
        }
        XCTAssertEqual((0...40).filter { remind(Double($0) + 0.5) }, [7, 14, 21, 28])
        XCTAssertFalse(remind(7.5, saved: true))
    }
}

final class RestoreTests: XCTestCase {
    private let list = WordList(
        "harbor violin maple orbit orange candle river anchor velvet pepper summit act action")

    func testCompletingWords() {
        XCTAssertEqual(list.completion(of: "har"), "harbor")
        XCTAssertNil(list.completion(of: "or"))
        XCTAssertEqual(list.completion(of: "act"), "act")  // a word, and the start of another
        XCTAssertNil(list.completion(of: "harbour"))  // not in the list, so not guessed
        XCTAssertNil(list.completion(of: ""))
    }

    func testTypingWords() {
        var restore = Restore(list: list)
        restore.type("Har", at: 0)
        XCTAssertEqual(restore.typed[0], "har")
        XCTAssertEqual(restore.at, 0)
        restore.type("har ", at: 0)
        XCTAssertEqual([restore.typed[0], "\(restore.at ?? -1)"], ["harbor", "1"])
        restore.type("violin maple", at: 1)
        XCTAssertEqual(Array(restore.typed.prefix(4)), ["harbor", "violin", "maple", ""])
        XCTAssertNil(restore.words)
        // All ten pasted into any field, as copied or numbered.
        restore.type("1. harbor 2. violin 3. maple 4. orbit 5. candle 6. river 7. anchor 8. velvet 9. pepper 10. summit", at: 4)
        XCTAssertEqual(restore.words, "harbor-violin-maple-orbit-candle-river-anchor-velvet-pepper-summit")
        XCTAssertNil(restore.at)
        var other = Restore(list: list)
        XCTAssertFalse(other.fill("harbor violin"))
        XCTAssertFalse(other.fill("https://example.com/a/b/c/d/e/f/g"))
        XCTAssertTrue(other.fill(restore.words!))
    }

    private func backup(_ name: String, hasWords: Bool = false) -> FoundBackup {
        FoundBackup(url: URL(fileURLWithPath: name), place: name, recordings: 1, first: nil, last: nil, hasWords: hasWords)
    }

    func testTheSteps() {
        var restore = Restore(list: list)
        restore.received([])
        XCTAssertEqual(restore.step, .choose)
        restore.received([backup("a"), backup("b")])
        XCTAssertNil(restore.chosen)
        XCTAssertEqual(restore.step, .choose)
        restore = Restore(list: list)
        restore.received([backup("a")])
        XCTAssertEqual(restore.step, .words)  // nothing to choose
        var open = Restore(list: list)
        open.received([backup("a", hasWords: true)])
        XCTAssertEqual(open.step, .choose)  // no words to type
        XCTAssertEqual(open.chosen, backup("a", hasWords: true))
        restore.started()
        restore.read(Data(#"{"done": 3, "total": 7}"#.utf8))
        XCTAssertEqual([restore.done, restore.total], [3, 7])
        restore.read(Data(#"{"code": "wrong_words", "text": "No."}"#.utf8))
        restore.ended()
        XCTAssertEqual(restore.step, .words)
        XCTAssertEqual(restore.problem, "No.")
        restore.started()
        XCTAssertNil(restore.problem)
        restore.ended()  // killed
        XCTAssertNotNil(restore.problem)
        restore.started()
        restore.read(Data(#"{"added": 6, "already": 0, "damaged": 1}"#.utf8))
        restore.ended()
        XCTAssertEqual(restore.step, .done)
        XCTAssertEqual([restore.added, restore.damaged], [6, 1])
    }

    func testFindingBackups() throws {
        let files = FileManager.default
        let disk = files.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? files.removeItem(at: disk) }
        let made = disk.appendingPathComponent("Tether Backup/ab12")
        let captures = made.appendingPathComponent("captures")
        try files.createDirectory(at: captures, withIntermediateDirectories: true)
        XCTAssertEqual(FoundBackup.find(in: disk, place: "Disk"), [])
        for name in ["20261221-080000-drain.tar.gz.age", "20261112-080000-drain.tar.gz.age", ".20261222-x.tar.gz.age.part", "x"] {
            try Data().write(to: captures.appendingPathComponent(name))
        }
        try Data().write(to: made.appendingPathComponent("key.age"))
        // The disk, the folder on it, or the backup itself.
        for place in [disk, disk.appendingPathComponent("Tether Backup"), made] {
            let found = FoundBackup.find(in: place, place: "Disk")
            XCTAssertEqual(found.map(\.text), ["2 recordings, 12 November to 21 December 2026"])
            XCTAssertEqual(found.first?.hasWords, false)
        }
    }
}
