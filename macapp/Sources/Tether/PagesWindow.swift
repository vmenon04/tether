import AppKit
import TetherCore
@preconcurrency import WebKit

/// The server's own Today and Trends pages in a window. Any other link opens in the browser.
@MainActor
final class PagesWindow: NSWindow, WKNavigationDelegate {
    let server: URL
    private let web: WKWebView
    private let problem = NSStackView()

    init(server: URL) {
        self.server = server
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()  // health data: keep nothing on disk
        web = WKWebView(frame: .zero, configuration: configuration)
        super.init(
            contentRect: NSRect(x: 0, y: 0, width: 560, height: 820),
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
        setFrameAutosaveName("pages")
    }

    func show() {
        if !isVisible { reload() }  // the numbers may be hours old
        NSApp.activate(ignoringOtherApps: true)
        makeKeyAndOrderFront(nil)
    }

    @objc func reload() {
        web.load(URLRequest(url: web.url ?? server, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    private func failed(_ yes: Bool) {
        problem.isHidden = !yes
        web.isHidden = yes
    }

    func webView(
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

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) { failed(false) }

    func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        // -999: replaced by another load, not a failure.
        if (error as NSError).code != NSURLErrorCancelled { failed(true) }
    }

    func webViewWebContentProcessDidTerminate(_ web: WKWebView) { reload() }
}
