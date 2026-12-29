import AppKit

/// The mark of the web pages' icon (static/favicon.svg) as lines, in whatever colour the menu
/// bar needs.
public func menuBarIcon() -> NSImage {
    let image = NSImage(size: NSSize(width: 18, height: 18), flipped: true) { _ in
        func point(_ x: CGFloat, _ y: CGFloat) -> NSPoint { NSPoint(x: x / 64 * 18, y: y / 64 * 18) }
        let path = NSBezierPath()
        path.move(to: point(8, 22))
        // The icon's quadratic curve (control point 32, 10) as a cubic one.
        path.curve(to: point(56, 22), controlPoint1: point(24, 14), controlPoint2: point(40, 14))
        path.move(to: point(32, 17))
        path.line(to: point(32, 56))
        path.lineWidth = 1.9
        path.lineCapStyle = .round
        NSColor.black.setStroke()
        path.stroke()
        return true
    }
    image.isTemplate = true
    image.accessibilityDescription = "Tether"
    return image
}
