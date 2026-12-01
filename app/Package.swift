// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "Plusra1n",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "Plusra1n",
            path: "Sources/Plusra1n"
        )
    ]
)
