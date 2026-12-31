import AppKit
import LocalAuthentication
import PDFKit
import TetherCore
import TetherViews
import UniformTypeIdentifiers

/// Runs `tether-mac backup`, and what the backup windows need.
@MainActor
final class Backups: NSObject, ObservableObject {
    @Published private(set) var setup = BackupSetup()
    let folder: Folder
    var changed: () -> Void = {}
    private var process: Process?
    private var watching: Timer?

    private static let turnedOn = "backupTurnedOn", saved = "recoveryWordsSaved"

    init(folder: Folder) {
        self.folder = folder
        super.init()
        // A backup disk that was just connected.
        NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didMountNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { if self?.folder.backupState().code != "done" { self?.run() } }
        }
    }

    // MARK: Making backups

    func runIfDue() {
        if folder.backupState().due(lastDrain: folder.drainState().lastSuccess, now: Date()) { run() }
    }

    private func run() {
        guard process == nil, folder.backupFolder() != nil else { return }
        process = start(["backup"]) { [weak self] _, _ in
            self?.process = nil
            self?.changed()
        }
    }

    /// `tether-mac` with these arguments. `ended` gets its exit code and what it printed.
    @discardableResult
    private func start(
        _ arguments: [String], input: String = "", ended: @escaping @MainActor (Int32, Data) -> Void
    ) -> Process? {
        let process = Process(), output = Pipe(), typed = Pipe()
        process.executableURL = folder.python
        process.arguments = ["-m", "tether.mac"] + arguments
        process.currentDirectoryURL = folder.program
        process.standardInput = typed
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch {
            ended(1, Data())
            return nil
        }
        try? typed.fileHandleForWriting.write(contentsOf: Data(input.utf8))
        try? typed.fileHandleForWriting.close()
        Task.detached {
            let printed = output.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            let code = process.terminationStatus
            await ended(code, printed)
        }
        return process
    }

    // MARK: What the dropdown says

    func show(on screen: inout Screen, now: Date) {
        guard folder.install() != nil else { return }
        guard let place = folder.backupFolder() else {
            screen.backup = .off
            screen.remindWords = false
            return
        }
        let state = folder.backupState()
        if process != nil, state.total > state.copied {
            screen.backup = .on("Backing up, \(state.copied) of \(state.total)")
        } else if let last = state.lastSuccess {
            let formatter = RelativeDateTimeFormatter()
            formatter.locale = Locale(identifier: "en_US")
            let recent = now.timeIntervalSince(last) < 60
            screen.backup = .on("Backed up \(recent ? "just now" : formatter.localizedString(for: last, relativeTo: now))")
        } else {
            screen.backup = .on("Not backed up yet")
        }
        let defaults = UserDefaults.standard
        let inFolder = FileManager.default.fileExists(atPath: place.appendingPathComponent("recovery-words.txt").path)
        screen.remindWords =
            (defaults.object(forKey: Self.turnedOn) as? Date).map {
                RecoveryWords.remind(turnedOn: $0, saved: defaults.bool(forKey: Self.saved) || inFolder, now: now)
            } ?? false
    }

    // MARK: Turning them on

    func begin() { if !setup.working { setup = BackupSetup(places: Self.places()) } }

    private static func places() -> [BackupSetup.Place] {
        var found: [BackupSetup.Place] = []
        let files = FileManager.default
        let cloud = files.homeDirectoryForCurrentUser.appendingPathComponent("Library/Mobile Documents/com~apple~CloudDocs")
        if files.fileExists(atPath: cloud.path) { found.append(.init(.iCloud, cloud)) }
        let keys: Set<URLResourceKey> = [.volumeIsInternalKey, .volumeIsLocalKey, .volumeIsReadOnlyKey]
        let volumes = files.mountedVolumeURLs(includingResourceValuesForKeys: Array(keys), options: .skipHiddenVolumes)
        for url in volumes ?? [] {
            guard let about = try? url.resourceValues(forKeys: keys), about.volumeIsInternal != true,
                about.volumeIsLocal == true, about.volumeIsReadOnly == false, url.path != "/"
            else { continue }
            found.append(.init(.disk, url))
        }
        return Array(found.prefix(3))
    }

    /// Whether what is in the folder exists only on this Mac.
    private static func onlyHere(_ url: URL) -> Bool {
        let synced = ["/Library/Mobile Documents/", "/Library/CloudStorage/", "/Dropbox"]
        guard !synced.contains(where: { url.path.contains($0) }) else { return false }
        return (try? url.resourceValues(forKeys: [.volumeIsInternalKey]))?.volumeIsInternal == true
    }

    func choose(_ place: BackupSetup.Place) { setup.chosen = place }

    func pickFolder(in window: NSWindow) {
        let panel = NSOpenPanel()
        (panel.canChooseDirectories, panel.canChooseFiles, panel.canCreateDirectories) = (true, false, true)
        panel.prompt = "Choose"
        panel.beginSheetModal(for: window) { [weak self] answer in
            if answer == .OK, let url = panel.url { self?.setup.add(.init(.folder, url, onlyHere: Self.onlyHere(url))) }
        }
    }

    func turnOn() {
        guard let place = setup.chosen, !setup.working else { return }
        setup.started()
        start(["backup", "on", place.url.path, "--json"]) { [weak self] _, printed in
            guard let self else { return }
            self.setup.answered(printed)
            guard let words = self.setup.words, let made = self.folder.backupFolder() else { return }
            UserDefaults.standard.set(Date(), forKey: Self.turnedOn)
            UserDefaults.standard.set(false, forKey: Self.saved)
            if !Keychain.save(words, for: made.lastPathComponent) {
                self.setup.problem = "This Mac could not remember them. Save them now, or the backup can't be opened."
            }
            self.run()  // while the person looks at the words
            self.changed()
        }
    }

    func keepWithBackup() {
        guard let words = setup.words else { return }
        start(["backup", "keep-words"], input: words.text + "\n") { [weak self] code, _ in
            guard let self else { return }
            if code == 0 {
                (self.setup.keptWithBackup, self.setup.problem) = (true, nil)
                self.next()
            } else {
                self.setup.problem = "The words could not be written to the backup folder."
            }
        }
    }

    func next() {
        setup.step = .done
        setup.state = folder.backupState()
        watching?.invalidate()
        watching = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self, self.setup.step == .done else { return timer.invalidate() }
                self.setup.state = self.folder.backupState()
                if self.process == nil { timer.invalidate() }
            }
        }
    }

    func turnOff(in window: NSWindow) {
        let alert = NSAlert()
        alert.messageText = "Stop backing up?"
        alert.informativeText = "The backups made so far stay where they are, and your recovery words still open them."
        alert.addButton(withTitle: "Stop backing up")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { [weak self, weak window] answer in
            guard answer == .alertFirstButtonReturn else { return }
            self?.start(["backup", "off"]) { _, _ in
                self?.changed()
                window?.close()
            }
        }
    }

    // MARK: The words

    /// Asks for Touch ID or the Mac's password, then has the words in `setup`.
    func unlock() async -> Bool {
        guard let place = folder.backupFolder() else { return false }
        let context = LAContext()
        guard (try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: "show your recovery words")) == true
        else { return false }
        setup = BackupSetup()
        setup.step = .words
        setup.words = Keychain.words(for: place.lastPathComponent)
        if setup.words == nil {
            setup.problem = "The words of this backup are not on this Mac. To get new ones, stop backing up and turn it on again."
        }
        return true
    }

    func save(_ way: BackupActions.Save, in window: NSWindow) {
        guard let words = setup.words else { return }
        if way == .copy {
            // Marked so that clipboard managers don't keep it.
            let item = NSPasteboardItem()
            item.setString(words.spoken, forType: .string)
            item.setString("", forType: .init("org.nspasteboard.ConcealedType"))
            NSPasteboard.general.clearContents()
            NSPasteboard.general.writeObjects([item])
            return didSave()
        }
        guard let pdf = RecoveryCard(words: words).pdf() else {
            setup.problem = "The card could not be made. Copy the words instead."
            return
        }
        switch way {
        case .pdf:
            let panel = NSSavePanel()
            panel.nameFieldStringValue = "Tether recovery card.pdf"
            panel.allowedContentTypes = [.pdf]
            panel.beginSheetModal(for: window) { [weak self] answer in
                guard answer == .OK, let url = panel.url else { return }
                do {
                    try pdf.write(to: url, options: .atomic)
                    self?.didSave()
                } catch { self?.setup.problem = "The card could not be saved there." }
            }
        case .print:
            guard let document = PDFDocument(data: pdf),
                let print = document.printOperation(for: .shared, scalingMode: .pageScaleNone, autoRotate: true)
            else { return }
            print.runModal(for: window, delegate: self, didRun: #selector(printed), contextInfo: nil)
        case .airDrop: airDrop(pdf)
        case .copy: break
        }
    }

    @objc private func printed(_ operation: NSPrintOperation, success: Bool, context: UnsafeMutableRawPointer?) {
        if success { didSave() }
    }

    private func didSave() {
        setup.saved = true
        UserDefaults.standard.set(true, forKey: Self.saved)
        changed()
    }

    private var sharing: Sharing?

    private func airDrop(_ pdf: Data) {
        let own = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let file = own.appendingPathComponent("Tether recovery card.pdf")
        guard let service = NSSharingService(named: .sendViaAirDrop),
            (try? FileManager.default.createDirectory(at: own, withIntermediateDirectories: true)) != nil,
            (try? pdf.write(to: file)) != nil, service.canPerform(withItems: [file])
        else {
            try? FileManager.default.removeItem(at: own)
            setup.problem = "AirDrop isn't available on this Mac right now."
            return
        }
        sharing = Sharing { [weak self] sent in
            try? FileManager.default.removeItem(at: own)
            if sent { self?.didSave() }
            self?.sharing = nil
        }
        service.delegate = sharing
        service.perform(withItems: [file])
    }
}

private final class Sharing: NSObject, NSSharingServiceDelegate {
    private let ended: @MainActor (Bool) -> Void
    init(_ ended: @escaping @MainActor (Bool) -> Void) { self.ended = ended }
    func sharingService(_ service: NSSharingService, didShareItems items: [Any]) {
        MainActor.assumeIsolated { ended(true) }
    }
    func sharingService(_ service: NSSharingService, didFailToShareItems items: [Any], error: any Error) {
        MainActor.assumeIsolated { ended(false) }
    }
}
