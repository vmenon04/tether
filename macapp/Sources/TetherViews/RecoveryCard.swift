import AppKit
import CoreImage.CIFilterBuiltins
import PDFKit
import SwiftUI
import TetherCore

struct WordGrid: View {
    let words: [String]
    let size: CGFloat

    var body: some View {
        HStack(alignment: .top, spacing: 34) {
            ForEach([0, 5], id: \.self) { first in
                VStack(alignment: .leading, spacing: size * 0.62) {
                    ForEach(first..<min(first + 5, words.count), id: \.self) { index in
                        HStack(spacing: 10) {
                            Text("\(index + 1)").font(.system(size: size * 0.68)).monospacedDigit()
                                .foregroundStyle(.secondary).frame(width: 16, alignment: .trailing)
                            Text(words[index]).font(.system(size: size, design: .rounded))
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
                .frame(width: 125, alignment: .leading)
            }
        }
    }
}

/// What a person keeps: the words, and what to do with them. Always black on white, for paper.
public struct RecoveryCard: View {
    let words: RecoveryWords
    public init(words: RecoveryWords) { self.words = words }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("TETHER RECOVERY CARD").font(.system(size: 10)).tracking(1.8).foregroundStyle(.secondary)
                .padding(.bottom, 20)
            HStack(spacing: 34) {
                WordGrid(words: words.list, size: 17)
                if let code = Self.code(words.text) {
                    Image(decorative: code, scale: 1).interpolation(.none).resizable().frame(width: 128, height: 128)
                }
            }
            .padding(.bottom, 24)
            Group {
                Text("To get your nights back, install Tether on a Mac and restore your backup with these words.")
                    .padding(.bottom, 6)
                Text("Anyone with this card and your backup folder can open your data. Don't keep the two together.")
            }
            .font(.system(size: 11.5)).lineSpacing(2).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
        }
        .padding(32)
        .frame(width: 520)
        .background(Color.white)
        .environment(\.colorScheme, .light)
    }

    static func code(_ text: String) -> CGImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        // Drawn large, so that it stays sharp when printed.
        guard let image = filter.outputImage?.transformed(by: .init(scaleX: 12, y: 12)) else { return nil }
        return CIContext().createCGImage(image, from: image.extent)
    }

    @MainActor public func pdf() -> Data? {
        let data = NSMutableData()
        ImageRenderer(content: self).render { size, draw in
            var box = CGRect(origin: .zero, size: size)
            guard let consumer = CGDataConsumer(data: data),
                let context = CGContext(consumer: consumer, mediaBox: &box, nil)
            else { return }
            context.beginPDFPage(nil)
            draw(context)
            context.endPDFPage()
            context.closePDF()
        }
        return data.length > 0 ? data as Data : nil
    }

    /// The words on a card: its PDF, or a picture or photo of it. Read from the square code.
    public static func read(_ file: URL) -> String? {
        let image: CIImage?
        if let page = PDFDocument(url: file)?.page(at: 0) {
            let size = page.bounds(for: .mediaBox).size, scale = 1600 / max(size.width, size.height, 1)
            let picture = page.thumbnail(of: CGSize(width: size.width * scale, height: size.height * scale), for: .mediaBox)
            image = picture.tiffRepresentation.flatMap { CIImage(data: $0) }
        } else {
            image = CIImage(contentsOf: file, options: [.applyOrientationProperty: true])
        }
        guard let image else { return nil }
        let reader = CIDetector(ofType: CIDetectorTypeQRCode, context: nil, options: [CIDetectorAccuracy: CIDetectorAccuracyHigh])
        return reader?.features(in: image).lazy.compactMap { ($0 as? CIQRCodeFeature)?.messageString }.first
    }
}
