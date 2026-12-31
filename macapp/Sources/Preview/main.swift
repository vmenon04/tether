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
        add("down", .down) { $0.warnings = [.serverDown] }
        var setups: [(String, Setup, Int)] = []
        func add(_ name: String, weeks: Int = 0, _ change: (inout Setup) -> Void) {
            var setup = Setup()
            change(&setup)
            setups.append((name, setup, weeks))
        }
        add("setup-pair") { _ in }
        add("setup-whoop") {
            $0.whoopApp = true
            $0.ended(.clock, code: "out_of_range")
        }
        add("setup-read") { $0.step = .read }
        add("setup-older", weeks: 1) { $0.step = .read }
        add("setup-reading") {
            $0.step = .read
            $0.busy = "Reading the band, about 24 min left"
        }
        add("setup-done") { $0.step = .done }
        for (name, setup, weeks) in setups {
            // In a window: an image alone can't show the text field.
            for (look, scheme) in [(NSAppearance.Name.aqua, "light"), (.darkAqua, "dark")] {
                let host = NSHostingView(rootView: SetupView(setup: setup, actions: SetupActions(), weeks: weeks))
                let window = NSWindow(
                    contentRect: NSRect(origin: .zero, size: host.fittingSize), styleMask: [.titled, .closable],
                    backing: .buffered, defer: false)
                window.title = "Set up Tether"
                window.appearance = NSAppearance(named: look)
                window.contentView = host
                guard let frame = host.superview,
                    let bitmap = frame.bitmapImageRepForCachingDisplay(in: frame.bounds)
                else { fatalError("could not draw \(name)") }
                frame.layoutSubtreeIfNeeded()
                frame.cacheDisplay(in: frame.bounds, to: bitmap)
                try bitmap.representation(using: .png, properties: [:])?
                    .write(to: out.appendingPathComponent("\(name)-\(scheme).png"))
            }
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
