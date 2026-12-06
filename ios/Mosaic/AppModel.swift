import Foundation
import MosaicKit
import SwiftUI
import UIKit

struct Reply {
    var ok: Bool
    var result: Any?
    var error: String?
}

/// A marker being made or edited on the phone.
struct MarkerDraft: Identifiable, Equatable {
    var id = UUID()
    var marker: String?  // the marker's id when editing one
    var start: Double?
    var end: Double?
    var tags: [String] = []
}

/// What the screen shows of the picture: the tiles' video times of the frame on screen.
/// Published about 10 times a second (the time bar), not for every frame.
final class PlayClock: ObservableObject {
    @Published var tiles: [TileInfo] = []
    var latest: [TileInfo] = []  // the frame on screen now, for Start's precise time
    private var lastPublished = Date.distantPast

    func shown(_ tiles: [TileInfo]) {
        latest = tiles
        let now = Date()
        if now.timeIntervalSince(lastPublished) > 0.1 || tiles.count != self.tiles.count {
            lastPublished = now
            self.tiles = tiles
        }
    }
}

/// The connection to the computer, the state it sends, and the commands.
@MainActor
final class AppModel: ObservableObject {
    enum Phase: Equatable {
        case unpaired(String?)  // with what went wrong, if pairing failed
        case connecting
        case connected
        case reconnecting(String)
    }

    @Published var phase: Phase
    @Published var state = ServerState()
    @Published var message: String?
    @Published var draft: MarkerDraft?
    @Published var editing = false

    let clock = PlayClock()
    let audio = AudioPlayer()
    weak var tileView: TileGridView?

    private(set) var credentials: Credentials?
    private var pairing: PairingLink?
    private var connection: Connection?
    private var store = StateStore()
    private let decoder = VideoDecoder()
    private var nextID = 1
    private var pending: [Int: (Reply) -> Void] = [:]
    private var pinger: Timer?
    private var retry: Task<Void, Never>?
    private var retries = 0
    private var active = true

    init() {
        credentials = Keychain.loadCredentials()
        phase = credentials == nil ? .unpaired(nil) : .connecting
        if credentials != nil {
            connect()
        }
    }

    // Pairing and connecting

    func pair(_ link: PairingLink) {
        pairing = link
        phase = .connecting
        connect()
    }

    func forgetComputer() {
        disconnect()
        Keychain.forget()
        credentials = nil
        store.reset()
        state = ServerState()
        phase = .unpaired(nil)
    }

    func connect() {
        retry?.cancel()
        connection?.onEvent = nil
        connection?.close()
        let host: String, port: UInt16, fingerprint: String
        if let pairing {
            (host, port, fingerprint) = (pairing.host, pairing.port, pairing.fingerprint)
        } else if let credentials {
            (host, port, fingerprint) = (credentials.host, credentials.port, credentials.fingerprint)
        } else {
            phase = .unpaired(nil)
            return
        }
        let connection = Connection(host: host, port: port, fingerprint: fingerprint)
        connection.onEvent = AppModel.handler(self, connection, decoder, audio, clock)
        decoder.reset()
        self.connection = connection
        connection.start()
    }

