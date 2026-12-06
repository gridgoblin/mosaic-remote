import MosaicKit
import SwiftUI

/// Making or editing a marker: Start and End, each set from the frame on screen and
/// fine-tuned frame by frame (the jog strip, ±1), and its tags.
struct MarkerEditor: View {
    @EnvironmentObject var model: AppModel
    @State private var newTag = ""
    @State private var adjusting: WritableKeyPath<MarkerDraft, Double?> = \.start

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Adjusting", selection: Binding(
                        get: { adjusting == \MarkerDraft.start ? 0 : 1 },
                        set: { adjusting = $0 == 0 ? \MarkerDraft.start : \MarkerDraft.end })) {
                        Text("Start \(timeText(model.draft?.start))").tag(0)
                        Text("End \(timeText(model.draft?.end))").tag(1)
                    }
                    .pickerStyle(.segmented)
                    HStack {
                        Button("−1 frame") { step(-1) }.buttonStyle(.bordered)
                        JogStrip { frames in step(frames) }
                        Button("+1 frame") { step(1) }.buttonStyle(.bordered)
                    }
                    HStack {
                        Button("Show it") { show() }
                        Spacer()
                        Button("Set to the frame shown") { setHere() }
                        if adjusting == \MarkerDraft.end && model.draft?.end != nil {
                            Button("No end", role: .destructive) { model.draft?.end = nil }
                        }
                    }
                } footer: {
                    Text("The video shows the frame on the computer's stream as you move; set it when it's right.")
                }

                Section("Tags") {
                    TagChips(tags: allTags, chosen: model.draft?.tags ?? []) { tag in toggle(tag) }
                    HStack {
                        TextField("New tag", text: $newTag)
                            .textInputAutocapitalization(.never)
                            .onSubmit(addTag)
                        Button("Add", action: addTag).disabled(newTag.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                }

                if model.draft?.marker != nil {
                    Section {
                        Button("Delete this marker", role: .destructive) { model.deleteDraftMarker() }
                    }
                }
            }
            .navigationTitle(model.draft?.marker == nil ? "New marker" : "Marker")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        model.draft = nil
                        model.editing = false
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { model.saveDraft() }
                }
            }
        }
        .presentationDetents([.large])
    }

    private var allTags: [String] {
        var tags = model.state.tags
        for tag in model.draft?.tags ?? [] where !tags.contains(tag) {
            tags.append(tag)
        }
        return tags
    }

    private func timeText(_ time: Double?) -> String {
        time.map(clockPrecise) ?? "—"
    }

    private func toggle(_ tag: String) {
        guard var draft = model.draft else { return }
        if let index = draft.tags.firstIndex(of: tag) {
            draft.tags.remove(at: index)
        } else {
            draft.tags.append(tag)
        }
        model.draft = draft
    }

    private func addTag() {
        let tag = newTag.trimmingCharacters(in: .whitespaces)
        guard !tag.isEmpty else { return }
        if !(model.draft?.tags.contains(tag) ?? false) {
            model.draft?.tags.append(tag)
        }
        newTag = ""
    }

    /// Shows the time being adjusted on the computer, paused.
    private func show() {
        guard let time = model.draft?[keyPath: adjusting] else { return }
        model.send("frame", ["time": time])
    }

    /// Moves the time being adjusted by frames, and shows that frame on the computer.
    private func step(_ frames: Int) {
        guard frames != 0, let time = model.draft?[keyPath: adjusting] else { return }
        let fps = max(model.state.video?.fps ?? 25, 1)
        let duration = model.state.video?.duration ?? .greatestFiniteMagnitude
        let moved = min(max(time + Double(frames) / fps, 0), duration)
        model.draft?[keyPath: adjusting] = moved
        model.send("frame", ["time": moved])
    }

    private func setHere() {
        if let time = model.shownTime {
            model.draft?[keyPath: adjusting] = time
        }
    }
}

/// A strip to drag along: every 12 points is one frame.
struct JogStrip: View {
    var moved: (Int) -> Void
    @State private var last: CGFloat = 0

    var body: some View {
        Canvas { context, size in
            for x in stride(from: CGFloat(0), through: size.width, by: 12) {
                let line = Path(CGRect(x: x, y: size.height * 0.25, width: 1, height: size.height * 0.5))
                context.fill(line, with: .color(.secondary))
            }
        }
        .frame(height: 36)
        .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 6))
        .gesture(
            DragGesture(minimumDistance: 2)
                .onChanged { drag in
                    let frames = Int((drag.translation.width - last) / 12)
                    if frames != 0 {
                        last += CGFloat(frames) * 12
                        moved(frames)
                    }
                }
                .onEnded { _ in last = 0 }
        )
    }
}

/// The tags as chips, the chosen ones filled.
struct TagChips: View {
    var tags: [String]
    var chosen: [String]
    var toggle: (String) -> Void

    var body: some View {
        if tags.isEmpty {
            Text("No tags yet: add one below.").foregroundStyle(.secondary)
        } else {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack {
                    ForEach(tags, id: \.self) { tag in
                        let on = chosen.contains(tag)
                        Button(tag) { toggle(tag) }
                            .padding(.horizontal, 12).padding(.vertical, 6)
                            .background(on ? Color.accentColor : Color.white.opacity(0.1), in: Capsule())
                            .foregroundStyle(on ? .white : .primary)
                            .buttonStyle(.plain)
                    }
                }
            }
        }
    }
}
