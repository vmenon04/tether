// Draws the dropdown's states to PNG files:  swift run Preview <output folder>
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
}
