import AppKit
import SwiftUI
import TetherCore
import TetherViews

/// What the dropdown shows, kept up to date, and the runs of the drain script.
@MainActor
final class Model: ObservableObject {
    @Published private(set) var screen = Screen()
    let folder: Folder
    private var polling: Task<Void, Never>?
    private var watching: Task<Void, Never>?
    private var downSince: Date?
    private var schedule: Timer?
    private let notifications = Notifications()

    /// The script itself decides whether a drain is due.
    private static let runEvery: TimeInterval = 10 * 60
    private static let settleAfterWaking: TimeInterval = 20

    init(folder: Folder) { self.folder = folder }

    func start() {
        refresh()
        schedule = Timer.scheduledTimer(withTimeInterval: Self.runEvery, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.runScheduled() }
        }
        runScheduled()
    }

    func woke() {
        refresh()
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.settleAfterWaking) { self.runScheduled() }
    }

    /// Ask the server now, then again every few minutes. Called again, it starts over.
    func refresh() {
        polling?.cancel()
        polling = Task { [weak self, folder] in
            while !Task.isCancelled {
                let status = await Server(folder: folder).status()
                guard !Task.isCancelled else { return }
                self?.show(status)
                try? await Task.sleep(for: .seconds(delay(after: status)))
            }
        }
    }

    private func show(_ status: Status) {
        screen.status = status
        downSince = status == .down ? downSince ?? Date() : nil
        update()
    }

    /// Everything that comes from files on this Mac.
    private func update() {
        let now = Date()
        var today: Today?
        if case .ready(_, let data) = screen.status { today = data }
        screen.reading = folder.drainProgress()?.text(now: now)
        screen.warnings = Warning.all(
            drain: folder.drainState(), today: today, serverDownSince: downSince,
            appVersion: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String,
            serverVersion: folder.install()?.version, now: now)
        notifications.send(screen.warnings)
        if screen.reading != nil { watch() }
    }

    /// Follow a drain while one runs, whoever started it.
    private func watch() {
        guard watching == nil else { return }
        // A long drain should not end because the Mac fell asleep with nobody at it.
        let awake = ProcessInfo.processInfo.beginActivity(
            options: .idleSystemSleepDisabled, reason: "Reading the band")
        watching = Task { [weak self] in
            while let self, self.folder.drainProgress() != nil {
                self.update()
                try? await Task.sleep(for: .seconds(2))
            }
            ProcessInfo.processInfo.endActivity(awake)
            self?.watching = nil
            self?.refresh()
            self?.update()
        }
    }

    // MARK: Runs of the drain script

    private func runScheduled() {
        if folder.drainsAutomatically() { run(.scheduled) }
    }

    func run(_ request: DrainRequest) {
        guard folder.install() != nil, screen.reading == nil else { return }
        let process = Process()
        process.executableURL = folder.python
        process.arguments = request.arguments
        process.currentDirectoryURL = folder.program
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        process.terminationHandler = { [weak self] _ in
            Task { @MainActor [weak self] in self?.ended(request) }
        }
        do { try process.run() } catch {
            if request != .scheduled { screen.note = note(on: "error") }
            return
        }
        guard request != .scheduled else { return }
        screen.note = nil
        screen.reading = "Looking for the band"
        // By then the script has written how far it is.
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.update() }
    }

    private func ended(_ request: DrainRequest) {
        if request != .scheduled { screen.note = note(on: folder.drainState().lastRequestCode) }
        update()
    }

    /// The script then disconnects the band cleanly, which can take a few seconds.
    func stopReading() {
        if let progress = folder.drainProgress() { kill(progress.pid, SIGTERM) }
    }

    // MARK: Fixes

    func fix(_ fix: Warning.Fix) {
        switch fix {
        case .run(let request): run(request)
        case .openPrivacySettings:
            open("x-apple.systempreferences:com.apple.preference.security?Privacy_Bluetooth")
        case .openBluetoothSettings: open("x-apple.systempreferences:com.apple.BluetoothSettings")
        case .readMore:
            open("https://github.com/vmenon04/tether/blob/main/docs/history-authorization.md")
        case .restartServer:
            shell(#""$0" -m tether.mac stop; exec "$0" -m tether.mac start"#, folder.python.path)
            downSince = nil
            show(.loading)
            refresh()
        case .restartApp:
            shell(#"sleep 1; exec /usr/bin/open "$0""#, Bundle.main.bundlePath)
            NSApp.terminate(nil)
        }
    }

    private func open(_ address: String) {
        if let url = URL(string: address) { NSWorkspace.shared.open(url) }
    }

    private func shell(_ script: String, _ argument: String) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sh")
        process.arguments = ["-c", script, argument]
        try? process.run()
    }
}