    /// The connection's events, on its queue: the picture and the sound go straight to
    /// the decoder and the speaker; the rest goes to the main thread.
    nonisolated private static func handler(_ model: AppModel, _ connection: Connection,
                                            _ decoder: VideoDecoder, _ audio: AudioPlayer,
                                            _ clock: PlayClock) -> (Connection.Event) -> Void {
        return { [weak model, weak connection] event in
            if case .frame(let type, let payload) = event {
                if type == FrameType.video.rawValue {
                    guard let frame = try? VideoFrame.parse(payload) else { return }
                    decoder.decode(frame) { image in
                        DispatchQueue.main.async {
                            MainActor.assumeIsolated {
                                model?.tileView?.show(image, tiles: frame.tiles)
                                clock.shown(frame.tiles)
                            }
                        }
                    }
                    return
                }
                if type == FrameType.audio.rawValue {
                    if let frame = try? AudioFrame.parse(payload) {
                        audio.enqueue(frame)
                    }
                    return
                }
                if type == FrameType.ping.rawValue {
                    connection?.send(Wire.frame(.pong, payload))
                    return
                }
            }
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let model, let connection, connection === model.connection else { return }
                    model.handle(event)
                }
            }
        }
    }

    func disconnect() {
        retry?.cancel()
        pinger?.invalidate()
        connection?.onEvent = nil
        connection?.close()
        connection = nil
        audio.stop()
        failPending("Not connected.")
    }

    /// The app came to the front, or went to the background.
    func setActive(_ active: Bool) {
        guard active != self.active else { return }
        self.active = active
        if active {
            if credentials != nil || pairing != nil {
                phase = .connecting
                connect()
            }
        } else {
            if case .connected = phase {
                send("pause")  // as the protocol asks, before going
            }
            disconnect()
        }
    }

    private func handle(_ event: Connection.Event) {
        switch event {
        case .ready:
            var hello: [String: Any] = ["protocol": Wire.protocolVersion, "app": "1.0",
                                        "device": Keychain.deviceID(), "name": UIDevice.current.name]
            if let pairing {
                hello["token"] = pairing.token
            } else if let credentials {
                hello["secret"] = credentials.secret
            }
            connection?.send(Wire.jsonFrame(.hello, hello))
        case .frame(let type, let payload):
            received(type, payload)
        case .closed(let reason):
            closed(reason)
        }
    }

    private func received(_ type: UInt8, _ payload: Data) {
        switch FrameType(rawValue: type) {
        case .welcome:
            guard let welcome = try? Wire.json(payload) else { return }
            if let error = welcome["error"] as? String {
                welcomeRefused(error)
                return
            }
            if let pairing, let secret = welcome["secret"] as? String {
                let made = Credentials(host: pairing.host, port: pairing.port,
                                       fingerprint: pairing.fingerprint,
                                       device: Keychain.deviceID(), secret: secret)
                Keychain.save(made)
                credentials = made
                self.pairing = nil
            }
            retries = 0
            phase = .connected
            pinger?.invalidate()
            pinger = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.ping() }
            }
        case .state:
            guard let state = try? store.apply(payload) else { return }
            if state.audio != self.state.audio {
                audio.configure(state.audio)
            }
            if state.enlarged == nil || !state.playing {
                audio.stop()
            }
            audio.setVolume(state.volume, muted: state.muted)
            self.state = state
            tileView?.grid = state.grid
        case .reply:
            guard let reply = try? Wire.json(payload), let id = reply["id"] as? Int,
                  let done = pending.removeValue(forKey: id) else { return }
            done(Reply(ok: reply["ok"] as? Bool ?? false, result: reply["result"],
                       error: reply["error"] as? String))
        default:
            break
        }
    }

    private func welcomeRefused(_ error: String) {
        let wasPairing = pairing != nil
        pairing = nil
        disconnect()
        if wasPairing || credentials == nil {
            phase = .unpaired(error)
        } else {
            // The computer forgot this phone (removed in its settings): pair again.
            Keychain.forget()
            credentials = nil
            phase = .unpaired(error)
        }
    }

    private func closed(_ reason: String?) {
        pinger?.invalidate()
        audio.stop()
        failPending("The connection was lost.")
        connection = nil
        if pairing != nil {
            pairing = nil
            phase = .unpaired(reason ?? "Couldn't reach the computer.")
            return
        }
        guard credentials != nil, active else { return }
        phase = .reconnecting(reason ?? "The connection was lost.")
        retries += 1
        let wait = min(Double(retries), 5)
        retry = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.connect()
        }
    }

    private func ping() {
        var clock = UInt64(Date().timeIntervalSince1970 * 1_000_000).bigEndian
        connection?.send(Wire.frame(.ping, Data(bytes: &clock, count: 8)))
    }

    private func failPending(_ error: String) {
        let waiting = pending
        pending = [:]
        for done in waiting.values {
            done(Reply(ok: false, result: nil, error: error))
        }
    }

    // Commands

    /// Sends a command; its reply comes to done (on the main thread).
    func command(_ cmd: String, _ fields: [String: Any] = [:], done: ((Reply) -> Void)? = nil) {
        guard let connection, phase == .connected else {
            done?(Reply(ok: false, result: nil, error: "Not connected."))
            return
        }
        let id = nextID
        nextID += 1
        pending[id] = { [weak self] reply in
            if !reply.ok, let error = reply.error, done == nil {
                self?.message = error
            }
            done?(reply)
        }
        var message = fields
        message["id"] = id
        message["cmd"] = cmd
        connection.send(Wire.jsonFrame(.command, message))
    }

    /// A command whose failure is only shown.
    func send(_ cmd: String, _ fields: [String: Any] = [:]) {
        command(cmd, fields)
    }

    // What the screen shows

    /// Where the time bar is within the part: from the frame on screen when there is one.
    var shownPosition: Double {
        let tiles = clock.tiles
        if let first = tiles.first, state.part > 0 {
            let tile = state.enlarged ?? 0
            return min(max(first.time - state.offset(tile), 0), state.part)
        }
        return state.position
    }

    /// The video time of the enlarged tile's frame on screen now (Start, End, Set).
    var shownTime: Double? {
        guard state.enlarged != nil, let first = clock.latest.first else { return nil }
        return first.time
    }

    // Markers

    /// Start or End touched: the frame on screen is the time; the video pauses on it.
    func markHere(_ which: WritableKeyPath<MarkerDraft, Double?>) {
        guard let time = shownTime else {
            message = "Enlarge a tile to mark."
            return
        }
        send("frame", ["time": time])
        var draft = self.draft ?? MarkerDraft()
        draft[keyPath: which] = time
        self.draft = draft
        editing = true
    }

    func edit(_ marker: Marker) {
        draft = MarkerDraft(marker: marker.id, start: marker.start, end: marker.end, tags: marker.tags)
        editing = true
    }

    func saveDraft() {
        guard let draft, let start = draft.start else {
            message = "Set the start first."
            return
        }
        guard !draft.tags.isEmpty else {
            message = "Choose at least one tag."
            return
        }
        var fields: [String: Any] = ["start": start, "end": draft.end ?? NSNull(), "tags": draft.tags]
        let cmd = draft.marker == nil ? "marker_add" : "marker_edit"
        if let id = draft.marker {
            fields["marker"] = id
        }
        command(cmd, fields) { [weak self] reply in
            guard let self else { return }
            if reply.ok {
                self.draft = nil
                self.editing = false
            } else {
                self.message = reply.error
            }
        }
    }

    func deleteDraftMarker() {
        guard let id = draft?.marker else {
            draft = nil
            editing = false
            return
        }
        command("marker_delete", ["marker": id]) { [weak self] reply in
            if reply.ok {
                self?.draft = nil
                self?.editing = false
            } else {
                self?.message = reply.error
            }
        }
    }
}
