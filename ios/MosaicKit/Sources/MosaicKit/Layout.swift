import Foundation

/// A rectangle, without CoreGraphics (so the layout is tested anywhere).
public struct Box: Equatable, Sendable {
    public var x: Double, y: Double, width: Double, height: Double

    public init(x: Double, y: Double, width: Double, height: Double) {
        self.x = x
        self.y = y
        self.width = width
        self.height = height
    }

    public func contains(_ px: Double, _ py: Double) -> Bool {
        px >= x && px < x + width && py >= y && py < y + height
    }
}

/// Where the tiles go on the phone's screen: rows x cols, each keeping its picture's
/// shape (aspect), with a gap between them, as large as fits, centred.
public func tileBoxes(rows: Int, cols: Int, aspect: Double, in area: Box, gap: Double) -> [Box] {
    let rows = max(rows, 1), cols = max(cols, 1)
    let aspect = aspect > 0 ? aspect : 16.0 / 9.0
    let freeW = area.width - gap * Double(cols - 1)
    let freeH = area.height - gap * Double(rows - 1)
    var w = freeW / Double(cols)
    var h = w / aspect
    if h * Double(rows) > freeH {
        h = freeH / Double(rows)
        w = h * aspect
    }
    let totalW = w * Double(cols) + gap * Double(cols - 1)
    let totalH = h * Double(rows) + gap * Double(rows - 1)
    let left = area.x + (area.width - totalW) / 2
    let top = area.y + (area.height - totalH) / 2
    var boxes: [Box] = []
    for r in 0..<rows {
        for c in 0..<cols {
            boxes.append(Box(x: left + Double(c) * (w + gap), y: top + Double(r) * (h + gap),
                             width: w, height: h))
        }
    }
    return boxes
}

/// The tile under a point, or nil.
public func tile(at x: Double, _ y: Double, in boxes: [Box]) -> Int? {
    boxes.firstIndex { $0.contains(x, y) }
}
