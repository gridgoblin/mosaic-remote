import AVFoundation
import MosaicKit
import SwiftUI
import UIKit

/// Pairing: scan the QR code that `mosaic-remote serve --pair` shows on the computer,
/// or paste its link.
struct PairingView: View {
    @EnvironmentObject var model: AppModel
    var problem: String?
    @State private var cameraAllowed = AVCaptureDevice.authorizationStatus(for: .video) == .authorized
    @State private var scanning = true

    var body: some View {
        HStack(spacing: 24) {
            ZStack {
                if cameraAllowed && scanning {
                    QRScanner { text in
                        guard let link = PairingLink(text) else { return }
                        scanning = false
                        model.pair(link)
                    }
                } else {
                    RoundedRectangle(cornerRadius: 12).fill(Color.white.opacity(0.08))
                    Image(systemName: "qrcode.viewfinder").font(.system(size: 64)).foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .clipShape(RoundedRectangle(cornerRadius: 12))

            VStack(alignment: .leading, spacing: 16) {
                Text("Pair with your computer").font(.title2.bold())
                Text("On the computer, with mosaic closed, run:")
                Text("mosaic-remote serve --pair").font(.body.monospaced())
                    .padding(8).background(Color.white.opacity(0.1), in: RoundedRectangle(cornerRadius: 6))
                Text("Then point the camera at the QR code it shows. The code works for 5 minutes, once.")
                    .foregroundStyle(.secondary)
                if case .connecting = model.phase {
                    ProgressView("Connecting…")
                }
                if let problem {
                    Text(problem).foregroundStyle(.red)
                }
                HStack {
                    if !cameraAllowed {
                        Button("Use the camera") { askCamera() }.buttonStyle(.borderedProminent)
                    } else if !scanning {
                        Button("Scan again") { scanning = true }.buttonStyle(.borderedProminent)
                    }
                    Button("Paste the link") { paste() }.buttonStyle(.bordered)
                }
            }
            .frame(maxWidth: 360, alignment: .leading)
        }
        .padding(24)
        .onAppear { askCamera() }
        .onChange(of: problem) { _, _ in scanning = true }
    }

    private func askCamera() {
        AVCaptureDevice.requestAccess(for: .video) { granted in
            DispatchQueue.main.async { cameraAllowed = granted }
        }
    }

    private func paste() {
        guard let text = UIPasteboard.general.string, let link = PairingLink(text) else {
            model.message = "The clipboard has no mosaic-remote:// link."
            return
        }
        scanning = false
        model.pair(link)
    }
}

/// The camera, reading QR codes.
struct QRScanner: UIViewControllerRepresentable {
    var found: (String) -> Void

    func makeUIViewController(context: Context) -> ScannerController {
        let controller = ScannerController()
        controller.found = found
        return controller
    }

    func updateUIViewController(_ controller: ScannerController, context: Context) {
        controller.found = found
    }
}

final class ScannerController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    var found: ((String) -> Void)?
    private let session = AVCaptureSession()
    private var preview: AVCaptureVideoPreviewLayer?
    private var done = false

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        guard let camera = AVCaptureDevice.default(for: .video),
              let input = try? AVCaptureDeviceInput(device: camera),
              session.canAddInput(input) else { return }
        session.addInput(input)
        let output = AVCaptureMetadataOutput()
        guard session.canAddOutput(output) else { return }
        session.addOutput(output)
        output.setMetadataObjectsDelegate(self, queue: .main)
        output.metadataObjectTypes = [.qr]
        let preview = AVCaptureVideoPreviewLayer(session: session)
        preview.videoGravity = .resizeAspectFill
        view.layer.addSublayer(preview)
        self.preview = preview
        let session = self.session
        DispatchQueue.global(qos: .userInitiated).async { session.startRunning() }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        preview?.frame = view.bounds
        if let connection = preview?.connection {
            let angle: CGFloat = view.window?.windowScene?.interfaceOrientation == .landscapeLeft ? 180 : 0
            if connection.isVideoRotationAngleSupported(angle) {
                connection.videoRotationAngle = angle
            }
        }
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        let session = self.session
        DispatchQueue.global(qos: .userInitiated).async { session.stopRunning() }
    }

    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject],
                        from connection: AVCaptureConnection) {
        guard !done, let code = objects.first as? AVMetadataMachineReadableCodeObject,
              let text = code.stringValue, PairingLink(text) != nil else { return }
        done = true
        found?(text)
    }
}
