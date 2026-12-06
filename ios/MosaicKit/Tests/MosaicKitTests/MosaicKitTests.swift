import XCTest
@testable import MosaicKit

func bytes(_ hex: String) -> Data {
    var data = Data()
    var index = hex.startIndex
    while index < hex.endIndex {
        let next = hex.index(index, offsetBy: 2)
        data.append(UInt8(hex[index..<next], radix: 16)!)
        index = next
    }
    return data
}

final class WireTests: XCTestCase {
    // Made by the server's own code (server/src/mosaic_remote/protocol.py).
    let videoPayload = bytes("0100000000001e848002000000000016e3600000000003c0021c0000000005705d5003c0000003c0021c0000000167420000000168ce000001658884")

    func testFramesAndHeaders() throws {
        let frame = Wire.frame(.state, Data("{}".utf8))
        XCTAssertEqual([UInt8](frame), [0x20, 0, 0, 0, 2, 0x7B, 0x7D])
        let header = try Wire.header(bytes("300000003c"))
        XCTAssertEqual(header.type, 0x30)
        XCTAssertEqual(header.length, 60)
        XCTAssertThrowsError(try Wire.header(bytes("30ffffffff")))
    }

    func testVideoFrameFromTheServer() throws {
        let frame = try VideoFrame.parse(videoPayload)
        XCTAssertTrue(frame.keyframe)
        XCTAssertFalse(frame.still)
        XCTAssertEqual(frame.pts, 2_000_000)
        XCTAssertEqual(frame.tiles, [
            TileInfo(time: 1.5, x: 0, y: 0, width: 960, height: 540),
            TileInfo(time: 91.25, x: 960, y: 0, width: 960, height: 540),
        ])
        let units = H264.nalUnits(frame.accessUnit)
        XCTAssertEqual(units.map(H264.type), [7, 8, 5])
        XCTAssertEqual(H264.parameterSets(units)?.sps, bytes("6742"))
        XCTAssertEqual(H264.parameterSets(units)?.pps, bytes("68ce"))
        XCTAssertEqual(H264.avcc(units), bytes("00000003658884"))
    }

    func testAudioFrameFromTheServer() throws {
        let frame = try AudioFrame.parse(bytes("0000000000008256211005"))
        XCTAssertEqual(frame.pts, 33366)
        XCTAssertEqual(frame.data, bytes("211005"))
    }

    func testTheStateIsMergedAndNullsClearFields() throws {
        var store = StateStore()
        try store.apply(Data(#"{"grid":{"rows":3,"cols":3},"enlarged":4,"part":10.0,"markers":[{"id":"a","start":1.0,"end":null,"tags":["x"]}],"something_new":1}"#.utf8))
        XCTAssertEqual(store.state.grid, GridSize(rows: 3, cols: 3))
        XCTAssertEqual(store.state.enlarged, 4)
        XCTAssertEqual(store.state.markers.first?.end, nil)
        XCTAssertEqual(store.state.offset(4), 40)
        try store.apply(Data(#"{"enlarged":null,"playing":true}"#.utf8))
        XCTAssertNil(store.state.enlarged)
        XCTAssertTrue(store.state.playing)
        XCTAssertEqual(store.state.parts, 9)  // kept
    }

    func testPairingLinks() {
        let fp = String(repeating: "ab", count: 32)
        let link = PairingLink("mosaic-remote://10.0.0.5:47400?token=abc_-1&fp=\(fp.uppercased())")
        XCTAssertEqual(link?.host, "10.0.0.5")
        XCTAssertEqual(link?.port, 47400)
        XCTAssertEqual(link?.token, "abc_-1")
        XCTAssertEqual(link?.fingerprint, fp)
        XCTAssertNil(PairingLink("https://10.0.0.5?token=a&fp=\(fp)"))
        XCTAssertNil(PairingLink("mosaic-remote://10.0.0.5?token=a&fp=12"))
        XCTAssertEqual(PairingLink("mosaic-remote://10.0.0.5?token=a&fp=\(fp)")?.port, 47321)
    }

    func testBrowseResultsAndClocks() {
        let result: [String: Any] = ["folders": ["0/Show"], "videos": [["id": "0/a.mkv", "name": "a.mkv", "duration": NSNull(), "markers": 2]]]
        let browse = BrowseResult.from(result)
        XCTAssertEqual(browse?.folders, ["0/Show"])
        XCTAssertEqual(browse?.videos.first?.markers, 2)
        XCTAssertNil(browse?.videos.first?.duration)
        XCTAssertEqual(clock(3723.9), "1:02:03")
        XCTAssertEqual(clock(65), "1:05")
        XCTAssertEqual(clockPrecise(65.26), "1:05.3")
        XCTAssertEqual(idName("0/Show/a.mkv"), "a.mkv")
    }

    func testTilesKeepTheirShapeAndAreFoundByTouch() {
        let boxes = tileBoxes(rows: 2, cols: 2, aspect: 16.0 / 9.0,
                              in: Box(x: 0, y: 0, width: 1000, height: 400), gap: 10)
        XCTAssertEqual(boxes.count, 4)
        XCTAssertEqual(boxes[0].height, 195, accuracy: 0.001)  // the height decides
        XCTAssertEqual(boxes[0].width / boxes[0].height, 16.0 / 9.0, accuracy: 0.001)
        XCTAssertEqual(boxes[1].x - boxes[0].x - boxes[0].width, 10, accuracy: 0.001)
        XCTAssertEqual(tile(at: boxes[3].x + 1, boxes[3].y + 1, in: boxes), 3)
        XCTAssertNil(tile(at: 1, 1, in: boxes))  // the band left of the tiles
    }
}
