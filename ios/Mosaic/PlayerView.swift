import MosaicKit
import SwiftUI

/// The player: the tiles in the middle, the controls on both sides, the time bar below.
struct PlayerView: View {
    @EnvironmentObject var model: AppModel
    @State private var picking = false
    @State private var showControls = true

    var body: some View {
        VStack(spacing: 6) {
            HStack(spacing: 8) {
                LeftControls(picking: $picking)
                ZStack {
                    TileGrid()
                    banner
                }
                RightControls()
            }
            TimeBar()
                .frame(height: 44)
                .padding(.horizontal, 12)
        }
        .padding(.vertical, 6)
        .sheet(isPresented: $picking) {
            PickerView(picking: $picking)
        }
        .sheet(isPresented: $model.editing) {
            MarkerEditor()
        }
    }

    @ViewBuilder private var banner: some View {
        switch model.phase {
        case .connecting:
            ProgressView("Connecting…").padding().background(.black.opacity(0.6), in: Capsule())
        case .reconnecting(let reason):
            VStack(spacing: 8) {
                ProgressView()
                Text(reason).multilineTextAlignment(.center)
                Text("Trying again…").foregroundStyle(.secondary)
            }
            .padding()
            .background(.black.opacity(0.7), in: RoundedRectangle(cornerRadius: 12))
        default:
            if model.state.video == nil {
                Button {
                    picking = true
                } label: {
                    Label("Choose a video", systemImage: "film.stack")
                }
                .buttonStyle(.borderedProminent)
            }
        }
    }
}

struct SideButton: View {
    var symbol: String
    var label: String
    var action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.title3)
                .frame(width: 44, height: 40)
        }
        .accessibilityLabel(label)
        .buttonStyle(.bordered)
    }
}

/// Left: videos, grid size, previous / next video, volume.
struct LeftControls: View {
    @EnvironmentObject var model: AppModel
    @Binding var picking: Bool

    var body: some View {
        VStack(spacing: 8) {
            SideButton(symbol: "film.stack", label: "Videos") { picking = true }
            Menu {
                ForEach(1...3, id: \.self) { rows in
                    ForEach(1...3, id: \.self) { cols in
                        Button("\(rows) × \(cols)") { model.send("grid", ["rows": rows, "cols": cols]) }
                    }
                }
            } label: {
                Image(systemName: "square.grid.3x3").font(.title3).frame(width: 44, height: 40)
            }
            .buttonStyle(.bordered)
            SideButton(symbol: "backward.end.fill", label: "Previous video") { model.send("previous") }
            SideButton(symbol: "forward.end.fill", label: "Next video") { model.send("next") }
            Spacer()
            Menu {
                ForEach([100, 80, 60, 40, 20], id: \.self) { level in
                    Button("\(level) %") { model.send("volume", ["level": level]) }
                }
                Button(model.state.muted ? "Sound on" : "Mute") {
                    model.send("mute", ["muted": !model.state.muted])
                }
            } label: {
                Image(systemName: model.state.muted ? "speaker.slash.fill" : "speaker.wave.2.fill")
                    .font(.title3).frame(width: 44, height: 40)
            }
            .buttonStyle(.bordered)
        }
        .frame(width: 56)
    }
}

