import SwiftUI
import TetherCore

public struct RestoreActions {
    let choose: (FoundBackup) -> Void
    let type: (String, Int) -> Void
    let next: (Int) -> Void
    let card: (URL) -> Void
    let go: (Restore.Step) -> Void
    let pickFolder, pickCard, start, pair, close: () -> Void

    public init(
        choose: @escaping (FoundBackup) -> Void = { _ in }, type: @escaping (String, Int) -> Void = { _, _ in },
        next: @escaping (Int) -> Void = { _ in }, card: @escaping (URL) -> Void = { _ in },
        go: @escaping (Restore.Step) -> Void = { _ in }, pickFolder: @escaping () -> Void = {},
        pickCard: @escaping () -> Void = {}, start: @escaping () -> Void = {},
        pair: @escaping () -> Void = {}, close: @escaping () -> Void = {}
    ) {
        (self.choose, self.type, self.next, self.card, self.go) = (choose, type, next, card, go)
        (self.pickFolder, self.pickCard, self.start, self.pair, self.close) = (pickFolder, pickCard, start, pair, close)
    }
}

/// Bringing the nights back on a new Mac.
public struct RestoreView: View, Page {
    let restore: Restore
    let actions: RestoreActions
    @State private var over = false
    @FocusState private var focus: Int?
    @Environment(\.accessibilityReduceMotion) private var still

    public init(restore: Restore, actions: RestoreActions) { (self.restore, self.actions) = (restore, actions) }

    public var body: some View {
        ZStack {
            switch restore.step {
            case .looking: looking.transition(.opacity)
            case .choose: choose.transition(.opacity)
            case .words: words.transition(.opacity)
            case .working: working.transition(.opacity)
            case .done: done.transition(.opacity)
            }
        }
        .animation(still ? nil : .easeInOut(duration: 0.35), value: restore.step)
        .padding(.horizontal, 44)
        .padding(.vertical, 24)
        .frame(width: SetupView.size.width, height: SetupView.size.height)
    }

