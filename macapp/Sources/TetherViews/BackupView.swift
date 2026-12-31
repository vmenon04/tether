import SwiftUI
import TetherCore

public struct BackupActions {
    public enum Save: CaseIterable, Sendable { case pdf, airDrop, print, copy }
    let choose: (BackupSetup.Place) -> Void
    let pickFolder, turnOn, keepWithBackup, next, close, turnOff: () -> Void
    let save: (Save) -> Void

    public init(
        choose: @escaping (BackupSetup.Place) -> Void = { _ in }, pickFolder: @escaping () -> Void = {},
        turnOn: @escaping () -> Void = {}, save: @escaping (Save) -> Void = { _ in },
        keepWithBackup: @escaping () -> Void = {}, next: @escaping () -> Void = {},
        close: @escaping () -> Void = {}, turnOff: @escaping () -> Void = {}
    ) {
        (self.choose, self.pickFolder, self.turnOn, self.save) = (choose, pickFolder, turnOn, save)
        (self.keepWithBackup, self.next, self.close, self.turnOff) = (keepWithBackup, next, close, turnOff)
    }
}

/// Turning backups on, and later looking at the words again.
public struct BackupView: View, Page {
    let setup: BackupSetup
    /// The words again, long after the setup.
    let again: Bool
    let actions: BackupActions
    @State private var asking: Bool
    @Environment(\.accessibilityReduceMotion) private var still

    public init(setup: BackupSetup, again: Bool = false, asking: Bool = false, actions: BackupActions) {
        (self.setup, self.again, self.actions) = (setup, again, actions)
        _asking = State(initialValue: asking)
    }

    public var body: some View {
        ZStack {
            switch setup.step {
            case .place: place.transition(.opacity)
            case .words: words.transition(.opacity)
            case .done: done.transition(.opacity)
            }
        }
        .animation(still ? nil : .easeInOut(duration: 0.35), value: setup.step)
        .padding(.horizontal, 44)
        .padding(.vertical, 24)
        .frame(width: SetupView.size.width, height: SetupView.size.height)
    }

    // MARK: Steps

    private var place: some View {
        VStack(spacing: 0) {
            Spacer()
            Image(systemName: "moon.stars").font(.system(size: 34, weight: .ultraLight)).padding(.bottom, 16)
                .accessibilityHidden(true)
            title("Keep your nights safe")
            text("The band forgets after about three weeks. Tether can keep a locked copy of everything, in case something happens to this Mac.")
                .padding(.top, 8)
            VStack(spacing: 8) {
                ForEach(setup.places) { place in
                    choice(place.name, detail(place), icon: icon(place.kind), chosen: place == setup.chosen) {
                        actions.choose(place)
                    }
                }
                if !setup.places.contains(where: { $0.kind == .folder }) {
                    choice("Another folder", "Dropbox, a server, anywhere.", icon: "folder", chosen: false, action: actions.pickFolder)
                } else {
                    link("Choose a different folder", action: actions.pickFolder).padding(.top, 4)
                }
            }
            .disabled(setup.working)
            .padding(.top, 24)
            if let problem = setup.problem { warning(problem).padding(.top, 12) }
            Spacer()
            button(setup.working ? "Getting ready…" : "Back up", enabled: !setup.working && setup.chosen != nil, action: actions.turnOn)
            link("Not now", action: actions.close).foregroundStyle(.secondary).padding(.top, 14)
        }
    }

    private func icon(_ kind: BackupSetup.Place.Kind) -> String {
        switch kind {
        case .iCloud: "icloud"
        case .disk: "externaldrive"
        case .folder: "folder"
        }
    }

    private func detail(_ place: BackupSetup.Place) -> String {
        if place.onlyHere { return "This folder is only on this Mac, and would be lost with it." }
        switch place.kind {
        case .iCloud: return "Nothing to plug in. About 2 GB a year."
        case .disk: return "Copies whenever it is connected."
        case .folder: return place.url.deletingLastPathComponent().path
        }
    }

