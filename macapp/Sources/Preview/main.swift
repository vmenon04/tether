// Draws the dropdown's states to PNG files:  swift run Preview <output folder>
// With a server's address after the folder, it draws the window's pages too.
import AppKit
import SwiftUI
import TetherCore
import TetherViews

let out = URL(fileURLWithPath: CommandLine.arguments.dropFirst().first ?? "preview")
let samples = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .appendingPathComponent("../../../tests/samples")

func summary(_ name: String, hoursLater: Double = 1) throws -> Status {
    let today = try Today.decode(Data(contentsOf: samples.appendingPathComponent(name)))
    let now = (today.band.newestDataAt ?? Date()).addingTimeInterval(hoursLater * 3600)
    return .ready(Summary(today, lastDrain: nil, now: now), today)
}

/// In a window: an image alone can't show a text field.
@MainActor
func draw<Content: View>(_ views: [(String, Content, String)], dark: Bool = true) throws {
    for (name, view, title) in views {
        for (look, scheme) in [(NSAppearance.Name.aqua, "light"), (.darkAqua, "dark")] where dark || scheme == "light" {
            let host = NSHostingView(rootView: view)
            let window = NSWindow(
                contentRect: NSRect(origin: .zero, size: host.fittingSize), styleMask: [.titled, .closable],
                backing: .buffered, defer: false)
            window.title = title
            window.appearance = NSAppearance(named: look)
            window.contentView = host
            guard let frame = host.superview, let bitmap = frame.bitmapImageRepForCachingDisplay(in: frame.bounds)
            else { fatalError("could not draw \(name)") }
            frame.layoutSubtreeIfNeeded()
            frame.cacheDisplay(in: frame.bounds, to: bitmap)
            try bitmap.representation(using: .png, properties: [:])?
                .write(to: out.appendingPathComponent("\(name)-\(scheme).png"))
        }
    }
}

