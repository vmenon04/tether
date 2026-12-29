// swift-tools-version:5.10
import PackageDescription

let package = Package(
    name: "Tether",
    // The install needs macOS 15; the app itself also runs on 14, for development.
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "TetherCore"),  // reading and wording the numbers; no interface
        .target(name: "TetherViews", dependencies: ["TetherCore"]),
        .executableTarget(name: "Tether", dependencies: ["TetherCore", "TetherViews"]),
        // Draws the dropdown to image files, for looking at it. Not part of the app.
        .executableTarget(name: "Preview", dependencies: ["TetherCore", "TetherViews"]),
        .testTarget(name: "TetherCoreTests", dependencies: ["TetherCore"]),
    ]
)
