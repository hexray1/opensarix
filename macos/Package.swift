// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "SarixCompanion",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .executable(name: "SarixCompanion", targets: ["SarixCompanion"])
    ],
    targets: [
        .target(name: "SarixCompanionCore"),
        .executableTarget(
            name: "SarixCompanion",
            dependencies: ["SarixCompanionCore"]
        ),
        .testTarget(
            name: "SarixCompanionCoreTests",
            dependencies: ["SarixCompanionCore"]
        )
    ]
)
