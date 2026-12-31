import AppKit
import SwiftUI
import TetherCore
import TetherViews

struct BackupHost: View {
    @ObservedObject var backups: Backups
    let again: Bool
    let actions: BackupActions
    var body: some View { BackupView(setup: backups.setup, again: again, actions: actions) }
}

/// Turning backups on, or the recovery words again. Closing it does not stop a backup.
@MainActor
final class BackupWindow: NSWindow {
    init(backups: Backups, again: Bool) {
        super.init(
            contentRect: NSRect(origin: .zero, size: SetupView.size),
            styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        title = again ? "Recovery words" : "Back up Tether"
        isReleasedWhenClosed = false
        // The words don't show up in screen recordings and shared screens.
        sharingType = .none
        let actions = BackupActions(
            choose: { backups.choose($0) },
            pickFolder: { [weak self] in if let self { backups.pickFolder(in: self) } },
            turnOn: { backups.turnOn() },
            save: { [weak self] in if let self { backups.save($0, in: self) } },
            keepWithBackup: { backups.keepWithBackup() },
            next: { backups.next() },
            close: { [weak self] in self?.close() },
            turnOff: { [weak self] in if let self { backups.turnOff(in: self) } })
        let host = NSHostingController(rootView: BackupHost(backups: backups, again: again, actions: actions))
        host.sizingOptions = .preferredContentSize
        contentViewController = host
        center()
    }

    func show() {
        NSApp.activate(ignoringOtherApps: true)
        makeKeyAndOrderFront(nil)
    }
}