    @ViewBuilder private var words: some View {
        if asking {
            VStack(spacing: 0) {
                Spacer()
                Image(systemName: "lock.open").font(.system(size: 34, weight: .ultraLight)).padding(.bottom, 16)
                    .accessibilityHidden(true)
                title("Keep the words with the backup?")
                text("Then you need nothing else to get your nights back. But anyone who can open the backup folder can then read your nights.")
                    .padding(.top, 8)
                if let problem = setup.problem { warning(problem).padding(.top, 14) }
                Spacer()
                button("Keep them there", action: actions.keepWithBackup)
                link("Back") { asking = false }.padding(.top, 14)
            }
        } else {
            VStack(spacing: 0) {
                Spacer(minLength: 0)
                title("Your recovery words")
                text("If you ever lose this Mac, these ten words bring your nights back on a new one.").padding(.top, 8)
                WordGrid(words: setup.words?.list ?? [], size: 16)
                    .textSelection(.enabled)
                    .padding(.vertical, 22).frame(maxWidth: .infinity)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.primary.opacity(0.04)))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.primary.opacity(0.1)))
                    .padding(.top, 20)
                HStack(spacing: 14) {
                    save("square.and.arrow.down", "Save PDF", .pdf)
                    save("airplayaudio", "AirDrop", .airDrop)
                    save("printer", "Print", .print)
                    save("doc.on.doc", "Copy", .copy)
                }
                .padding(.top, 18)
                if let problem = setup.problem {
                    warning(problem).padding(.top, 14)
                } else {
                    soft("Tether remembers them on this Mac, so you can see them again any time.").padding(.top, 16)
                }
                Spacer(minLength: 0)
                button("Done", action: again ? actions.close : actions.next)
                if again {
                    link("Stop backing up", action: actions.turnOff).foregroundStyle(.secondary).padding(.top, 14)
                } else {
                    link("I don't want to keep words") { asking = true }.foregroundStyle(.secondary).padding(.top, 14)
                }
            }
        }
    }

    private func save(_ icon: String, _ name: String, _ way: BackupActions.Save) -> some View {
        Button { actions.save(way) } label: {
            VStack(spacing: 6) {
                Image(systemName: icon).font(.system(size: 16, weight: .light)).frame(width: 40, height: 40)
                    .background(Circle().fill(.primary.opacity(0.06)))
                Text(name).font(.system(size: 11)).foregroundStyle(.secondary)
            }
            .frame(width: 62)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
    }

    private var done: some View {
        let state = setup.state, failed = !["running", "done", nil].contains(state.code)
        let whole = state.code == "done"
        return VStack(spacing: 0) {
            Spacer()
            ZStack {
                Circle().stroke(.primary.opacity(0.09), lineWidth: 5)
                Circle().trim(from: 0, to: whole ? 1 : state.total > 0 ? Double(state.copied) / Double(state.total) : 0)
                    .stroke(Palette.colour(.good), lineWidth: 5)
                    .rotationEffect(.degrees(-90))
                    .animation(still ? nil : .easeOut(duration: 0.6), value: state.copied)
                if whole {
                    Image(systemName: "checkmark").font(.system(size: 40, weight: .light))
                        .foregroundStyle(Palette.colour(.good)).transition(.scale.combined(with: .opacity))
                } else if state.total > 0, !failed {
                    Text("\(state.copied)").font(.system(size: 27, weight: .light)).monospacedDigit()
                }
            }
            .animation(still ? nil : .spring(duration: 0.5), value: whole)
            .frame(width: 132, height: 132)
            .accessibilityHidden(true)
            title(whole ? "Your nights are safe" : failed ? "Not finished yet" : "Copying your nights").padding(.top, 28)
            text(progress(state, whole: whole, failed: failed)).padding(.top, 8)
            if setup.saved || setup.keptWithBackup {
                HStack(spacing: 8) {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(Palette.colour(.good))
                    Text(setup.keptWithBackup ? "Recovery words are in the backup folder" : "Recovery words saved")
                        .font(.system(size: 13))
                }
                .padding(.top, 24)
            } else {
                soft("Your recovery words are behind the Tether icon in the menu bar.").padding(.top, 24)
            }
            Spacer()
            button("Done", action: actions.close)
        }
    }

    private func progress(_ state: BackupState, whole: Bool, failed: Bool) -> String {
        let place = setup.chosen?.name ?? "the backup folder"
        if whole {
            let count = state.copied == 1 ? "1 recording is" : "\(state.copied) recordings are"
            return "\(count) in \(place). New ones are added by themselves, each time the band is read."
        }
        if failed { return "The backup to \(place) stopped. Tether tries again by itself." }
        return state.total > 0 ? "\(state.copied) of \(state.total). You can close this window." : "This takes a moment. You can close this window."
    }
}
