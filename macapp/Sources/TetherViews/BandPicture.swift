import SwiftUI

/// A wrist with the band on it, and what to do with it.
struct BandPicture: View {
    enum Showing: Equatable {
        case still
        /// A finger taps, then the light flashes blue, over and over.
        case tapping
        case connecting
        case paired
    }

    let showing: Showing
    /// Seconds into the animation, to draw one moment of it.
    var moment: Double?
    @Environment(\.accessibilityReduceMotion) private var still

    var body: some View {
        Group {
            if let moment {
                drawing(moment)
            } else if still || showing == .still || showing == .paired {
                drawing(2.75)  // the light is on
            } else {
                TimelineView(.animation) { drawing($0.date.timeIntervalSinceReferenceDate) }
            }
        }
        .frame(width: 340, height: 210)
        .accessibilityHidden(true)
    }

    static let blue = Color(red: 0.25, green: 0.55, blue: 1)
    static let loop = 4.0
    private static let taps = [0.25, 0.7, 1.15, 1.6]

    private func drawing(_ time: Double) -> some View {
        Canvas { context, size in
            let t = time.truncatingRemainder(dividingBy: Self.loop)
            let middle = CGPoint(x: size.width / 2, y: size.height - 72)
            func box(_ width: CGFloat, _ height: CGFloat, _ radius: CGFloat) -> Path {
                Path(
                    roundedRect: CGRect(
                        x: middle.x - width / 2, y: middle.y - height / 2, width: width, height: height),
                    cornerRadius: radius, style: .continuous)
            }
            // The arm fades out to both sides.
            let arm = Gradient(stops: (0...20).map { step in
                let x = Double(step) / 20
                return .init(color: .primary.opacity(0.11 * pow(sin(x * .pi), 1.5)), location: x)
            })
            context.fill(
                box(340, 92, 0),
                with: .linearGradient(
                    arm, startPoint: CGPoint(x: 0, y: 0), endPoint: CGPoint(x: size.width, y: 0)))
            let press = showing == .tapping ? Self.press(t) : 0
            // The strap, and the sensor on it.
            context.fill(box(58, 104, 10), with: .color(.primary.opacity(0.22)))
            context.fill(box(52, 60, 13), with: .color(Color(nsColor: .windowBackgroundColor)))
            context.fill(box(52, 60, 13), with: .color(.primary.opacity(0.82)))

            let light = brightness(t)
            let lamp = CGPoint(x: middle.x, y: middle.y + 19)
            let colour = showing == .paired ? Palette.colour(.good) : Self.blue
            if light > 0 {
                let glow = Path(ellipseIn: CGRect(x: lamp.x - 34, y: lamp.y - 34, width: 68, height: 68))
                context.fill(
                    glow,
                    with: .radialGradient(
                        Gradient(colors: [colour.opacity(0.55 * light), colour.opacity(0)]),
                        center: lamp, startRadius: 2, endRadius: 34))
            }
            let dot = Path(roundedRect: CGRect(x: lamp.x - 8, y: lamp.y - 2, width: 16, height: 4), cornerRadius: 2)
            context.fill(dot, with: .color(Color(nsColor: .windowBackgroundColor).opacity(0.25)))
            context.fill(dot, with: .color(colour.opacity(light)))

            if showing == .paired {
                var tick = Path()
                tick.move(to: CGPoint(x: middle.x - 9, y: middle.y - 7))
                tick.addLine(to: CGPoint(x: middle.x - 2, y: middle.y))
                tick.addLine(to: CGPoint(x: middle.x + 11, y: middle.y - 14))
                context.stroke(
                    tick, with: .color(Color(nsColor: .windowBackgroundColor)),
                    style: StrokeStyle(lineWidth: 2.5, lineCap: .round, lineJoin: .round))
            }
            if showing == .tapping {
                let touch = CGPoint(x: middle.x + 5, y: middle.y - 8)
                for start in Self.taps where t >= start && t < start + 0.45 {
                    let age = (t - start) / 0.45, radius = 9 + 24 * age
                    context.stroke(
                        Path(ellipseIn: CGRect(
                            x: touch.x - radius, y: touch.y - radius, width: radius * 2, height: radius * 2)),
                        with: .color(.secondary.opacity(0.7 * (1 - age))), lineWidth: 1.5)
                }
                // The finger comes from the upper right, and leaves once the light flashes.
                let away = min(max((t - 1.9) / 0.35, 0), 1) - min(max((t - 3.7) / 0.3, 0), 1)
                var finger = context
                let lift = 15 * (1 - press) + 26 * away
                finger.translateBy(x: touch.x + lift * 0.6, y: touch.y - lift)
                finger.rotate(by: .degrees(32))
                finger.opacity = 1 - 0.75 * away
                let shape = Path(
                    roundedRect: CGRect(x: -11, y: -92, width: 22, height: 96), cornerRadius: 11, style: .continuous)
                // Fades out towards the hand. The first layer hides the band under it.
                for colour in [Color(nsColor: .windowBackgroundColor), .primary.opacity(0.3)] {
                    finger.fill(
                        shape,
                        with: .linearGradient(
                            Gradient(colors: [colour.opacity(0), colour]),
                            startPoint: CGPoint(x: 0, y: -88), endPoint: CGPoint(x: 0, y: -25)))
                }
                let nail = Path(roundedRect: CGRect(x: -6, y: -13, width: 12, height: 12), cornerRadius: 5)
                finger.fill(nail, with: .color(Color(nsColor: .windowBackgroundColor).opacity(0.45)))
            }
        }
    }

    /// 1 while the finger touches the band.
    private static func press(_ t: Double) -> Double {
        taps.map { max(0, 1 - abs(t - $0) / 0.2) }.max() ?? 0
    }

    private func brightness(_ t: Double) -> Double {
        switch showing {
        case .still: 0
        case .tapping: t < 2.1 || t > 3.7 ? 0 : 0.5 - 0.5 * cos((t - 2.1) / 0.4 * 2 * .pi)
        case .connecting: 0.65 + 0.35 * sin(t / Self.loop * 4 * .pi)
        case .paired: 1
        }
    }
}
