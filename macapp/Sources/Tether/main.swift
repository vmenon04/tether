import AppKit
import SwiftUI
import TetherCore
import TetherViews

@MainActor
final class Model: ObservableObject {
    @Published private(set) var status = Status.loading
    let folder: Folder
    private var polling: Task<Void, Never>?

    init(folder: Folder) { self.folder = folder }

    /// Ask now, then again every few minutes. Called again, it starts over.
    func refresh() {
        polling?.cancel()
        polling = Task { [weak self, folder] in
            while !Task.isCancelled {
                let status = await Server(folder: folder).status()
                guard !Task.isCancelled else { return }
                self?.status = status
                try? await Task.sleep(for: .seconds(delay(after: status)))
            }
        }
    }
}

struct DropdownHost: View {
    @ObservedObject var model: Model
    let actions: Actions
    var body: some View { Dropdown(status: model.status, actions: actions) }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let model: Model
    private let popover = NSPopover()
    private var item: NSStatusItem?
    private var pages: PagesWindow?

    init(folder: Folder) { model = Model(folder: folder) }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let actions = Actions(
            open: { [weak self] in self?.openPages() },
            dashboards: { [weak self] in self?.openDashboards() },
            retry: { [weak self] in self?.model.refresh() },
            quit: { NSApp.terminate(nil) })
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
        model.refresh()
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

    @objc private func woke() { model.refresh() }

    @objc private func toggle() {
        guard let button = item?.button else { return }
        if popover.isShown { return popover.performClose(nil) }
        model.refresh()
        NSApp.activate(ignoringOtherApps: true)
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
    }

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
        add("Edit", [("Copy", #selector(NSText.copy(_:)), "c"), ("Select All", #selector(NSText.selectAll(_:)), "a")])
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
let chosen = arguments.firstIndex(of: "--folder").flatMap { index in
    arguments.indices.contains(index + 1) ? Folder(URL(fileURLWithPath: arguments[index + 1])) : nil
}
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = MainActor.assumeIsolated { AppDelegate(folder: chosen ?? .standard) }
app.delegate = delegate
app.run()
