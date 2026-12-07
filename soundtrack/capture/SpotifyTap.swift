// spotify-tap: capture the Spotify app's audio with ScreenCaptureKit and stream it to stdout.
//
//   spotify-tap <seconds>
//
// Output: raw float32 little-endian mono PCM at 48 kHz, exactly <seconds> long, on stdout.
// Nothing is written to disk. Only Spotify's audio is captured (no other apps, no microphone).
// Exit codes: 0 ok, 2 Spotify not running, 3 timed out waiting for audio, 4 permission or setup error.
//
// Build:  swiftc -O -parse-as-library -o spotify-tap SpotifyTap.swift
// The first run asks for Screen & System Audio Recording permission for the app that runs it.

import CoreMedia
import Foundation
import ScreenCaptureKit

final class Tap: NSObject, SCStreamOutput, SCStreamDelegate {
    let total: Int
    var written = 0
    let out = FileHandle.standardOutput
    var finished: (() -> Void)?

    init(seconds: Double) { total = Int(seconds * 48_000) }

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, written < total, sb.isValid else { return }
        try? sb.withAudioBufferList { list, _ in
            guard let buf = list.first, let data = buf.mData else { return }   // mono: one buffer
            let frames = Int(buf.mDataByteSize) / MemoryLayout<Float32>.size
            let take = min(frames, total - written)
            if take > 0 {
                out.write(Data(bytes: data, count: take * MemoryLayout<Float32>.size))
                written += take
            }
        }
        if written >= total { finished?() }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        FileHandle.standardError.write("stream stopped: \(error.localizedDescription)\n".data(using: .utf8)!)
        exit(4)
    }
}

@main
struct Main {
    static func main() async {
        let args = CommandLine.arguments
        guard args.count == 2, let seconds = Double(args[1]), seconds > 0 else {
            FileHandle.standardError.write("usage: spotify-tap <seconds>\n".data(using: .utf8)!)
            exit(64)
        }
        let content: SCShareableContent
        do {
            content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        } catch {
            FileHandle.standardError.write("no capture permission: \(error.localizedDescription)\n".data(using: .utf8)!)
            exit(4)
        }
        guard let app = content.applications.first(where: { $0.bundleIdentifier == "com.spotify.client" }),
              let display = content.displays.first else {
            FileHandle.standardError.write("Spotify is not running\n".data(using: .utf8)!)
            exit(2)
        }
        let filter = SCContentFilter(display: display, including: [app], exceptingWindows: [])
        let cfg = SCStreamConfiguration()
        cfg.capturesAudio = true
        cfg.sampleRate = 48_000
        cfg.channelCount = 1
        cfg.excludesCurrentProcessAudio = true
        cfg.width = 2                      // video is required by the API; keep it tiny and slow
        cfg.height = 2
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1)

        let tap = Tap(seconds: seconds)
        let stream = SCStream(filter: filter, configuration: cfg, delegate: tap)
        let q = DispatchQueue(label: "tap.audio")
        do {
            try stream.addStreamOutput(tap, type: .audio, sampleHandlerQueue: q)
            try stream.addStreamOutput(tap, type: .screen, sampleHandlerQueue: DispatchQueue(label: "tap.video"))
            try await stream.startCapture()
        } catch {
            FileHandle.standardError.write("could not start capture: \(error.localizedDescription)\n".data(using: .utf8)!)
            exit(4)
        }
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            var resumed = false
            let lock = NSLock()
            let finish = {
                lock.lock(); defer { lock.unlock() }
                if !resumed { resumed = true; done.resume() }
            }
            tap.finished = finish
            DispatchQueue.global().asyncAfter(deadline: .now() + seconds + 15) {
                if tap.written < tap.total {
                    FileHandle.standardError.write("timed out: got \(tap.written) of \(tap.total) samples\n".data(using: .utf8)!)
                    exit(3)
                }
            }
        }
        try? await stream.stopCapture()
        exit(0)
    }
}
