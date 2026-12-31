import SwiftUI
import TetherCore

public struct BackupActions {
    public enum Save: CaseIterable, Sendable { case pdf, airDrop, print, copy }
    let choose: (BackupSetup.Place) -> Void
    let pickFolder, turnOn, keepWithBackup, next, close, turnOff: () -> Void
    let go: (BackupSetup.Step) -> Void
    let showWords, showFolder, backUpNow: () -> Void
    let save: (Save) -> Void

    public init(
        choose: @escaping (BackupSetup.Place) -> Void = { _ in }, pickFolder: @escaping () -> Void = {},
        turnOn: @escaping () -> Void = {}, save: @escaping (Save) -> Void = { _ in },
        keepWithBackup: @escaping () -> Void = {}, next: @escaping () -> Void = {},
        close: @escaping () -> Void = {}, turnOff: @escaping () -> Void = {},
        go: @escaping (BackupSetup.Step) -> Void = { _ in }, showWords: @escaping () -> Void = {},
        showFolder: @escaping () -> Void = {}, backUpNow: @escaping () -> Void = {}
    ) {
        (self.go, self.showWords, self.showFolder, self.backUpNow) = (go, showWords, showFolder, backUpNow)
        (self.choose, self.pickFolder, self.turnOn, self.save) = (choose, pickFolder, turnOn, save)
        (self.keepWithBackup, self.next, self.close, self.turnOff) = (keepWithBackup, next, close, turnOff)
    }
}

/// Turning backups on, and later how they are doing.
public struct BackupView: View, Page {
    let setup: BackupSetup
    let actions: BackupActions
    @State private var keep = false
    @Environment(\.accessibilityReduceMotion) private var still

    public init(setup: BackupSetup, actions: BackupActions) { (self.setup, self.actions) = (setup, actions) }

