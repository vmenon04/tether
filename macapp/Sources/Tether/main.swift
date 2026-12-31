import AppKit
import SwiftUI
import TetherCore
import TetherViews

struct DropdownHost: View {
    @ObservedObject var model: Model
    let actions: Actions
    var body: some View { Dropdown(screen: model.screen, actions: actions) }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let model: Model
    private let popover = NSPopover()
    private var item: NSStatusItem?
    private var pages: PagesWindow?
    private var setup: SetupWindow?
    private var backup: BackupWindow?
    private var restore: RestoreWindow?

    init(folder: Folder) { model = Model(folder: folder) }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let actions = Actions(
            open: { [weak self] in self?.openPages() },
            retry: { [weak self] in self?.model.refresh() },
            more: { [weak self] in self?.showMore() },
            readBand: { [weak self] in self?.model.run(.now) },
            setUp: { [weak self] in self?.openSetup() },
            stopReading: { [weak self] in self?.model.stopReading() },
            backUp: { [weak self] in self?.openBackup() },
            noBackup: { [weak self] in self?.model.backups.decline() },
            fix: { [weak self] in self?.model.fix($0) })
        let host = NSHostingController(rootView: DropdownHost(model: model, actions: actions))
        host.sizingOptions = .preferredContentSize
        popover.contentViewController = host
        popover.behavior = .transient

        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = menuBarIcon()
        item.button?.toolTip = "Tether"
        item.button?.target = self
        item.button?.action = #selector(toggle)
        self.item = item

        NSWorkspace.shared.notificationCenter.addObserver(
            self, selector: #selector(woke), name: NSWorkspace.didWakeNotification, object: nil)
        NSApp.mainMenu = menu()
        model.openBackup = { [weak self] in self?.openBackup(instead: true) }
        model.openRestore = { [weak self] in self?.openRestore() }
        model.start()
        openAtLogin()
        let shown = "setupShown"
        if model.folder.install() != nil, model.folder.drainState().lastSuccess == nil,
            !UserDefaults.standard.bool(forKey: shown)
        {
            UserDefaults.standard.set(true, forKey: shown)
            openSetup()
        }
        if CommandLine.arguments.contains("--show") {
            // The menu bar places the icon a moment after launch.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.toggle() }
        }
    }

    /// Opening the app again, from Finder say, shows its window.
    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        openPages()
        return false
    }

    @objc private func woke() { model.woke() }

    /// A drain isn't left running without the app: it stops cleanly, and the band keeps the rest.
    func applicationWillTerminate(_ notification: Notification) { model.stopReading() }

    @objc private func toggle() {
        guard let button = item?.button else { return }
        if popover.isShown { return popover.performClose(nil) }
        model.refresh()
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
    }

    private func openSetup() {
        popover.performClose(nil)
        if setup?.isVisible != true { model.beginSetup() }
        let window = setup ?? SetupWindow(model: model) { [weak self] in self?.openPages() }
        setup = window
        window.show()
    }

    private func openBackup(instead: Bool = false) {
        popover.performClose(nil)
        model.backups.begin(instead: instead)
        backup?.close()
        backup = BackupWindow(backups: model.backups)
        backup?.show()
    }

    private func openRestore() {
        setup?.close()
        model.restores.begin()
        let window = restore ?? RestoreWindow(restores: model.restores) { [weak self] in
            self?.openSetup()
            self?.model.go(to: .pair)  // the question before it was answered in the backup
        }
        restore = window
        window.show()
    }

    /// What is needed now and then.
    private func showMore() {
        let menu = NSMenu()
        func add(_ title: String, _ action: Selector, _ key: String = "") {
            let item = menu.addItem(withTitle: title, action: action, keyEquivalent: key)
            item.target = self
        }
        add("Dashboards", #selector(chooseDashboards))
        menu.addItem(.separator())
        add("Backup…", #selector(chooseBackup))
        add("Set up the band again…", #selector(chooseSetup))
        menu.addItem(.separator())
        add("Quit Tether", #selector(chooseQuit), "q")
        menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
    }

    @objc private func chooseDashboards() { openDashboards() }
    @objc private func chooseBackup() { openBackup() }
    @objc private func chooseSetup() { openSetup() }
    @objc private func chooseQuit() { NSApp.terminate(nil) }

    private func openPages() {
        popover.performClose(nil)
        guard let server = model.folder.install()?.apiUrl else { return }
        if pages?.server != server {
            pages?.close()
            pages = PagesWindow(server: server)
        }
        pages?.show()
    }

    private func openDashboards() {
        popover.performClose(nil)
        if let url = model.folder.install()?.grafanaUrl { NSWorkspace.shared.open(url) }
    }

    /// Not visible for a menu-bar app, but it is what makes the usual shortcuts work.
    private func menu() -> NSMenu {
        let main = NSMenu()
        func add(_ title: String, _ entries: [(String, Selector, String)]) {
            let submenu = NSMenu(title: title), holder = NSMenuItem()
            for (name, action, key) in entries {
                submenu.addItem(withTitle: name, action: action, keyEquivalent: key)
            }
            holder.submenu = submenu
            main.addItem(holder)
        }
        add("Tether", [("Quit Tether", #selector(NSApplication.terminate(_:)), "q")])
        add("Edit", [("Copy", #selector(NSText.copy(_:)), "c"), ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a")])
        add("Window", [
            ("Close", #selector(NSWindow.performClose(_:)), "w"),
            ("Reload", #selector(PagesWindow.reload), "r"),
        ])
        return main
    }
}

// For development: `--folder <path>` reads another folder than the installed one, and `--show`
// opens the dropdown at launch.
let arguments = CommandLine.arguments
if arguments.contains("--remove-traces") {
    removeTraces()
    exit(0)
}
let chosen = arguments.firstIndex(of: "--folder").flatMap { index in
    arguments.indices.contains(index + 1) ? Folder(URL(fileURLWithPath: arguments[index + 1])) : nil
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = MainActor.assumeIsolated { AppDelegate(folder: chosen ?? .standard) }
app.delegate = delegate
app.run()
