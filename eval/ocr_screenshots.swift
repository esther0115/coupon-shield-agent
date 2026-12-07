import Foundation
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count >= 3 else {
    fputs("Usage: swift ocr_screenshots.swift <input_dir> <output_jsonl>\n", stderr)
    exit(1)
}

let inputDir = args[1]
let outputPath = args[2]
let fm = FileManager.default

guard let items = try? fm.contentsOfDirectory(atPath: inputDir) else {
    fputs("Cannot list directory: \(inputDir)\n", stderr)
    exit(1)
}

let pngs = items.filter { $0.lowercased().hasSuffix(".png") || $0.lowercased().hasSuffix(".jpg") || $0.lowercased().hasSuffix(".jpeg") }.sorted()
var lines: [String] = []

for (idx, name) in pngs.enumerated() {
    let fullPath = (inputDir as NSString).appendingPathComponent(name)
    guard let nsImage = NSImage(contentsOfFile: fullPath),
          let cgImage = nsImage.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        continue
    }
    var recognized: [String] = []
    let request = VNRecognizeTextRequest { req, _ in
        if let obs = req.results as? [VNRecognizedTextObservation] {
            for o in obs {
                if let top = o.topCandidates(1).first {
                    recognized.append(top.string)
                }
            }
        }
    }
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.usesLanguageCorrection = true

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    try? handler.perform([request])

    let attrs = try? fm.attributesOfItem(atPath: fullPath)
    let mtime = (attrs?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0

    let obj: [String: Any] = [
        "file": name,
        "path": fullPath,
        "width": cgImage.width,
        "height": cgImage.height,
        "mtime": Int(mtime),
        "text": recognized.joined(separator: "\n")
    ]
    if let data = try? JSONSerialization.data(withJSONObject: obj, options: []),
       let jsonStr = String(data: data, encoding: .utf8) {
        lines.append(jsonStr)
    }
    if (idx + 1) % 30 == 0 || idx + 1 == pngs.count {
        print("OCR progress: \(idx + 1)/\(pngs.count)")
        fflush(stdout)
    }
}

let outData = lines.joined(separator: "\n").data(using: .utf8)!
try outData.write(to: URL(fileURLWithPath: outputPath))
print("DONE: wrote \(lines.count) records to \(outputPath)")
