import CoreMedia
import CoreVideo
import Foundation
import MosaicKit
import VideoToolbox

/// H.264 to pictures, on Apple's hardware decoder. A new session starts whenever the
/// SPS or PPS change; until a keyframe comes, frames are skipped (never a picture with
/// pieces missing).
final class VideoDecoder {
    private var session: VTDecompressionSession?
    private var format: CMVideoFormatDescription?
    private var sps = Data()
    private var pps = Data()
    private var waitingKey = true

    deinit { invalidate() }

    func reset() {
        invalidate()
        sps = Data()
        pps = Data()
        waitingKey = true
    }

    /// Decodes the frame; done(image) is called with the picture (on the decoder's thread).
    func decode(_ frame: VideoFrame, _ done: @escaping (CGImage) -> Void) {
        let units = H264.nalUnits(frame.accessUnit)
        if let sets = H264.parameterSets(units), sets.sps != sps || sets.pps != pps {
            makeSession(sps: sets.sps, pps: sets.pps)
        }
        if waitingKey {
            guard frame.keyframe, session != nil else { return }
            waitingKey = false
        }
        guard let session, let format else { return }
        let avcc = H264.avcc(units)
        guard !avcc.isEmpty, let sample = sampleBuffer(avcc, format) else { return }
        let status = VTDecompressionSessionDecodeFrame(session, sampleBuffer: sample, flags: [],
                                                       infoFlagsOut: nil) { [weak self] status, _, image, _, _ in
            guard status == noErr, let image else {
                self?.waitingKey = true  // start again clean at the next keyframe
                return
            }
            var picture: CGImage?
            VTCreateCGImageFromCVPixelBuffer(image, options: nil, imageOut: &picture)
            if let picture { done(picture) }
        }
        if status != noErr {
            waitingKey = true
        }
    }

    private func sampleBuffer(_ data: Data, _ format: CMVideoFormatDescription) -> CMSampleBuffer? {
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
        var sample: CMSampleBuffer?
        var sizes = [count]
        guard CMSampleBufferCreateReady(
            allocator: kCFAllocatorDefault, dataBuffer: block, formatDescription: format,
            sampleCount: 1, sampleTimingEntryCount: 0, sampleTimingArray: nil,
            sampleSizeEntryCount: 1, sampleSizeArray: &sizes, sampleBufferOut: &sample) == noErr else {
            return nil
        }
        return sample
    }

    private func makeSession(sps: Data, pps: Data) {
        invalidate()
        self.sps = sps
        self.pps = pps
        waitingKey = true
        var description: CMFormatDescription?
        let spsBytes = [UInt8](sps), ppsBytes = [UInt8](pps)
        let status = spsBytes.withUnsafeBufferPointer { s in
            ppsBytes.withUnsafeBufferPointer { p in
                let pointers = [s.baseAddress!, p.baseAddress!]
                let sizes = [spsBytes.count, ppsBytes.count]
                return CMVideoFormatDescriptionCreateFromH264ParameterSets(
                    allocator: kCFAllocatorDefault, parameterSetCount: 2,
                    parameterSetPointers: pointers, parameterSetSizes: sizes,
                    nalUnitHeaderLength: 4, formatDescriptionOut: &description)
            }
        }
        guard status == noErr, let description else { return }
        format = description
        let attributes: [String: Any] = [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
            kCVPixelBufferIOSurfacePropertiesKey as String: [String: Any](),
        ]
        var made: VTDecompressionSession?
        let created = VTDecompressionSessionCreate(
            allocator: kCFAllocatorDefault, formatDescription: description,
            decoderSpecification: nil, imageBufferAttributes: attributes as CFDictionary,
            outputCallback: nil, decompressionSessionOut: &made)
        guard created == noErr, let made else { return }
        VTSessionSetProperty(made, key: kVTDecompressionPropertyKey_RealTime, value: kCFBooleanTrue)
        session = made
    }

    private func invalidate() {
        if let session {
            VTDecompressionSessionInvalidate(session)
        }
        session = nil
        format = nil
    }
}
