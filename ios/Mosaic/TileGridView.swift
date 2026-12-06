import MosaicKit
import SwiftUI
import UIKit

/// The tiles: one layer each, all showing the same decoded picture, each cropped to its
/// tile with contentsRect (PROTOCOL.md, "Video"), laid out rows x cols with gaps.
/// Tap: enlarge a tile, or back to the grid. Double-tap the left or right half: -/+10 s.
/// Swipe on an enlarged tile: the previous or next part.
final class TileGridView: UIView {
    var grid = GridSize(rows: 2, cols: 2) {
        didSet { if grid != oldValue { setNeedsLayout() } }
    }
    var onTap: ((Int?) -> Void)?  // the tile touched, or nil on an enlarged tile
    var onDoubleTap: ((Bool) -> Void)?  // true: the right half
    var onSwipe: ((Int) -> Void)?  // +1: the next part

    private var layers: [CALayer] = []
    private var aspect = 16.0 / 9.0
    private(set) var boxes: [Box] = []
    private(set) var enlarged = false

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .black
        let double = UITapGestureRecognizer(target: self, action: #selector(doubleTapped(_:)))
        double.numberOfTapsRequired = 2
        let single = UITapGestureRecognizer(target: self, action: #selector(tapped(_:)))
        single.require(toFail: double)
        let left = UISwipeGestureRecognizer(target: self, action: #selector(swiped(_:)))
        left.direction = .left
        let right = UISwipeGestureRecognizer(target: self, action: #selector(swiped(_:)))
        right.direction = .right
        for recognizer in [double, single, left, right] {
            addGestureRecognizer(recognizer)
        }
    }

    required init?(coder: NSCoder) { fatalError("not used") }

    /// A decoded picture and where its tiles are in it.
    func show(_ image: CGImage, tiles: [TileInfo]) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        if layers.count != tiles.count {
            layers.forEach { $0.removeFromSuperlayer() }
            layers = tiles.map { _ in
                let layer = CALayer()
                layer.contentsGravity = .resize
                layer.cornerRadius = tiles.count > 1 ? 6 : 0
                layer.masksToBounds = true
                layer.backgroundColor = UIColor.black.cgColor
                self.layer.addSublayer(layer)
                return layer
            }
            enlarged = tiles.count == 1
            if let first = tiles.first, first.height > 0 {
                aspect = Double(first.width) / Double(first.height)
            }
            layoutTiles()
        }
        let width = Double(image.width), height = Double(image.height)
        for (layer, tile) in zip(layers, tiles) {
            layer.contents = image
            layer.contentsRect = CGRect(x: Double(tile.x) / width, y: Double(tile.y) / height,
                                        width: Double(tile.width) / width,
                                        height: Double(tile.height) / height)
        }
        CATransaction.commit()
    }

    func clear() {
        layers.forEach { $0.removeFromSuperlayer() }
        layers = []
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        layoutTiles()
        CATransaction.commit()
    }

    private func layoutTiles() {
        let area = Box(x: 0, y: 0, width: Double(bounds.width), height: Double(bounds.height))
        let rows = layers.count == 1 ? 1 : grid.rows
        let cols = layers.count == 1 ? 1 : grid.cols
        boxes = tileBoxes(rows: rows, cols: cols, aspect: aspect, in: area, gap: layers.count == 1 ? 0 : 4)
        for (layer, box) in zip(layers, boxes) {
            layer.frame = CGRect(x: box.x, y: box.y, width: box.width, height: box.height)
        }
    }

    @objc private func tapped(_ recognizer: UITapGestureRecognizer) {
        let point = recognizer.location(in: self)
        if enlarged {
            onTap?(nil)
        } else if let n = tile(at: Double(point.x), Double(point.y), in: boxes) {
            onTap?(n)
        }
    }

    @objc private func doubleTapped(_ recognizer: UITapGestureRecognizer) {
        onDoubleTap?(recognizer.location(in: self).x > bounds.midX)
    }

    @objc private func swiped(_ recognizer: UISwipeGestureRecognizer) {
        guard enlarged else { return }
        onSwipe?(recognizer.direction == .left ? 1 : -1)
    }
}

struct TileGrid: UIViewRepresentable {
    @EnvironmentObject var model: AppModel

    func makeUIView(context: Context) -> TileGridView {
        let view = TileGridView(frame: .zero)
        model.tileView = view
        view.grid = model.state.grid
        view.onTap = { tile in
            if let tile {
                model.send("enlarge", ["tile": tile])
            } else {
                model.send("shrink")
            }
        }
        view.onDoubleTap = { right in model.send("skip", ["seconds": right ? 10 : -10]) }
        view.onSwipe = { step in model.send("part", ["step": step]) }
        return view
    }

    func updateUIView(_ view: TileGridView, context: Context) {
        view.grid = model.state.grid
    }
}
