import AppKit
import SwiftUI
import TetherCore
import TetherViews

struct SetupHost: View {
    @ObservedObject var model: Model
    let actions: SetupActions
    var body: some View { SetupView(setup: model.setup, actions: actions) }
}

/// The first-run setup. Closing it does not stop a drain.
@MainActor
final class SetupWindow: NSWindow {
    init(model: Model, openPages: @escaping () -> Void) {
        super.init(
            contentRect: NSRect(origin: .zero, size: SetupView.size),
            styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        title = "Set up Tether"
        isReleasedWhenClosed = false
        let actions = SetupActions(
            request: { [weak model] in model?.run($0) },
            whoopApp: { [weak model] in model?.setWhoopApp($0) },
            go: { [weak model] in model?.go(to: $0) },
            stop: { [weak model] in model?.stopReading() },
            finish: { [weak self] in
                self?.close()
                openPages()
            },
            privacy: { NSWorkspace.shared.open(URL(string: "https://docs.vasumenon.com/tether/privacy/")!) },
            backUp: { [weak model] in model?.openBackup() },
            restore: { [weak model] in model?.openRestore() },
            fix: { [weak model] in model?.fix($0) })
        let host = NSHostingController(rootView: SetupHost(model: model, actions: actions))
        host.sizingOptions = .preferredContentSize
        contentViewController = host
        center()
        model.setupInView = { [weak self] in self?.isVisible == true && NSApp.isActive }
    }

    func show() {
        NSApp.activate(ignoringOtherApps: true)
        makeKeyAndOrderFront(nil)
    }
}
