import AppKit
import TetherCore
@preconcurrency import WebKit

/// The server's own Today and Trends pages in a window. Any other link opens in the browser.
@MainActor
public final class PagesWindow: NSWindow, WKNavigationDelegate, NSToolbarDelegate {
    public let server: URL
    public let web: WKWebView
    private static let paths = ["/", "/trends"]
    private let tabs = NSSegmentedControl(
        labels: ["Today", "Trends"], trackingMode: .selectOne, target: nil, action: nil)
    private var address: NSKeyValueObservation?
    private let problem = NSStackView()

    public init(server: URL) {
        self.server = server
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()  // health data: keep nothing on disk
        // The class turns on the wide layout in tether.css, where every vital has room.
        configuration.userContentController.addUserScript(
            WKUserScript(
                source: """
                    document.documentElement.classList.add("mac");
                    const unfold = () => document.querySelectorAll("details").forEach(d => d.open = true);
                    document.addEventListener("DOMContentLoaded", unfold);
                    document.addEventListener("htmx:afterSettle", unfold);
                    """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = WKWebView(frame: .zero, configuration: configuration)
        super.init(
            contentRect: NSRect(x: 0, y: 0, width: 1000, height: 700),
            styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered,
            defer: false)
        title = "Tether"
        isReleasedWhenClosed = false
        minSize = NSSize(width: 380, height: 420)
        web.navigationDelegate = self
        web.allowsBackForwardNavigationGestures = true

        let text = NSTextField(labelWithString: "Tether's server isn't answering.")
        text.textColor = .secondaryLabelColor
        problem.orientation = .vertical
        problem.addArrangedSubview(text)
        problem.addArrangedSubview(NSButton(title: "Try again", target: self, action: #selector(reload)))
        problem.isHidden = true

        let content = NSView()
        for view in [web, problem] {
            view.translatesAutoresizingMaskIntoConstraints = false
            content.addSubview(view)
        }
        NSLayoutConstraint.activate([
            web.topAnchor.constraint(equalTo: content.topAnchor),
            web.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            web.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            problem.centerXAnchor.constraint(equalTo: content.centerXAnchor),
            problem.centerYAnchor.constraint(equalTo: content.centerYAnchor),
        ])
        contentView = content
        center()
        setFrameAutosaveName("main")

        tabs.target = self
        tabs.action = #selector(switchPage)
        tabs.selectedSegment = 0
        titleVisibility = .hidden
        let toolbar = NSToolbar(identifier: "pages")
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        toolbar.centeredItemIdentifiers = [Self.tabsItem]
        self.toolbar = toolbar
        toolbarStyle = .unified
        // The pages change their address without a full load, so watch it instead.
        address = web.observe(\.url) { [weak self] web, _ in
            MainActor.assumeIsolated {
                guard let path = web.url?.path else { return }
                self?.tabs.selectedSegment = Self.paths.firstIndex(of: path) ?? -1
            }
        }
    }

    private static let tabsItem = NSToolbarItem.Identifier("tabs")

    public func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        [.flexibleSpace, Self.tabsItem, .flexibleSpace]
    }

    public func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        toolbarDefaultItemIdentifiers(toolbar)
    }

    public func toolbar(
        _ toolbar: NSToolbar, itemForItemIdentifier identifier: NSToolbarItem.Identifier,
        willBeInsertedIntoToolbar: Bool
    ) -> NSToolbarItem? {
        guard identifier == Self.tabsItem else { return nil }
        let item = NSToolbarItem(itemIdentifier: identifier)
        item.label = "Page"
        item.view = tabs
        return item
    }

    @objc private func switchPage() { open(Self.paths[tabs.selectedSegment]) }

    public func open(_ path: String) {
        web.load(URLRequest(url: server.appendingPathComponent(path)))
    }

    public func show() {
        if !isVisible { reload() }  // the numbers may be hours old
        NSApp.activate(ignoringOtherApps: true)
        makeKeyAndOrderFront(nil)
    }

    @objc public func reload() {
        web.load(URLRequest(url: web.url ?? server, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    private func failed(_ yes: Bool) {
        problem.isHidden = !yes
        web.isHidden = yes
    }

    public func webView(
        _ web: WKWebView, decidePolicyFor action: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = action.request.url, !staysInWindow(url, server: server) else {
            return decisionHandler(.allow)
        }
        if action.navigationType == .linkActivated, ["http", "https"].contains(url.scheme) {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }

    public func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) { failed(false) }

    public func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        // -999: replaced by another load, not a failure.
        if (error as NSError).code != NSURLErrorCancelled { failed(true) }
    }

    public func webViewWebContentProcessDidTerminate(_ web: WKWebView) { reload() }
}
