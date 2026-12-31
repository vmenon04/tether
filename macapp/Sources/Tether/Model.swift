import AppKit
import SwiftUI
import TetherCore
import TetherViews

/// What the dropdown shows, kept up to date, and the runs of the drain script.
@MainActor
final class Model: ObservableObject {
    @Published private(set) var screen = Screen()
    @Published private(set) var setup = Setup()
    let folder: Folder
    let backups: Backups
    let restores: Restores
    /// Shows the window that turns backups on.
    var openBackup: () -> Void = {}
    var openRestore: () -> Void = {}
    private var polling: Task<Void, Never>?
    private var watching: Task<Void, Never>?
    private var downSince: Date?
    private var schedule: Timer?
    private let notifications = Notifications()

    /// The script itself decides whether a drain is due.
    private static let runEvery: TimeInterval = 10 * 60
    private static let settleAfterWaking: TimeInterval = 20
    private static let looking = "Looking for the band"
    private var arriving: Task<Void, Never>?
    /// Whether somebody is looking at the setup, so that no notification is needed.
    var setupInView: () -> Bool = { false }
    private static let busy: Int32 = 75  // the script's exit code while another run has the band

    init(folder: Folder) {
        self.folder = folder
        backups = Backups(folder: folder)
        restores = Restores(folder: folder)
        restores.ended = { [weak self] in self?.refresh() }
        backups.changed = { [weak self] in self?.update() }
    }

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
        let drain = folder.drainState()
        screen.everRead = drain.lastSuccess != nil
        let progress = folder.drainProgress()
        screen.reading = progress?.text(now: now)
        if let progress { setup.follow(progress, now: now) }
        screen.warnings = Warning.all(
            drain: drain, today: today, serverDownSince: downSince,
            appVersion: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String,
            serverVersion: folder.install()?.version,
            backup: folder.backupFolder() == nil ? nil : folder.backupState(), now: now)
        backups.show(on: &screen, now: now)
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
                try? await Task.sleep(for: .seconds(self.setup.pairing == nil ? 2 : 0.4))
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
        backups.runIfDue()
    }

    func run(_ request: DrainRequest) {
        guard folder.install() != nil else { return }
        guard screen.reading == nil else {
            if request != .scheduled {
                setup.started(request)
                finished(request, "busy")
            }
            return
        }
        setup.started(request)
        let process = Process()
        process.executableURL = folder.python
        process.arguments = request.arguments
        process.currentDirectoryURL = folder.program
        let input = Pipe()
        process.standardInput = input
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        process.terminationHandler = { [weak self] process in
            let status = process.terminationStatus
            Task { @MainActor [weak self] in self?.ended(request, status) }
        }
        do { try process.run() } catch {
            if request != .scheduled { finished(request, "error") }
            return
        }
        try? input.fileHandleForWriting.write(contentsOf: Data(request.input.utf8))
        try? input.fileHandleForWriting.close()
        guard request != .scheduled else { return }
        screen.note = nil
        screen.reading = Self.looking
        if setup.reading != nil { notifications.ask() }
        // By then the script has written how far it is.
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.update() }
    }

    private func ended(_ request: DrainRequest, _ status: Int32) {
        if request != .scheduled {
            finished(request, status == Self.busy ? "busy" : folder.drainState().lastRequestCode)
        }
        update()
    }

    private func finished(_ request: DrainRequest, _ code: String?) {
        screen.note = note(on: code)
        setup.ended(request, code: code, now: Date())
        if setup.waiting { awaitNight() }
    }

    /// The server imports what was read within a minute or two.
    private func awaitNight() {
        arriving?.cancel()
        arriving = Task { [weak self, folder] in
            while let self, self.setup.waiting, !Task.isCancelled {
                let status = await Server(folder: folder).status()
                if case .ready(_, let today) = status {
                    self.setup.received(today, now: Date())
                } else {
                    self.setup.gaveUp(now: Date())
                }
                if !self.setup.waiting { break }
                try? await Task.sleep(for: .seconds(3))
            }
            guard let self, !Task.isCancelled else { return }
            self.refresh()
            if self.setup.today != nil, !self.setupInView() { self.notifications.firstNight() }
        }
    }

    // MARK: Setup

    /// From the start, unless something is running.
    func beginSetup() {
        guard !setup.running, !setup.waiting else { return }
        setup = Setup()
        setup.whoopApp = folder.whoopAppUsed() ?? false
    }

    func go(to step: Setup.Step) {
        guard !setup.running else { return }
        (setup.step, setup.problem) = (step, nil)
    }

    func setWhoopApp(_ used: Bool) {
        setup.whoopApp = used
        let process = Process()
        process.executableURL = folder.python
        process.arguments = ["-m", "tether.mac", "whoop-app", used ? "yes" : "no"]
        process.terminationHandler = { [weak self] _ in
            Task { @MainActor [weak self] in
                if let self { self.setup.whoopApp = self.folder.whoopAppUsed() ?? used }
            }
        }
        try? process.run()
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
        case .setUpBackup: openBackup()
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