    private var looking: some View {
        VStack(spacing: 18) {
            ProgressView().controlSize(.small)
            soft("Looking for your backup")
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var choose: some View {
        let none = restore.found.isEmpty
        return VStack(spacing: 0) {
            Spacer()
            title(none ? "Where is your backup?" : "Welcome back")
            text(
                none
                    ? "There is none in iCloud Drive or on a connected disk. Connect your backup disk, or choose the folder it is in."
                    : restore.found.count > 1 ? "Which backup should Tether bring back?" : "Here is your backup."
            )
            .padding(.top, 8)
            VStack(spacing: 8) {
                ForEach(restore.found.prefix(4)) { backup in
                    choice(
                        backup.place, backup.text, icon: backup.place == "iCloud Drive" ? "icloud" : "externaldrive",
                        chosen: backup == restore.chosen
                    ) { actions.choose(backup) }
                }
            }
            .padding(.top, none ? 0 : 24)
            if let problem = restore.problem { warning(problem).padding(.top, 14) }
            Spacer()
            if none {
                button("Choose the folder", action: actions.pickFolder)
            } else {
                button("Continue", enabled: restore.chosen != nil) {
                    if restore.chosen?.hasWords == true { actions.start() } else { actions.go(.words) }
                }
                link("Choose another folder", action: actions.pickFolder).padding(.top, 14)
            }
            link("Cancel", action: actions.close).foregroundStyle(.secondary).padding(.top, 14)
        }
    }

    private var words: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 0)
            title("Welcome back")
            if let backup = restore.chosen {
                soft("\(backup.place): \(backup.text)").padding(.top, 8)
            }
            VStack(spacing: 8) {
                Image(systemName: "doc.viewfinder").font(.system(size: 26, weight: .ultraLight))
                HStack(spacing: 4) {
                    Text("Drop your recovery card here, or").font(.system(size: 13))
                    link("choose it", action: actions.pickCard).font(.system(size: 13))
                }
            }
            .frame(maxWidth: .infinity).frame(height: 92)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.primary.opacity(over ? 0.07 : 0.0001)))
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .strokeBorder(.primary.opacity(over ? 0.6 : 0.25), style: StrokeStyle(lineWidth: 1, dash: [5, 4])))
            .animation(still ? nil : .easeOut(duration: 0.15), value: over)
            .padding(.top, 20)
            soft("or type the ten words").padding(.vertical, 14)
            HStack(spacing: 6) {
                ForEach([0, 5], id: \.self) { first in
                    VStack(spacing: 6) { ForEach(first..<first + 5, id: \.self) { field($0) } }
                }
            }
            ZStack {
                Color.clear
                if let problem = restore.problem { warning(problem) }
            }
            .frame(height: 44)
            Spacer(minLength: 0)
            button("Bring my nights back", enabled: restore.words != nil, action: actions.start)
            link("Back") { actions.go(.choose) }.foregroundStyle(.secondary).padding(.top, 14)
        }
        // The whole window takes the card: nobody has to aim.
        .contentShape(Rectangle())
        .dropDestination(for: URL.self) { files, _ in
            guard let file = files.first else { return false }
            actions.card(file)
            return true
        } isTargeted: { over = $0 }
        .onAppear { focus = restore.at }
        .onChange(of: restore.at) { _, at in focus = at }
    }

    private func field(_ index: Int) -> some View {
        let typed = restore.typed[index], known = restore.list.completion(of: typed)
        let wrong = !typed.isEmpty && focus != index && restore.list.completion(of: typed) == nil
        return HStack(spacing: 8) {
            Text("\(index + 1)").font(.system(size: 11)).monospacedDigit().foregroundStyle(.secondary)
                .frame(width: 14, alignment: .trailing)
            ZStack(alignment: .leading) {
                if let known, focus == index, known != typed {
                    // The rest of the word, which a space or Return accepts.
                    (Text(typed).foregroundColor(.clear) + Text(known.dropFirst(typed.count)).foregroundColor(.secondary))
                        .font(.system(size: 13, design: .rounded)).accessibilityHidden(true)
                }
                TextField("", text: Binding(get: { typed }, set: { if $0 != typed { actions.type($0, index) } }))
                    .textFieldStyle(.plain).font(.system(size: 13, design: .rounded))
                    .focused($focus, equals: index)
                    .autocorrectionDisabled()
                    .onSubmit { actions.next(index) }
                    .accessibilityLabel("Word \(index + 1)")
            }
            if known == typed, !typed.isEmpty {
                Image(systemName: "checkmark").font(.system(size: 9)).foregroundStyle(Palette.colour(.good))
            }
        }
        .padding(.horizontal, 9).frame(height: 27)
        .background(RoundedRectangle(cornerRadius: 6).fill(.primary.opacity(0.045)))
        .overlay(
            RoundedRectangle(cornerRadius: 6)
                .strokeBorder(wrong ? Palette.warn : .primary.opacity(focus == index ? 0.5 : 0.08)))
    }

    private var working: some View {
        let part = restore.total > 0 ? Double(restore.done) / Double(restore.total) : 0
        return VStack(spacing: 0) {
            Spacer()
            ZStack {
                Circle().stroke(.primary.opacity(0.09), lineWidth: 5)
                Circle().trim(from: 0, to: part).stroke(Palette.colour(.good), lineWidth: 5)
                    .rotationEffect(.degrees(-90))
                    .animation(still ? nil : .easeOut(duration: 0.4), value: restore.done)
                if restore.total > 0 {
                    Text("\(Int(part * 100))%").font(.system(size: 27, weight: .light)).monospacedDigit()
                }
            }
            .frame(width: 132, height: 132)
            .accessibilityHidden(true)
            title("Bringing your nights back").padding(.top, 28)
            text(
                restore.total == 0
                    ? "Getting ready."
                    : restore.done < restore.total ? "\(restore.done) of \(restore.total)" : "Almost done."
            )
            .padding(.top, 8)
            Spacer()
        }
    }

    private var done: some View {
        VStack(spacing: 0) {
            Spacer()
            ZStack {
                Circle().stroke(Palette.colour(.good), lineWidth: 5)
                Image(systemName: "checkmark").font(.system(size: 40, weight: .light)).foregroundStyle(Palette.colour(.good))
            }
            .frame(width: 132, height: 132)
            .accessibilityHidden(true)
            title("Your nights are back").padding(.top, 28)
            text("Tether is working them out again, newest first. New nights are backed up to the same place.")
                .padding(.top, 8)
            if restore.damaged > 0 {
                warning("\(restore.damaged) of \(restore.damaged + restore.added) recordings were damaged and left out.")
                    .padding(.top, 16)
            }
            Spacer()
            button("Pair my band", action: actions.pair)
            link("Later", action: actions.close).foregroundStyle(.secondary).padding(.top, 14)
        }
    }
}
