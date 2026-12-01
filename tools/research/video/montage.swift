import AppKit
let args = CommandLine.arguments
let files = Array(args[2...]); let cols = 6; let w = 320.0, h = 180.0
let rows = (files.count + cols - 1) / cols
let img = NSImage(size: NSSize(width: Double(cols)*w, height: Double(rows)*(h+18)))
img.lockFocus()
NSColor.black.setFill(); NSRect(origin: .zero, size: img.size).fill()
for (i, f) in files.enumerated() {
    guard let im = NSImage(contentsOfFile: f) else { continue }
    let c = i % cols, r = rows - 1 - i / cols
    im.draw(in: NSRect(x: Double(c)*w, y: Double(r)*(h+18)+18, width: w, height: h))
    let label = (f as NSString).lastPathComponent
    (label as NSString).draw(at: NSPoint(x: Double(c)*w+4, y: Double(r)*(h+18)+2), withAttributes: [.foregroundColor: NSColor.yellow, .font: NSFont.systemFont(ofSize: 12)])
}
img.unlockFocus()
let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .jpeg, properties: [.compressionFactor: 0.8])!.write(to: URL(fileURLWithPath: args[1]))
