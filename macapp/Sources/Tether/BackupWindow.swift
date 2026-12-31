import AppKit
import SwiftUI
import TetherCore
import TetherViews

struct BackupHost: View {
    @ObservedObject var backups: Backups
    let actions: BackupActions
    var body: some View { BackupView(setup: backups.setup, actions: actions) }
}

/// Turning backups on, and how they are doing. Closing it does not stop a backup.
@MainActor
final class BackupWindow: NSWindow {
    init(backups: Backups) {
        super.init(
            contentRect: NSRect(origin: .zero, size: SetupView.size),
            styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        title = "Backup"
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
            turnOff: { [weak self] in if let self { backups.turnOff(in: self) } },
            go: { backups.go(to: $0) },
            showWords: { Task { await backups.showWords() } },
            showFolder: { backups.showFolder() },
            backUpNow: { backups.backUpNow() })
        let host = NSHostingController(rootView: BackupHost(backups: backups, actions: actions))
        host.sizingOptions = .preferredContentSize
        contentViewController = host
        center()
    }

    func show() {
        NSApp.activate(ignoringOtherApps: true)
        makeKeyAndOrderFront(nil)
    }
}
