import Foundation
import ServiceManagement
import TetherCore
import UserNotifications

@MainActor
final class Notifications {
    private static let key = "notified"  // each kind of warning, and when it was last sent
    private var asking = false

    func send(_ warnings: [Warning]) {
        // Without a bundle, as with `swift run`, the notification centre ends the program.
        guard Bundle.main.bundleIdentifier != nil, !asking else { return }
        let sent = UserDefaults.standard.dictionary(forKey: Self.key) as? [String: Date] ?? [:]
        let due = dueNotifications(warnings, sent: sent, now: Date())
        guard !due.isEmpty else { return }
        asking = true
        Task {
            defer { asking = false }
            // macOS asks the person only the first time, so only once there is something to say.
            let centre = UNUserNotificationCenter.current()
            guard (try? await centre.requestAuthorization(options: [.alert, .sound])) == true else { return }
            var sent = sent
            for warning in due {
                let content = UNMutableNotificationContent()
                content.title = "Tether"
                content.body = warning.text()
                let request = UNNotificationRequest(
                    identifier: warning.kind, content: content, trigger: nil)
                if (try? await centre.add(request)) != nil { sent[warning.kind] = Date() }
            }
            UserDefaults.standard.set(sent, forKey: Self.key)
        }
    }
}

/// Open at login, from the first start of the installed app. Only once, so that switching it off in
/// System Settings lasts.
@MainActor
func openAtLogin() {
    let installed = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Applications/Tether.app").standardizedFileURL
    let key = "openAtLogin"
    guard Bundle.main.bundleURL.standardizedFileURL == installed,
        !UserDefaults.standard.bool(forKey: key)
    else { return }
    do {
        try SMAppService.mainApp.register()
        UserDefaults.standard.set(true, forKey: key)
    } catch { NSLog("Tether could not be set to open at login: %@", "\(error)") }
}

/// For `tether-mac uninstall`, which runs this before it deletes the app.
func removeTraces() {
    try? SMAppService.mainApp.unregister()
    if let name = Bundle.main.bundleIdentifier { UserDefaults.standard.removePersistentDomain(forName: name) }
}
