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
    return .ready(Summary(today, lastDrain: nil, now: now))
}

MainActor.assumeIsolated {
    do {
        try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
        let states: [(String, Status)] = [
            ("today", try summary("today.json")),
            ("old", try summary("today_old.json", hoursLater: 60)),
            ("empty", try summary("today_empty.json")),
            ("down", .down),
        ]
        for (name, status) in states {
            for (scheme, colour) in [(ColorScheme.light, Color.white), (.dark, Color(white: 0.16))] {
                let view = Dropdown(status: status, actions: Actions())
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
