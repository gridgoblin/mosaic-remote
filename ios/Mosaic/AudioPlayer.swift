import AVFoundation
import CoreMedia
import Foundation
import MosaicKit

/// The enlarged tile's sound: AAC-LC frames played by AVSampleBufferAudioRenderer, on a
/// synchronizer whose clock is the stream's (the frames' pts). When the sound jumps (a
/// seek, a pause, another part), the clock is set again from the next frame.
final class AudioPlayer {
    private let renderer = AVSampleBufferAudioRenderer()
    private let synchronizer = AVSampleBufferRenderSynchronizer()
    private var format: CMAudioFormatDescription?
    private var config = Data()
    private var running = false
    private let lead = CMTime(value: 80, timescale: 1000)  // a little sound ready before it plays

    init() {
        synchronizer.addRenderer(renderer)
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .moviePlayback)
    }

    /// The sound's format, from the state's `audio`.
    func configure(_ info: AudioInfo?) {
        guard let info, info.codec == "aac" else {
            format = nil
            return
        }
        let cookie = info.configBytes
        guard cookie != config || format == nil else { return }
        config = cookie
        var asbd = AudioStreamBasicDescription(
            mSampleRate: Float64(info.rate ?? 48000), mFormatID: kAudioFormatMPEG4AAC,
            mFormatFlags: 0, mBytesPerPacket: 0, mFramesPerPacket: 1024, mBytesPerFrame: 0,
            mChannelsPerFrame: UInt32(info.channels ?? 2), mBitsPerChannel: 0, mReserved: 0)
        var description: CMAudioFormatDescription?
        let status = cookie.withUnsafeBytes { raw in
            CMAudioFormatDescriptionCreate(
                allocator: kCFAllocatorDefault, asbd: &asbd, layoutSize: 0, layout: nil,
                magicCookieSize: cookie.count, magicCookie: raw.baseAddress, extensions: nil,
                formatDescriptionOut: &description)
        }
        format = status == noErr ? description : nil
    }

    func setVolume(_ volume: Int, muted: Bool) {
        renderer.volume = muted ? 0 : Float(max(0, min(volume, 100))) / 100
    }

    func enqueue(_ frame: AudioFrame) {
        guard let format, !frame.data.isEmpty else { return }
        let pts = CMTime(value: frame.pts, timescale: 1_000_000)
        let now = synchronizer.currentTime()
        let late = CMTimeSubtract(now, CMTime(value: 50, timescale: 1000))
        let far = CMTimeAdd(now, CMTime(value: 1, timescale: 1))
        if !running || CMTimeCompare(pts, late) < 0 || CMTimeCompare(pts, far) > 0 {
            start(at: pts)
        }
        guard let sample = sampleBuffer(frame.data, pts, format), renderer.isReadyForMoreMediaData else {
            return
        }
        renderer.enqueue(sample)
    }

    func stop() {
        guard running else { return }
        running = false
        synchronizer.setRate(0, time: synchronizer.currentTime())
        renderer.flush()
    }

    private func start(at pts: CMTime) {
        try? AVAudioSession.sharedInstance().setActive(true)
        renderer.flush()
        let host = CMClockGetTime(CMClockGetHostTimeClock())
        synchronizer.setRate(1, time: pts, atHostTime: CMTimeAdd(host, lead))
        running = true
    }

    private func sampleBuffer(_ data: Data, _ pts: CMTime, _ format: CMAudioFormatDescription) -> CMSampleBuffer? {
        var block: CMBlockBuffer?
        let count = data.count
        guard CMBlockBufferCreateWithMemoryBlock(
            allocator: kCFAllocatorDefault, memoryBlock: nil, blockLength: count,
            blockAllocator: kCFAllocatorDefault, customBlockSource: nil, offsetToData: 0,
            dataLength: count, flags: 0, blockBufferOut: &block) == noErr, let block else { return nil }
        let copied = data.withUnsafeBytes { raw -> OSStatus in
            guard let base = raw.baseAddress else { return -1 }
            return CMBlockBufferReplaceDataBytes(with: base, blockBuffer: block,
                                                 offsetIntoDestination: 0, dataLength: count)
        }
        guard copied == noErr else { return nil }
        var packet = AudioStreamPacketDescription(mStartOffset: 0, mVariableFramesInPacket: 0,
                                                  mDataByteSize: UInt32(count))
        var sample: CMSampleBuffer?
        let status = CMAudioSampleBufferCreateReadyWithPacketDescriptions(
            allocator: kCFAllocatorDefault, dataBuffer: block, formatDescription: format,
            sampleCount: 1, presentationTimeStamp: pts, packetDescriptions: &packet,
            sampleBufferOut: &sample)
        return status == noErr ? sample : nil
    }
}