    public var body: some View {
        ZStack {
            switch setup.step {
            case .place: place.transition(.opacity)
            case .words: words.transition(.opacity)
            case .unsaved: unsaved.transition(.opacity)
            case .done: done.transition(.opacity)
            case .overview: overview.transition(.opacity)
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

    private var words: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 0)
            title("Your recovery words")
            text("If you ever lose this Mac, these ten words bring your nights back. Keep them somewhere else too.")
                .padding(.top, 8)
            WordGrid(words: setup.words?.list ?? [], size: 16)
                .textSelection(.enabled)
                .padding(.vertical, 22).frame(maxWidth: .infinity)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.primary.opacity(0.04)))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.primary.opacity(0.1)))
                .padding(.top, 20)
            ZStack {
                Color.clear  // keeps the place, so that nothing moves
                if let problem = setup.problem {
                    warning(problem)
                } else if setup.saved {
                    HStack(spacing: 8) {
                        Image(systemName: "checkmark.circle.fill").foregroundStyle(Palette.colour(.good))
                        Text(setup.note).font(.system(size: 13)).fixedSize(horizontal: false, vertical: true)
                    }
                    .transition(.scale(scale: 0.8).combined(with: .opacity))
                }
            }
            .frame(height: 44)
            .animation(still ? nil : .spring(duration: 0.4), value: setup.saved)
            Spacer(minLength: 0)
            // The one thing to do here, and then the way on.
            if setup.saved {
                button(setup.again ? "Done" : "Continue") { setup.again ? actions.go(.overview) : actions.next() }
            } else if setup.airDrop {
                button("Send to my iPhone") { actions.save(.airDrop) }
            } else {
                button("Save as PDF") { actions.save(.pdf) }
            }
            HStack(spacing: 18) {
                if setup.saved, setup.airDrop { link("Send to my iPhone") { actions.save(.airDrop) } }
                if setup.saved || setup.airDrop { link("Save as PDF") { actions.save(.pdf) } }
                link("Print") { actions.save(.print) }
                link("Copy") { actions.save(.copy) }
            }
            .padding(.top, 14)
            link(setup.again ? "Back" : "Skip") { actions.go(setup.again ? .overview : .unsaved) }
                .foregroundStyle(.secondary).padding(.top, 16)
                .opacity(setup.saved ? 0 : 1).disabled(setup.saved)
        }
    }

    private var unsaved: some View {
        VStack(spacing: 0) {
            Spacer()
            title("Go on without saving them?")
            text("This Mac remembers the words. But if you lose the Mac, you need them from somewhere else.")
                .padding(.top, 8)
            VStack(spacing: 8) {
                choice("Remind me later", "Tether asks again in a week.", icon: "clock", chosen: !keep) { keep = false }
                choice(
                    "Keep them with the backup",
                    "Nothing to remember. But anyone who can open the backup folder can then read your nights.",
                    icon: "folder", chosen: keep
                ) { keep = true }
            }
            .padding(.top, 24)
            if let problem = setup.problem { warning(problem).padding(.top, 14) }
            Spacer()
            button("Continue") { keep ? actions.keepWithBackup() : actions.next() }
            link("Back") { actions.go(.words) }.foregroundStyle(.secondary).padding(.top, 14)
        }
    }

    // MARK: Later

    private var overview: some View {
        let state = setup.state, running = state.code == "running"
        let bad = !running && state.code != "done"
        return VStack(spacing: 0) {
            Spacer(minLength: 0)
            ring(state, size: 104)
            title(running ? "Backing up" : bad ? "Not backed up" : "Your nights are safe").padding(.top, 22)
            text(
                running && state.total > 0
                    ? "\(state.copied) of \(state.total)"
                    : state.lastSuccess.map { "Last backup \(ago($0, now: Date()))" } ?? "No backup was finished yet."
            )
            .padding(.top, 6)
            if bad, let problem = setup.problem { warning(problem).padding(.top, 12) }
            VStack(spacing: 0) {
                row("Where", setup.chosen?.name ?? "", "Show", actions.showFolder)
                Divider()
                row("Recordings", "\(state.copied)", nil) {}
                Divider()
                row(
                    "Recovery words", setup.keptWithBackup ? "With the backup" : setup.saved ? "Saved" : "Only on this Mac",
                    "Show", actions.showWords)
            }
            .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(.primary.opacity(0.13)))
            .padding(.top, 26)
            Spacer(minLength: 0)
            button("Back up now", enabled: !running, action: actions.backUpNow)
            link("Stop backing up", action: actions.turnOff).foregroundStyle(.secondary).padding(.top, 14)
        }
    }

    private func row(_ name: String, _ value: String, _ more: String?, _ action: @escaping () -> Void) -> some View {
        HStack(spacing: 10) {
            Text(name).foregroundStyle(.secondary)
            Spacer()
            Text(value).lineLimit(1).truncationMode(.middle)
            if let more { link(more, action: action) }
        }
        .font(.system(size: 13))
        .padding(.horizontal, 14).padding(.vertical, 11)
    }

    private func ring(_ state: BackupState, size: CGFloat) -> some View {
        let whole = state.code == "done", part = state.total > 0 ? Double(state.copied) / Double(state.total) : 0
        let bad = !["done", "running", nil].contains(state.code)
        return ZStack {
            Circle().stroke(.primary.opacity(0.09), lineWidth: 5)
            Circle().trim(from: 0, to: whole || bad ? 1 : part)
                .stroke(Palette.colour(bad ? .fair : .good), lineWidth: 5)
                .rotationEffect(.degrees(-90))
                .animation(still ? nil : .easeOut(duration: 0.6), value: state.copied)
            if whole {
                Image(systemName: "checkmark").font(.system(size: size * 0.3, weight: .light))
                    .foregroundStyle(Palette.colour(.good)).transition(.scale.combined(with: .opacity))
            } else if bad {
                Image(systemName: "exclamationmark").font(.system(size: size * 0.3, weight: .light))
                    .foregroundStyle(Palette.warn)
            } else if state.code == "running", state.total > 0 {
                Text("\(Int(part * 100))%").font(.system(size: size * 0.2, weight: .light)).monospacedDigit()
            }
        }
        .animation(still ? nil : .spring(duration: 0.5), value: whole)
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }

    private var done: some View {
        let state = setup.state, failed = !["running", "done", nil].contains(state.code)
        let whole = state.code == "done"
        return VStack(spacing: 0) {
            Spacer()
            ring(state, size: 132)
            title(whole ? "Your nights are safe" : failed ? "Not finished yet" : "Copying your nights").padding(.top, 28)
            text(progress(state, whole: whole, failed: failed)).padding(.top, 8)
            soft("Find your backup any time behind the Tether icon in the menu bar.").padding(.top, 24)
            Spacer()
            button("Finish", action: actions.close)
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

/// "just now", "2 hours ago".
public func ago(_ date: Date, now: Date) -> String {
    if now.timeIntervalSince(date) < 60 { return "just now" }
    let formatter = RelativeDateTimeFormatter()
    formatter.locale = Locale(identifier: "en_US")
    return formatter.localizedString(for: date, relativeTo: now)
}
