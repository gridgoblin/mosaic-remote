import MosaicKit
import SwiftUI

/// The chosen folders, their folders and videos (`browse`); touching a video plays it.
struct PickerView: View {
    @EnvironmentObject var model: AppModel
    @Binding var picking: Bool

    var body: some View {
        NavigationStack {
            FolderList(folder: nil, picking: $picking)
                .navigationDestination(for: String.self) { id in
                    FolderList(folder: id, picking: $picking)
                }
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Close") { picking = false }
                    }
                }
        }
    }
}

struct FolderList: View {
    @EnvironmentObject var model: AppModel
    var folder: String?
    @Binding var picking: Bool
    @State private var result: BrowseResult?
    @State private var problem: String?

    var body: some View {
        List {
            if let problem {
                Text(problem).foregroundStyle(.red)
            }
            if let result {
                if result.folders.isEmpty && result.videos.isEmpty {
                    Text(folder == nil
                         ? "No folders yet: add some in mosaic's settings, on the Remote page."
                         : "Nothing here.")
                        .foregroundStyle(.secondary)
                }
                ForEach(result.folders, id: \.self) { id in
                    NavigationLink(value: id) {
                        Label(idName(id), systemImage: "folder")
                    }
                }
                ForEach(result.videos) { video in
                    Button {
                        model.send("open", ["video": video.id])
                        picking = false
                    } label: {
                        HStack {
                            Label(video.name, systemImage: "film")
                            Spacer()
                            if let markers = video.markers, markers > 0 {
                                Label("\(markers)", systemImage: "bookmark.fill")
                                    .font(.caption).foregroundStyle(.orange)
                            }
                            if let duration = video.duration {
                                Text(clock(duration)).font(.caption.monospacedDigit())
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                    .foregroundStyle(video.id == model.state.video?.id ? Color.accentColor : .primary)
                }
            } else if problem == nil {
                ProgressView()
            }
        }
        .navigationTitle(folder.map(idName) ?? "Videos")
        .onAppear(perform: load)
        .refreshable { load() }
    }

    private func load() {
        var fields: [String: Any] = [:]
        if let folder {
            fields["folder"] = folder
        }
        model.command("browse", fields) { reply in
            if reply.ok, let browse = BrowseResult.from(reply.result) {
                result = browse
                problem = nil
            } else {
                problem = reply.error ?? "The computer didn't answer."
            }
        }
    }
}
