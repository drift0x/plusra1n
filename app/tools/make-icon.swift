// Draws the Plusra1n app icon (1024 px master) and writes an .iconset folder.
// Usage: swift tools/make-icon.swift <out.iconset>   (then: iconutil -c icns <out.iconset>)
// Design: macOS-style rounded square, deep navy→teal gradient, a glowing iPhone 6s outline
// (with its Home button) and an upward arrow on the screen, in the app's cyan accent.
import AppKit

let accent = NSColor(srgbRed: 0.24, green: 0.78, blue: 0.98, alpha: 1)

func drawIcon(size: CGFloat) -> NSImage {
    let image = NSImage(size: NSSize(width: size, height: size))
    image.lockFocus()
    guard let ctx = NSGraphicsContext.current?.cgContext else { fatalError("no context") }
    let s = size / 1024

    // Big Sur grid: 824 px body centred in 1024, corner radius ~185, soft drop shadow.
    let body = CGRect(x: 100 * s, y: 100 * s, width: 824 * s, height: 824 * s)
    let squircle = CGPath(roundedRect: body, cornerWidth: 185 * s, cornerHeight: 185 * s, transform: nil)
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -10 * s), blur: 28 * s,
                  color: NSColor.black.withAlphaComponent(0.45).cgColor)
    ctx.addPath(squircle)
    ctx.setFillColor(NSColor.black.cgColor)
    ctx.fillPath()
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(squircle)
    ctx.clip()
    let colors = [NSColor(srgbRed: 0.05, green: 0.08, blue: 0.16, alpha: 1).cgColor,
                  NSColor(srgbRed: 0.04, green: 0.22, blue: 0.30, alpha: 1).cgColor] as CFArray
    let gradient = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: colors, locations: [0, 1])!
    ctx.drawLinearGradient(gradient, start: CGPoint(x: body.minX, y: body.maxY),
                           end: CGPoint(x: body.maxX, y: body.minY), options: [])
    // Soft cyan glow behind the phone.
    let glow = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                          colors: [accent.withAlphaComponent(0.35).cgColor, accent.withAlphaComponent(0).cgColor] as CFArray,
                          locations: [0, 1])!
    ctx.drawRadialGradient(glow, startCenter: CGPoint(x: 512 * s, y: 540 * s), startRadius: 0,
                           endCenter: CGPoint(x: 512 * s, y: 540 * s), endRadius: 380 * s, options: [])
    // Subtle top highlight.
    let shine = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                           colors: [NSColor.white.withAlphaComponent(0.10).cgColor, NSColor.white.withAlphaComponent(0).cgColor] as CFArray,
                           locations: [0, 1])!
    ctx.drawLinearGradient(shine, start: CGPoint(x: 0, y: body.maxY), end: CGPoint(x: 0, y: body.midY), options: [])
    ctx.restoreGState()

    // iPhone 6s outline.
    let phone = CGRect(x: 352 * s, y: 196 * s, width: 320 * s, height: 632 * s)
    let phonePath = CGPath(roundedRect: phone, cornerWidth: 62 * s, cornerHeight: 62 * s, transform: nil)
    ctx.saveGState()
    ctx.setShadow(offset: .zero, blur: 36 * s, color: accent.withAlphaComponent(0.85).cgColor)
    ctx.addPath(phonePath)
    ctx.setStrokeColor(NSColor.white.cgColor)
    ctx.setLineWidth(22 * s)
    ctx.strokePath()
    ctx.restoreGState()

    // Screen.
    let screen = CGRect(x: 384 * s, y: 300 * s, width: 256 * s, height: 424 * s)
    ctx.saveGState()
    ctx.addPath(CGPath(roundedRect: screen, cornerWidth: 14 * s, cornerHeight: 14 * s, transform: nil))
    ctx.clip()
    let screenGradient = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                                    colors: [accent.withAlphaComponent(0.30).cgColor, accent.withAlphaComponent(0.08).cgColor] as CFArray,
                                    locations: [0, 1])!
    ctx.drawLinearGradient(screenGradient, start: CGPoint(x: 0, y: screen.maxY), end: CGPoint(x: 0, y: screen.minY), options: [])
    ctx.restoreGState()

    // Home button and earpiece.
    ctx.setStrokeColor(NSColor.white.withAlphaComponent(0.9).cgColor)
    ctx.setLineWidth(12 * s)
    ctx.strokeEllipse(in: CGRect(x: 482 * s, y: 222 * s, width: 60 * s, height: 60 * s))
    ctx.setFillColor(NSColor.white.withAlphaComponent(0.9).cgColor)
    ctx.addPath(CGPath(roundedRect: CGRect(x: 472 * s, y: 760 * s, width: 80 * s, height: 14 * s),
                       cornerWidth: 7 * s, cornerHeight: 7 * s, transform: nil))
    ctx.fillPath()

    // Upward arrow on the screen ("up" to a newer iOS).
    let arrow = CGMutablePath()
    arrow.move(to: CGPoint(x: 512 * s, y: 660 * s))          // tip
    arrow.addLine(to: CGPoint(x: 598 * s, y: 562 * s))
    arrow.addLine(to: CGPoint(x: 546 * s, y: 562 * s))
    arrow.addLine(to: CGPoint(x: 546 * s, y: 368 * s))
    arrow.addLine(to: CGPoint(x: 478 * s, y: 368 * s))
    arrow.addLine(to: CGPoint(x: 478 * s, y: 562 * s))
    arrow.addLine(to: CGPoint(x: 426 * s, y: 562 * s))
    arrow.closeSubpath()
    ctx.saveGState()
    ctx.setShadow(offset: .zero, blur: 24 * s, color: accent.cgColor)
    ctx.addPath(arrow)
    ctx.setFillColor(NSColor.white.cgColor)
    ctx.fillPath()
    ctx.restoreGState()

    image.unlockFocus()
    return image
}

func writePNG(_ image: NSImage, pixels: Int, to url: URL) {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                               bytesPerRow: 0, bitsPerPixel: 0)!
    rep.size = NSSize(width: pixels, height: pixels)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    image.draw(in: NSRect(x: 0, y: 0, width: pixels, height: pixels))
    NSGraphicsContext.restoreGraphicsState()
    try! rep.representation(using: .png, properties: [:])!.write(to: url)
}

let out = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon.iconset")
try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
let master = drawIcon(size: 1024)
for base in [16, 32, 128, 256, 512] {
    writePNG(master, pixels: base, to: out.appendingPathComponent("icon_\(base)x\(base).png"))
    writePNG(master, pixels: base * 2, to: out.appendingPathComponent("icon_\(base)x\(base)@2x.png"))
}
print("Wrote \(out.path)")
