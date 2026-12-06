import CryptoKit
import Foundation
import MosaicKit
import Network

/// One TLS connection to the computer, reading and writing frames (PROTOCOL.md).
/// It accepts only the certificate whose SHA-256 fingerprint was in the QR code.
/// Everything happens on its own queue; events are given on that queue.
final class Connection {
    enum Event {
        case ready
        case frame(UInt8, Data)
        case closed(String?)
    }

    let queue = DispatchQueue(label: "mosaic.connection", qos: .userInteractive)
    private let connection: NWConnection
    private var closed = false
    var onEvent: ((Event) -> Void)?

    init(host: String, port: UInt16, fingerprint: String) {
        let tls = NWProtocolTLS.Options()
        let options = tls.securityProtocolOptions
        sec_protocol_options_set_min_tls_protocol_version(options, .TLSv13)
        let expected = fingerprint.lowercased()
        sec_protocol_options_set_verify_block(options, { _, trust, complete in
            let secTrust = sec_trust_copy_ref(trust).takeRetainedValue()
            guard let chain = SecTrustCopyCertificateChain(secTrust) as? [SecCertificate],
                  let leaf = chain.first else {
                complete(false)
                return
            }
            let der = SecCertificateCopyData(leaf) as Data
            complete(hex(Data(SHA256.hash(data: der))) == expected)
        }, DispatchQueue(label: "mosaic.verify"))
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        tcp.connectionTimeout = 5
        let parameters = NWParameters(tls: tls, tcp: tcp)
        connection = NWConnection(host: NWEndpoint.Host(host),
                                  port: NWEndpoint.Port(rawValue: port) ?? 47321,
                                  using: parameters)
    }

    func start() {
        connection.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
            switch state {
            case .ready:
                self.onEvent?(.ready)
                self.readHeader()
            case .waiting(let error):
                self.close(Connection.describe(error))
            case .failed(let error):
                self.close(Connection.describe(error))
            case .cancelled:
                self.close(nil)
            default:
                break
            }
        }
        connection.start(queue: queue)
    }

    func send(_ data: Data) {
        connection.send(content: data, completion: .contentProcessed { _ in })
    }

    /// Closes the connection; the event comes once.
    func close(_ reason: String? = nil) {
        queue.async { [weak self] in
            guard let self, !self.closed else { return }
            self.closed = true
            self.connection.stateUpdateHandler = nil
            self.connection.cancel()
            self.onEvent?(.closed(reason))
        }
    }

    private func readHeader() {
        connection.receive(minimumIncompleteLength: Wire.headerSize, maximumLength: Wire.headerSize) {
            [weak self] data, _, isComplete, error in
            guard let self else { return }
            if let error {
                self.close(Connection.describe(error))
                return
            }
            guard let data, data.count == Wire.headerSize, let header = try? Wire.header(data) else {
                self.close(isComplete ? "The computer closed the connection." : "A broken message came.")
                return
            }
            if header.length == 0 {
                self.onEvent?(.frame(header.type, Data()))
                self.readHeader()
                return
            }
            self.readPayload(header.type, header.length)
        }
    }

    private func readPayload(_ type: UInt8, _ length: Int) {
        connection.receive(minimumIncompleteLength: length, maximumLength: length) {
            [weak self] data, _, _, error in
            guard let self else { return }
            if let error {
                self.close(Connection.describe(error))
                return
            }
            guard let data, data.count == length else {
                self.close("The computer closed the connection.")
                return
            }
            self.onEvent?(.frame(type, data))
            self.readHeader()
        }
    }

    static func describe(_ error: NWError) -> String {
        switch error {
        case .tls:
            return "This isn't the computer that was paired (its certificate changed)."
        case .posix(let code) where code == .ECONNREFUSED:
            return "The computer doesn't answer: is mosaic-remote serve running?"
        default:
            return error.localizedDescription
        }
    }
}
