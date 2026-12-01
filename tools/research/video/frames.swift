import AVFoundation
import AppKit
let args = CommandLine.arguments
let url = URL(fileURLWithPath: args[1]); let out = args[2]
let asset = AVURLAsset(url: url)
let sem = DispatchSemaphore(value: 0)
var duration = 0.0
var size = CGSize.zero
Task {
    duration = (try? await asset.load(.duration).seconds) ?? 0
    if let t = try? await asset.loadTracks(withMediaType: .video).first { size = (try? await t.load(.naturalSize)) ?? .zero }
    sem.signal()
}
sem.wait()
print("duration", duration, "size", size)
let gen = AVAssetImageGenerator(asset: asset)
gen.appliesPreferredTrackTransform = true
gen.requestedTimeToleranceBefore = .zero; gen.requestedTimeToleranceAfter = .zero
var times: [Double] = stride(from: 0.0, to: duration, by: 1.0).map { $0 }
let mode = args.count > 3 ? args[3] : "coarse"
if mode != "coarse", let a = Double(args[3]), let b = Double(args[4]) { times = stride(from: a, to: min(b, duration), by: 0.1).map { $0 } }
for t in times {
    let ct = CMTime(seconds: t, preferredTimescale: 600)
    if let img = try? gen.copyCGImage(at: ct, actualTime: nil) {
        let rep = NSBitmapImageRep(cgImage: img)
        let data = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.9])!
        try? data.write(to: URL(fileURLWithPath: String(format: "%@/f_%06.1f.jpg", out, t)))
    }
}
print("frames", times.count)
