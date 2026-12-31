import AppKit
import SwiftUI
import TetherCore
import TetherViews
import UniformTypeIdentifiers

/// Finds a backup and runs `tether-mac restore`.
@MainActor
final class Restores: ObservableObject {
    @Published private(set) var restore = Restore()
    let folder: Folder
    var ended: () -> Void = {}
    private var mounted: NSObjectProtocol?
    private var running = false

    init(folder: Folder) { self.folder = folder }

    /// Looks only now, when somebody asked for it: macOS may ask whether Tether may see these places.
    func begin() {
        guard !running else { return }
        let list = try? String(contentsOf: folder.program.appendingPathComponent("src/tether/mac/words.txt"), encoding: .utf8)
        restore = Restore(list: WordList(list ?? ""))
        look()
        if mounted == nil {
            mounted = NSWorkspace.shared.notificationCenter.addObserver(
                forName: NSWorkspace.didMountNotification, object: nil, queue: .main
            ) { [weak self] _ in
                MainActor.assumeIsolated { if self?.restore.step == .choose { self?.look() } }
            }
        }
    }

    private func look() {
        let places = Backups.places()
        Task {
            let found = await Task.detached {
                places.flatMap { FoundBackup.find(in: $0.url, place: $0.name) }
            }.value
            guard restore.step == .looking || restore.step == .choose else { return }
            // Keep a folder the person picked when a disk is connected.
            let picked = restore.found.filter {
                !found.contains($0) && FileManager.default.fileExists(atPath: $0.url.path)
            }
            restore.received(found + picked)
        }
    }

    func pickFolder(in window: NSWindow) {
        let panel = NSOpenPanel()
        (panel.canChooseDirectories, panel.canChooseFiles) = (true, false)
        panel.message = "Choose the folder Tether Backup, or the one it is in."
        panel.prompt = "Choose"
        panel.beginSheetModal(for: window) { [weak self] answer in
            guard answer == .OK, let self, let url = panel.url else { return }
            let found = FoundBackup.find(in: url, place: FileManager.default.displayName(atPath: url.path))
            if found.isEmpty {
                self.restore.problem = "There is no Tether backup in that folder."
            } else {
                self.restore.received(found)
            }
        }
    }

    func pickCard(in window: NSWindow) {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, .image]
        panel.prompt = "Read"
        panel.beginSheetModal(for: window) { [weak self] answer in
            if answer == .OK, let url = panel.url { self?.card(url) }
        }
    }

    func card(_ file: URL) {
        if let text = RecoveryCard.read(file), restore.fill(text) { return }
        restore.problem = "This is not a recovery card. Type the words instead."
    }

    func choose(_ backup: FoundBackup) { restore.chosen = backup }
    func type(_ text: String, at index: Int) { restore.type(text, at: index) }
    func next(after index: Int) {
        // Return on the last word goes on, when all ten are there.
        if index == 9, restore.words != nil { start() } else { restore.next(after: index) }
    }
    func go(to step: Restore.Step) { (restore.step, restore.problem) = (step, nil) }

    func start() {
        guard !running, let backup = restore.chosen, let words = backup.hasWords ? "" : restore.words else { return }
        let process = Process(), output = Pipe(), input = Pipe()
        process.executableURL = folder.python
        process.arguments = ["-m", "tether.mac", "restore", backup.url.path, "--json"]
        process.currentDirectoryURL = folder.program
        process.standardOutput = output
        process.standardInput = input
        process.standardError = FileHandle.nullDevice
        restore.started()
        do { try process.run() } catch { return restore.ended() }
        running = true
        // The words go in as input: other programs could see them among the arguments.
        try? input.fileHandleForWriting.write(contentsOf: Data((words + "\n").utf8))
        try? input.fileHandleForWriting.close()
        let awake = ProcessInfo.processInfo.beginActivity(options: .idleSystemSleepDisabled, reason: "Restoring a backup")
        Task {
            do {
                for try await line in output.fileHandleForReading.bytes.lines { restore.read(Data(line.utf8)) }
            } catch {}
            restore.ended()
            running = false
            ProcessInfo.processInfo.endActivity(awake)
            if restore.step == .done { Backups.restored() }
            ended()
        }
    }
}

struct RestoreHost: View {
    @ObservedObject var restores: Restores
    let actions: RestoreActions
    var body: some View { RestoreView(restore: restores.restore, actions: actions) }
}

/// Closing it does not stop a restore.
@MainActor
final class RestoreWindow: NSWindow {
    init(restores: Restores, pair: @escaping () -> Void) {
        super.init(
            contentRect: NSRect(origin: .zero, size: SetupView.size),
            styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
        title = "Restore from a backup"
        isReleasedWhenClosed = false
        sharingType = .none  // the words are typed here
        let actions = RestoreActions(
            choose: { restores.choose($0) },
            type: { restores.type($0, at: $1) },
            next: { restores.next(after: $0) },
            card: { restores.card($0) },
            go: { restores.go(to: $0) },
            pickFolder: { [weak self] in if let self { restores.pickFolder(in: self) } },
            pickCard: { [weak self] in if let self { restores.pickCard(in: self) } },
            start: { restores.start() },
            pair: { [weak self] in
                self?.close()
                pair()
            },
            close: { [weak self] in self?.close() })
        let host = NSHostingController(rootView: RestoreHost(restores: restores, actions: actions))
        host.sizingOptions = .preferredContentSize
        contentViewController = host
        center()
    }

    func show() {
        NSApp.activate(ignoringOtherApps: true)
        makeKeyAndOrderFront(nil)
    }
}