MainActor.assumeIsolated {
    do {
        try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
        var states: [(String, Screen)] = []
        func add(_ name: String, _ status: Status, _ change: (inout Screen) -> Void = { _ in }) {
            var screen = Screen()
            screen.status = status
            change(&screen)
            states.append((name, screen))
        }
        let today = try summary("today.json"), empty = try summary("today_empty.json")
        add("today", today)
        add("old", try summary("today_old.json", hoursLater: 60)) {
            $0.warnings = [.notRead(days: 2), .battery(12)]
        }
        add("empty", empty) { $0.everRead = false }
        add("reading", today) { $0.reading = "Reading the band, about 6 min left" }
        add("permission", empty) {
            $0.warnings = [.noPermission]
            $0.everRead = false
        }
        let old = try summary("today_old.json", hoursLater: 40)
        add("clock", old) {
            guard case .ready(_, let data) = old, let newest = data.band.newestDataAt else { return }
            $0.warnings = [.nothingRecorded(since: newest)]
        }
        add("backup-offer", today) { $0.backup = .offer }
        add("backup-remind", today) { $0.backup = .saveWords }
        add("backup-running", today) { $0.backup = .running("Backing up, 23 of 71") }
        add("down", .down) { $0.warnings = [.serverDown] }
        guard case .ready(_, let night) = today, case .ready(_, let none) = empty else { fatalError("samples") }
        var setups: [(String, Setup, Bool, Double)] = []
        func add(_ name: String, _ step: Setup.Step, older: Bool = false, _ change: (inout Setup) -> Void = { _ in }) {
            var setup = Setup()
            setup.step = step
            change(&setup)
            setups.append((name, setup, older, 2.3))
        }
        func read(_ setup: inout Setup) {
            setup.started(.now)
            setup.ended(.now, code: "drained", now: Date(timeIntervalSince1970: 0))
        }
        add("setup-1-question", .question)
        add("setup-2-pair", .pair)
        add("setup-2-pair-refused", .pair) { $0.pairing = .refused }
        add("setup-2-pair-still", .pair) { $0.pairing = .stillLooking }
        add("setup-2-pair-accepting", .pair) { $0.pairing = .accepting }
        add("setup-2-pair-problem", .pair) {
            $0.started(.pair)
            $0.ended(.pair, code: "no_permission", now: Date())
        }
        add("setup-3-read", .read)
        add("setup-3-read-older", .read, older: true)
        add("setup-3-reading", .read) { $0.reading = .init(fraction: 0.38, minutesLeft: 24) }
        add("setup-4-waiting", .read) { read(&$0) }
        add("setup-4-night", .read) {
            read(&$0)
            $0.received(night, now: Date())
        }
        add("setup-4-none", .read) {
            read(&$0)
            $0.received(none, now: Date())
        }
        // The moments of one round of the animation.
        for frame in 0..<60 {
            var setup = Setup()
            (setup.step, setup.pairing) = (.pair, .looking)
            setups.append((String(format: "tapping-%02d", frame), setup, false, Double(frame) / 15))
        }
        // Not anybody's words.
        guard let words = RecoveryWords("harbor-violin-maple-orbit-candy-river-anchor-velvet-pepper-summer")
        else { fatalError("words") }
        let home = URL(fileURLWithPath: "/Users/you"), cloud = BackupSetup.Place(.iCloud, home)
        var backups: [(String, BackupView)] = []
        @MainActor func add(
            _ name: String, _ step: BackupSetup.Step,
            _ change: (inout BackupSetup) -> Void = { _ in }
        ) {
            var setup = BackupSetup(places: [cloud, .init(.disk, URL(fileURLWithPath: "/Volumes/Backup disk"))])
            (setup.step, setup.words) = (step, words)
            change(&setup)
            backups.append((name, BackupView(setup: setup, actions: BackupActions())))
        }
        add("backup-1-place", .place)
        add("backup-1-folder", .place) { $0.add(.init(.folder, home.appendingPathComponent("Documents"), onlyHere: true)) }
        add("backup-1-problem", .place) { $0.problem = "Tether may not write to this folder." }
        add("backup-2-words", .words)
        add("backup-2-saved", .words) { ($0.saved, $0.note) = (true, "Sent") }
        add("backup-2-pdf", .words) { $0.airDrop = false }
        add("backup-2-unsaved", .unsaved)
        add("backup-2-again", .words) { $0.again = true }
        add("backup-3-copying", .done) { $0.state = BackupState(code: "running", copied: 23, total: 71) }
        add("backup-3-done", .done) {
            $0.state = BackupState(code: "done", copied: 71, total: 71)
        }
        let last = Date().addingTimeInterval(-2 * 3600)
        add("backup-4-overview", .overview) {
            $0.state = BackupState(lastSuccess: last, code: "done", copied: 71, total: 71)
            $0.saved = true
        }
        add("backup-4-missing", .overview) {
            $0.state = BackupState(lastSuccess: last.addingTimeInterval(-4 * 86400), code: "folder_missing", copied: 71, total: 72)
            $0.problem = "The backup folder can't be found. Is the disk connected?"
        }
        add("backup-3-failed", .done) { $0.state = BackupState(code: "no_access", copied: 0, total: 71) }
        guard let card = RecoveryCard(words: words).pdf() else { fatalError("card") }
        let file = out.appendingPathComponent("card.pdf")
        try card.write(to: file)
        guard RecoveryCard.read(file) == words.text else { fatalError("the card does not read back") }
        let list = WordList(try String(contentsOf: samples.appendingPathComponent("../../src/tether/mac/words.txt"), encoding: .utf8))
        let date = { (day: Double) in Date(timeIntervalSince1970: 1_794_484_800 + day * 86400) }
        let iCloud = FoundBackup(
            url: home, place: "iCloud Drive", recordings: 71, first: date(0), last: date(39), hasWords: false)
        let disk = FoundBackup(
            url: file, place: "Backup disk", recordings: 12, first: date(0), last: date(9), hasWords: false)
        var restores: [(String, RestoreView, String)] = []
        @MainActor func restore(_ name: String, _ change: (inout Restore) -> Void) {
            var restore = Restore(list: list)
            change(&restore)
            restores.append((name, RestoreView(restore: restore, actions: RestoreActions()), "Restore from a backup"))
        }
        restore("restore-1-two") {
            $0.received([iCloud, disk])
            $0.chosen = iCloud
        }
        restore("restore-1-none") { $0.received([]) }
        restore("restore-2-words") {
            $0.received([iCloud])
            for (index, word) in ["harbor ", "violin ", "maple ", "orb"].enumerated() { $0.type(word, at: index) }
        }
        restore("restore-2-card") {
            $0.received([iCloud])
            guard $0.fill(words.text) else { fatalError("not in the list") }
        }
        restore("restore-2-wrong") {
            $0.received([iCloud])
            _ = $0.fill(words.text)
            $0.started()
            $0.read(Data(#"{"code": "wrong_words", "text": "These words don't open this backup."}"#.utf8))
        }
        restore("restore-3-working") {
            $0.received([iCloud])
            $0.started()
            $0.read(Data(#"{"done": 44, "total": 71}"#.utf8))
        }
        restore("restore-4-done") {
            $0.received([iCloud])
            $0.started()
            $0.read(Data(#"{"added": 71, "already": 0, "damaged": 0}"#.utf8))
        }
        try draw(restores)
        try draw(backups.map { ($0.0, $0.1, "Backup") })
        for (name, setup, older, moment) in setups {
            let view = SetupView(setup: setup, actions: SetupActions(), older: older, moment: moment)
            try draw([(name, view, "Set up Tether")], dark: !name.hasPrefix("tapping"))
        }
        for (name, screen) in states {
            for (scheme, colour) in [(ColorScheme.light, Color.white), (.dark, Color(white: 0.16))] {
                let view = Dropdown(screen: screen, actions: Actions())
                    .background(colour)
                    .environment(\.colorScheme, scheme)
                let renderer = ImageRenderer(content: view)
                renderer.scale = 2
                guard let image = renderer.cgImage,
                    let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
                else { fatalError("could not draw \(name)") }
                try png.write(to: out.appendingPathComponent("\(name)-\(scheme == .dark ? "dark" : "light").png"))
            }
        }
    } catch { fatalError("\(error)") }
    if let server = CommandLine.arguments.dropFirst(2).first.flatMap(URL.init(string:)) {
        NSApplication.shared.setActivationPolicy(.accessory)
        Task { await drawPages(server) }
        NSApplication.shared.run()
    }
}

/// The title bar and the page are drawn separately: a web view does not draw into its window's image.
@MainActor
func drawPages(_ server: URL) async {
    for (page, path, look) in [
        ("today", "/", NSAppearance.Name.aqua), ("today", "/", .darkAqua), ("trends", "/trends", .aqua),
    ] {
        let window = PagesWindow(server: server)
        window.setContentSize(NSSize(width: 1000, height: 700))
        window.appearance = NSAppearance(named: look)
        window.orderFrontRegardless()
        window.open(path)
        try? await Task.sleep(for: .seconds(4))  // the page's animations
        guard let frame = window.contentView?.superview,
            let bitmap = frame.bitmapImageRepForCachingDisplay(in: frame.bounds),
            let content = try? await window.web.takeSnapshot(configuration: nil)
        else { fatalError("could not draw \(page)") }
        frame.cacheDisplay(in: frame.bounds, to: bitmap)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        content.draw(in: window.web.convert(window.web.bounds, to: nil))
        NSGraphicsContext.restoreGraphicsState()
        let name = "window-\(page)-\(look == .aqua ? "light" : "dark").png"
        try? bitmap.representation(using: .png, properties: [:])?.write(to: out.appendingPathComponent(name))
        window.close()
    }
    exit(0)
}
