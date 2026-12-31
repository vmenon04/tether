import SwiftUI
import TetherCore

/// The parts that the app's step-by-step windows are made of.
@MainActor protocol Page {}

extension Page {
    func title(_ words: String) -> some View {
        Text(words).font(.system(size: 23, weight: .light)).multilineTextAlignment(.center)
            .accessibilityAddTraits(.isHeader)
    }

    func text(_ words: String) -> some View {
        Text(words).font(.system(size: 13)).lineSpacing(2).multilineTextAlignment(.center)
            .frame(maxWidth: 340).fixedSize(horizontal: false, vertical: true)
    }

    func soft(_ words: String) -> some View {
        Text(words).font(.system(size: 12)).lineSpacing(2).foregroundStyle(.secondary)
            .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
    }

    func caption(_ words: String) -> some View {
        Text(words.uppercased()).font(.system(size: 10)).tracking(1.8).foregroundStyle(.secondary)
    }

    func link(_ words: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(words).underline() }.buttonStyle(.plain).font(.system(size: 12))
    }

    func button(_ words: String, enabled: Bool = true, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(words).frame(minWidth: 130) }.buttonStyle(Pill()).disabled(!enabled)
            .keyboardShortcut(.defaultAction)
    }

    func choice(
        _ name: String, _ detail: String, icon: String? = nil, chosen: Bool, action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            HStack(alignment: icon == nil ? .firstTextBaseline : .center, spacing: icon == nil ? 12 : 14) {
                if let icon {
                    Image(systemName: icon).font(.system(size: 19, weight: .light)).frame(width: 28)
                } else {
                    mark(chosen)
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(name).font(.system(size: 14))
                    Text(detail).font(.system(size: 12)).foregroundStyle(.secondary).lineSpacing(1)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
                if icon != nil { mark(chosen) }
            }
            .padding(.horizontal, 14).padding(.vertical, 11)
            .background(
                RoundedRectangle(cornerRadius: 10, style: .continuous).fill(.primary.opacity(chosen ? 0.05 : 0)))
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .strokeBorder(.primary.opacity(chosen ? 0.45 : 0.13)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    private func mark(_ chosen: Bool) -> some View {
        Image(systemName: chosen ? "largecircle.fill.circle" : "circle")
            .font(.system(size: 14)).foregroundStyle(chosen ? .primary : .secondary)
    }

    func warning(_ words: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Circle().fill(Palette.warn).frame(width: 6, height: 6)
                .alignmentGuide(.firstTextBaseline) { $0[.bottom] + 2 }
            Text(words).font(.system(size: 13)).fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// Like the day and range buttons of the web pages.
private struct Pill: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 14))
            .padding(.horizontal, 20).padding(.vertical, 8)
            .foregroundStyle(Color(nsColor: .windowBackgroundColor))
            .background(Capsule().fill(.primary))
            .opacity(!enabled ? 0.3 : configuration.isPressed ? 0.7 : 1)
    }
}
