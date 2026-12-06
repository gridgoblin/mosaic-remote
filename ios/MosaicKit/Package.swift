// swift-tools-version:6.0
// The app's protocol code, without UI: framing, the state, video and sound frames,
// H.264 byte work, the pairing link. Tested with `swift test`.

import PackageDescription

let package = Package(
    name: "MosaicKit",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [.library(name: "MosaicKit", targets: ["MosaicKit"])],
    targets: [
        .target(name: "MosaicKit", swiftSettings: [.swiftLanguageMode(.v5)]),
        .testTarget(name: "MosaicKitTests", dependencies: ["MosaicKit"],
                    swiftSettings: [.swiftLanguageMode(.v5)]),
    ]
)