/// Right: play / pause, the marker buttons (Start, End), the markers list.
struct RightControls: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        VStack(spacing: 8) {
            SideButton(symbol: model.state.playing ? "pause.fill" : "play.fill",
                       label: model.state.playing ? "Pause" : "Play") {
                model.send(model.state.playing ? "pause" : "play")
            }
            if model.state.enlarged != nil {
                Button {
                    model.markHere(\.start)
                } label: {
                    Text("Start").font(.caption.bold()).frame(width: 44, height: 40)
                }
                .buttonStyle(.borderedProminent)
                Button {
                    model.markHere(\.end)
                } label: {
                    Text("End").font(.caption.bold()).frame(width: 44, height: 40)
                }
                .buttonStyle(.bordered)
                .disabled(model.draft?.start == nil)
            }
            Spacer()
            Menu {
                if model.state.markers.isEmpty {
                    Text("No markers on this video")
                }
                ForEach(model.state.markers) { marker in
                    Button {
                        model.edit(marker)
                    } label: {
                        Text("\(clock(marker.start)) \(marker.tags.joined(separator: ", "))")
                    }
                }
                Divider()
                Button("Forget this computer", role: .destructive) { model.forgetComputer() }
            } label: {
                Image(systemName: "bookmark.fill").font(.title3).frame(width: 44, height: 40)
            }
            .buttonStyle(.bordered)
        }
        .frame(width: 56)
    }
}

/// The time bar: the part (the grid's, or the enlarged tile's), with the markers on it.
/// Drag to seek; pinch to zoom in around the playhead (two fingers apart), up to 20x.
struct TimeBar: View {
    @EnvironmentObject var model: AppModel
    @EnvironmentObject var playClock: PlayClock  // redraws the bar as the picture plays
    @State private var zoom: Double = 1
    @State private var pinchStart: Double = 1
    @State private var dragging: Double?

    var body: some View {
        let state = model.state
        let length = max(state.part, 0.001)
        let position = dragging ?? model.shownPosition
        // The visible window, zoomed around the playhead.
        let span = length / zoom
        let from = min(max(position - span / 2, 0), length - span)
        let offset = state.offset(state.enlarged ?? 0)

        GeometryReader { geometry in
            let width = geometry.size.width
            let x = { (t: Double) in (t - from) / span * width }
            ZStack(alignment: .leading) {
                Capsule().fill(Color.white.opacity(0.15)).frame(height: 6)
                ForEach(state.markers) { marker in
                    let start = barTime(marker.start, offset: offset, length: length)
                    let end = start + ((marker.end ?? marker.start) - marker.start)
                    if end >= from && start <= from + span {
                        RoundedRectangle(cornerRadius: 2)
                            .fill(Color.orange.opacity(0.7))
                            .frame(width: max(x(end) - x(start), 3), height: 14)
                            .offset(x: x(start))
                    }
                }
                Capsule().fill(Color.accentColor).frame(width: max(x(position), 0), height: 6)
                Circle().fill(.white).frame(width: 16, height: 16).offset(x: x(position) - 8)
                HStack {
                    Text(clock(offset + from)).font(.caption2.monospacedDigit())
                    Spacer()
                    if zoom > 1.01 {
                        Text("×\(Int(zoom.rounded()))").font(.caption2.bold())
                    }
                    Text(clock(offset + position)).font(.caption.monospacedDigit().bold())
                    Spacer()
                    Text(clock(offset + from + span)).font(.caption2.monospacedDigit())
                }
                .foregroundStyle(.secondary)
                .offset(y: 16)
            }
            .frame(maxHeight: .infinity)
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 0)
                    .onChanged { drag in
                        let t = min(max(from + drag.location.x / width * span, 0), length)
                        dragging = t
                        model.send("seek", ["position": t, "exact": false])
                    }
                    .onEnded { drag in
                        let t = min(max(from + drag.location.x / width * span, 0), length)
                        model.send("seek", ["position": t, "exact": true])
                        dragging = nil
                    }
            )
            .simultaneousGesture(
                MagnifyGesture()
                    .onChanged { pinch in zoom = min(max(pinchStart * pinch.magnification, 1), 20) }
                    .onEnded { _ in pinchStart = zoom }
            )
        }
    }

    /// Where a video time falls on the bar: within the enlarged tile's part, or, for the
    /// grid, at the same point of the part it is in.
    private func barTime(_ time: Double, offset: Double, length: Double) -> Double {
        if model.state.enlarged != nil {
            return time - offset
        }
        return time.truncatingRemainder(dividingBy: length)
    }
}
