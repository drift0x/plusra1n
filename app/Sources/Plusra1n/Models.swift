import Foundation

/// One engine run: `./run.sh --target <board>-<build> <arguments>`.
struct EngineCall: Hashable {
    let build: String
    let arguments: [String]
}

/// A Plusra1n port target. Mirrors profiles/targets/<build>/ in the Python engine.
struct PortTarget: Identifiable, Hashable {
    let id: String          // menu id
    let version: String
    let kind: String        // what gets booted, shown under the version
    let donor: String
    let status: Status
    let engineBuild: String // build suffix of the engine target folder (board prefix comes from the phone)
    let bootCommand: [String]
    let note: String
    /// Engine runs before the boot, in order (e.g. build this test's iOS 17 kernel, then its boot bundle). Mac only.
    var prepare: [EngineCall] = []
    /// Engine runs after a successful boot (e.g. the test this card is for), on the given build folder.
    var after: [EngineCall] = []

    enum Status: String {
        case working = "Working"
        case testing = "Testing"     // works on hardware, still being tested
        case research = "Research"
        case planned = "Planned"
    }

    /// iPhone 6s Plus. iOS 16 runs fully. iOS 17 (re-hosted iPad 6 kernel, docs/research/ios17/) runs RAM-only as a ladder of
    /// kernel tests, each adding the driver groups that passed on hardware.
    static let all: [PortTarget] = [
        PortTarget(id: "21H461-full", version: "iOS 17.7.11", kind: "Full system", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20B82", bootCommand: ["boot", "ios17"],
                   note: "iOS 17 from disk1s8 with the phone's own Secure Enclave (RAM keybag, no passcode), touch, the GPU, Wi-Fi and the cellular modem. Storage stays read-only; /var is in RAM. After the boot it reads the phone's state, runs the Secure Enclave check and the credential-manager probe, then checks the modem's identity (the boot programs give iOS its factory data, so the IMEI is there from the start; only if it is missing does it bind the factory data and restart CommCenter, asking first) and saves the modem's file system to the Mac. Setup then gets as far as activation, which currently stops at FairPlay signing (-42052; docs/ios17-logs/78-baseband-plan.md 35-36). Keep tapping the screen: on this port a slept screen does not wake. Builds its kernel and boot files on the Mac first. Afterwards, never let the phone start up on its own: force reset straight into DFU.",
                   prepare: [EngineCall(build: "20B82", arguments: ["build", "ios17", "--replace"]),
                             EngineCall(build: "20B82", arguments: ["boot", "ios17", "--plan"])],
                   after: [EngineCall(build: "20B82", arguments: ["ios17-test", "diag"]),
                           EngineCall(build: "20B82", arguments: ["ios17-test", "sep-check"]),
                           EngineCall(build: "20B82", arguments: ["ios17-test", "acm-probe"]),
                           EngineCall(build: "20B82", arguments: ["ios17-test", "modem-identity"])]),
        PortTarget(id: "20B82", version: "iOS 16.1", kind: "Full system", donor: "iPad 5 (iPad6,11)", status: .working, engineBuild: "20B82",
                   bootCommand: ["boot", "ios16", "--panic-hold"],
                   note: "Not on the phone now: disk1s8 holds iOS 17, so the engine refuses this boot until iOS 16.1 is installed again. When installed it boots to the home screen (2026-11-30): SEP, encryption, touch, Wi-Fi and sound work; vibration and Bluetooth not yet."),
        PortTarget(id: "20B82-sshrd", version: "iOS 16.1", kind: "SSH ramdisk", donor: "iPad 5 (iPad6,11)", status: .working, engineBuild: "20B82",
                   bootCommand: ["boot", "ios16-sshrd"], note: "SSH ramdisk with the ported kernel. RAM only."),
        PortTarget(id: "20H392", version: "iOS 16.7.16", kind: "Full system", donor: "iPad 5 (iPad6,11)", status: .testing,
                   engineBuild: "20H392", bootCommand: ["boot", "ios16", "--panic-hold"],
                   note: "Not on the phone now: disk1s8 holds iOS 17, so the engine refuses this boot until iOS 16.7.16 is installed again. Experimental full port (20H392): kernel hardware-verified; rootfs includes NR1/TH1/SC3 dyld, Wi-Fi firmware and CM1/CL1 locationd patches."),
        PortTarget(id: "20H392-sshrd", version: "iOS 16.7.16", kind: "SSH ramdisk", donor: "iPad 5 (iPad6,11)", status: .testing,
                   engineBuild: "20H392", bootCommand: ["boot", "ios16-sshrd"],
                   note: "SSH ramdisk with the ported iOS 16.7.16 kernel. RAM only."),
        PortTarget(id: "21H461-full-install", version: "iOS 17.7.11", kind: "Update boot programs", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20H392", bootCommand: ["boot", "ios16-sshrd"],
                   note: "Boots the iOS 16 SSH ramdisk, checks the iOS 17 system on disk1s8 read-only, then reinstalls the iOS 17 boot programs (launchd, earlyboot, SEP, keybag, modem file system) after you confirm, and rebuilds the boot files on the Mac. Writes only those files. With the current earlyboot every modem boot gives iOS its factory data by itself (the IMEI fix) and the RAM /var grows to 768 MB.",
                   after: [EngineCall(build: "21H461", arguments: ["install17", "check"]),
                           EngineCall(build: "21H461", arguments: ["install17", "patches"]),
                           EngineCall(build: "20B82", arguments: ["build", "ios17", "--replace"])]),
        PortTarget(id: "21H461-reinstall", version: "iOS 17.7.11", kind: "Install everything (after a restore)", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20H392", bootCommand: ["boot", "ios16-sshrd"],
                   note: "One SSH-ramdisk session that puts the whole current iOS 17 setup on a phone freshly restored to iOS 15.8.8: a new xART backup, modem file-system copy and copy of the phone's own modem firmware (each asks before it replaces the old baseline), then the iOS 17 system, boot programs, GPU driver, display and keyboard fixes, Wi-Fi files, modem patch, modem block and that modem firmware, each step asking before it writes, then a final check and the boot files. It downloads the iOS 17 files on the Mac first. Before it, on the Install screen, run Prepare firmware, Build kernel, Boot stock ramdisk, Capture device files and Build installer ramdisk once with iOS 16.1 selected (the iOS 17 boot files are built on its records and its ticket) and once with iOS 16.7.16 selected (its ramdisk writes iOS 17), plus Make room on a 16 GB phone; the iOS 16 install itself is not needed. Never use on a phone that wasn't just restored.",
                   prepare: [EngineCall(build: "21H461", arguments: ["prepare-install17"])],
                   after: [EngineCall(build: "20B82", arguments: ["ios17-test", "sep-capture"]),
                           EngineCall(build: "20B82", arguments: ["ios17-test", "sep-backup", "--rebaseline"]),
                           EngineCall(build: "20B82", arguments: ["ios17-test", "bbfs-capture", "--pin"]),
                           EngineCall(build: "20B82", arguments: ["ios17-test", "baseband-fw-capture", "--pin"]),
                           EngineCall(build: "21H461", arguments: ["install17", "all"]),
                           EngineCall(build: "21H461", arguments: ["install17", "gpu"]),
                           EngineCall(build: "21H461", arguments: ["install17", "prox"]),
                           EngineCall(build: "21H461", arguments: ["install17", "keyboard"]),
                           EngineCall(build: "21H461", arguments: ["install17", "wifi"]),
                           EngineCall(build: "21H461", arguments: ["install17", "modem-vendor"]),
                           EngineCall(build: "21H461", arguments: ["install17", "modem-block"]),
                           EngineCall(build: "21H461", arguments: ["install17", "baseband-fw"]),
                           EngineCall(build: "21H461", arguments: ["install17", "check"]),
                           EngineCall(build: "20B82", arguments: ["build", "ios17", "--replace"])]),
        PortTarget(id: "21H461-gpu-install", version: "iOS 17.7.11", kind: "Install GPU driver", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20H392", bootCommand: ["boot", "ios16-sshrd"],
                   note: "Boots the iOS 16 SSH ramdisk, checks the iOS 17 system on disk1s8 read-only, then adds the A9 GPU driver folder (AGXMetalA9.bundle) after you type the confirmation. Writes only that folder. Then rebuilds the iOS 17 boot files on the Mac so the next full-system boot trusts it.",
                   after: [EngineCall(build: "21H461", arguments: ["install17", "check"]),
                           EngineCall(build: "21H461", arguments: ["install17", "gpu"]),
                           EngineCall(build: "20B82", arguments: ["build", "ios17", "--replace"])]),
        PortTarget(id: "21H461-gpu-remove", version: "iOS 17.7.11", kind: "Remove GPU driver", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20H392", bootCommand: ["boot", "ios16-sshrd"],
                   note: "Boots the iOS 16 SSH ramdisk and removes the A9 GPU driver folder from disk1s8 after you confirm (nothing else is touched), then rebuilds the iOS 17 boot files on the Mac.",
                   after: [EngineCall(build: "21H461", arguments: ["install17", "check"]),
                           EngineCall(build: "21H461", arguments: ["install17", "gpu-remove"]),
                           EngineCall(build: "20B82", arguments: ["build", "ios17", "--replace"])]),
        PortTarget(id: "21H461-sshrd", version: "iOS 17.7.11", kind: "SSH ramdisk", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "iOS 17's own restore userland with SSH and the RAM-only driver set (power, charging, storage read-only, GPU/Metal, display, panel, backlight); no touch or Secure Enclave on this ramdisk (the full system has both). RAM only. Builds its kernel and boot files on the Mac first (3–5 minutes).",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d5b"])),
        PortTarget(id: "20H392-kernel", version: "iOS 16.7.16", kind: "Kernel test", donor: "iPad 5 (iPad6,11)", status: .working,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-20H392"],
                   note: "The 16.1 ramdisk with only the 16.7.16 kernel swapped in. Hardware-verified booting on iPhone 6s Plus (RAM only)."),
        PortTarget(id: "20H392-nokpp", version: "iOS 16.7.16", kind: "Kernel test, no KPP", donor: "iPad 5 (iPad6,11)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-20H392nk"],
                   note: "The 16.7.16 kernel test with the KPP monitor removed (kernel otherwise unchanged). RAM only. Checks whether the phone runs fine without KPP, which cellular needs (more room for drivers)."),
        PortTarget(id: "21H461-u16", version: "iOS 17.7.11", kind: "Kernel test · iOS 16 userland", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "The iOS 17 kernel with the iOS 16.1 ramdisk's userland (the first SSH boot, 2026-12-04). RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "16"])),
        PortTarget(id: "21H461-ssh", version: "iOS 17.7.11", kind: "Kernel test · SSH", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "iOS 17's own userland with SSH over USB (passed 2026-12-04). The power, storage, GPU and display drivers stay off. RAM only. Builds its kernel and boot files on the Mac first (a few minutes; macOS may ask for your password once).",
                   prepare: PortTarget.ios17Prepare(["--userland", "17"])),
        PortTarget(id: "21H461-power", version: "iOS 17.7.11", kind: "Kernel test · power", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Adds the phone's power chip, Lightning port, charger chip and battery gauge, and charging from the Mac (60-minute run passed 2026-12-04). RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging"])),
        PortTarget(id: "21H461-link", version: "iOS 17.7.11", kind: "Kernel test · storage link", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Power drivers plus the storage link, with the storage driver held: the phone's storage is invisible. Used by the Secure Enclave test. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e1"])),
        PortTarget(id: "21H461-storage", version: "iOS 17.7.11", kind: "Kernel test · storage (read-only)", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Adds the storage link and shows the phone's storage read-only (passed 2026-12-04). Settings memory, the security area and all file-system writes stay held. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2"])),
        PortTarget(id: "21H461-gpu-kernel", version: "iOS 17.7.11", kind: "Kernel test · GPU kernel only", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "The A9 GPU kernel driver without the Metal shims (the 2026-12-04 GPU kernel boot). RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu"])),
        PortTarget(id: "21H461-gpu", version: "iOS 17.7.11", kind: "Kernel test · GPU", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Adds the phone's A9 GPU driver with the Metal shims (Metal test passed 30/0 on 2026-12-05). RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims"])),
        PortTarget(id: "21H461-d0", version: "iOS 17.7.11", kind: "Kernel test · display 0 · backlight held", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "GPU kernel with the backlight driver held. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d0"])),
        PortTarget(id: "21H461-d1a", version: "iOS 17.7.11", kind: "Kernel test · display 1 · power chip", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Adds the display power chip driver (Chestnut); panel, touch and backlight held. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d1a"])),
        PortTarget(id: "21H461-d1", version: "iOS 17.7.11", kind: "Kernel test · display 2 · panel added", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Adds the panel driver (Pinot), held so it can't start. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d1"])),
        PortTarget(id: "21H461-d2", version: "iOS 17.7.11", kind: "Kernel test · display 3 · A9 code", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Adds the grafted A9 display blocks; the display driver still held. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d2"])),
        PortTarget(id: "21H461-d3", version: "iOS 17.7.11", kind: "Kernel test · display 4 · panel held", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "The display driver runs; panel and backlight drivers held. The configuration for colour bands and the splash. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d3"])),
        PortTarget(id: "21H461-d4", version: "iOS 17.7.11", kind: "Kernel test · display 5 · panel runs", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Adds the running panel driver (Pinot). RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d4"])),
        PortTarget(id: "21H461-d5", version: "iOS 17.7.11", kind: "Kernel test · display 6 · backlight", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Releases the backlight driver (it waits for NVRAM, which stays off). RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d5"])),
        PortTarget(id: "21H461-display", version: "iOS 17.7.11", kind: "Kernel test · display (all drivers)", donor: "iPad 6 (iPad7,5)", status: .testing,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Everything above plus the display, panel and backlight drivers (all running 2026-12-06; iOS 17 has drawn images on this screen). Touch is not ported yet. RAM only. Builds its kernel and boot files first.",
                   prepare: PortTarget.ios17Prepare(["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d5b"])),
        PortTarget.ios17Test(id: "t17-metal-blit", kind: "Test · GPU Metal (blit)",
                             note: "Boots the iOS 17 GPU kernel, then runs the Metal test: copies through GPU memory (passed 2026-12-05).",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims"], test: ["gpu", "--mode", "blit"]),
        PortTarget.ios17Test(id: "t17-metal-compile", kind: "Test · GPU Metal (compile + compute)",
                             note: "Boots the iOS 17 GPU kernel, then runs the full Metal test: compiles a shader on the phone and runs it (30/0 on 2026-12-05).",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims"], test: ["gpu", "--mode", "compile"]),
        PortTarget.ios17Test(id: "t17-display-probe", kind: "Test · display probe",
                             note: "Boots the iOS 17 display kernel (panel held) and reads the display's state without drawing.",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d3"], test: ["display", "--mode", "probe"]),
        PortTarget.ios17Test(id: "t17-display-bands", kind: "Test · colour bands",
                             note: "Boots the iOS 17 display kernel (panel held) and shows colour test bands on the screen.",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d3"], test: ["display", "--mode", "swap", "--pattern", "bands", "--wait-mode", "1"]),
        PortTarget.ios17Test(id: "t17-splash", kind: "Test · splash screen",
                             note: "Boots the iOS 17 display kernel (panel held) and shows the plusra1n iOS 17 splash on the screen.",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e2", "--gpu", "--gpu-shims", "--display", "d3"], test: ["display", "--mode", "swap", "--pattern", "splash", "--wait-mode", "1"]),
        PortTarget.ios17Test(id: "t17-battery", kind: "Test · battery reading",
                             note: "Boots the iOS 17 power kernel and reads the battery gauge (temperature, voltage, current, charge).",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging"], test: ["battery"]),
        PortTarget.ios17Test(id: "t17-charge", kind: "Test · charging monitor",
                             note: "Boots the iOS 17 power kernel and runs the attended 60-minute charging monitor; it stops by itself at its limits. Stay with the phone.",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging"], test: ["charge"]),
        PortTarget(id: "t17-sep-1", version: "iOS 16.1", kind: "SEP test 1 · capture", donor: "iPad 5 (iPad6,11)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd"],
                   note: "Secure Enclave test, step 1 of 3: boots the iOS 16.1 SSH ramdisk and copies xART and the Secure Enclave software to the Mac, read-only.",
                   after: [EngineCall(build: "20B82", arguments: ["ios17-test", "sep-capture"])]),
        PortTarget(id: "t17-sep-2", version: "iOS 17.7.11", kind: "SEP test 2 · run (RAM xART + probe)", donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: "Boots iOS 17 with the storage invisible (E1), builds a RAM copy of xART, starts the phone's own Secure Enclave (asks first) and, once it is up, runs the credential-manager probe. 2026-12-11/12: the SEP comes up; the probe showed the iOS 17 kernel needs ACM-V0 (78 sections 24-26). RAM only; nothing is written to the phone's storage.",
                   prepare: [EngineCall(build: "21H461", arguments: ["ios17-kernel", "--trailer", "monitor16", "--fb-ladder", "--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e1"]),
                             EngineCall(build: "20B82", arguments: ["build", "ios16-sshrd", "--kernel-from", "{board}-21H461", "--replace", "--keep-sep-node"]),
                             EngineCall(build: "20B82", arguments: ["ios17-test", "import"])],
                   after: [EngineCall(build: "20B82", arguments: ["ios17-test", "sep-ram"])]),
        PortTarget.ios17Test(id: "t17-sep-handshake", kind: "SEP test · handshake only",
                             note: "Boots iOS 17 with the storage invisible and only asks the phone's own Secure Enclave to start (no xART, no keys). Tried 2026-12-10: the SEP asks for xART, which this test withholds on purpose, and the kernel panics (the RAM xART test replaced it). Asks before it contacts the Secure Enclave.",
                             kernel: ["--userland", "17", "--pmu", "--sn2400", "--charging", "--pcie", "e1"], test: ["sep-handshake"]),
        PortTarget(id: "t17-sep-stock", version: "iOS 15.8.8", kind: "SEP test · stock 15.8.8 baseline", donor: "stock", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot-stock-sshrd", "--no-storage"],
                   note: "Boots the phone's own stock 15.8.8 ramdisk with its storage hidden, builds a RAM xART, starts the Secure Enclave (asks first) and runs the credential-manager probe: the reference the iOS 17 kernel is compared against (2026-12-12: answers here; 78 section 23). RAM only.",
                   prepare: [EngineCall(build: "20B82", arguments: ["boot-stock-sshrd", "--no-storage", "--plan"])],
                   after: [EngineCall(build: "20B82", arguments: ["ios17-test", "sep-ram-stock"])]),
        PortTarget(id: "t17-sep-3", version: "iOS 16.1", kind: "SEP test 3 · check", donor: "iPad 5 (iPad6,11)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd"],
                   note: "Secure Enclave test, step 3 of 3: boots the iOS 16.1 SSH ramdisk and checks, read-only, that xART and NVRAM are unchanged since step 1.",
                   after: [EngineCall(build: "20B82", arguments: ["ios17-test", "sep-verify"])]),
    ]

    var name: String { "\(version) \(kind.lowercased())" }

    /// Build this test's iOS 17 kernel (with the given driver options), then its kernel-swap boot bundle.
    /// `{board}` becomes the phone's board (n66ap / n66map) when the app runs it.
    /// An iOS 17 test card: build the kernel, import the private test files (skipped when already imported), boot, then run
    /// `ios17-test <test>`.
    static func ios17Test(id: String, kind: String, note: String, kernel: [String], test: [String]) -> PortTarget {
        PortTarget(id: id, version: "iOS 17.7.11", kind: kind, donor: "iPad 6 (iPad7,5)", status: .research,
                   engineBuild: "20B82", bootCommand: ["boot", "ios16-sshrd", "--kernel-from", "n66ap-21H461"],
                   note: note + " RAM only; nothing is written to the phone's storage.",
                   prepare: ios17Prepare(kernel) + [EngineCall(build: "20B82", arguments: ["ios17-test", "import"])],
                   after: [EngineCall(build: "20B82", arguments: ["ios17-test"] + test)])
    }

    static func ios17Prepare(_ options: [String]) -> [EngineCall] {
        [EngineCall(build: "21H461", arguments: ["ios17-kernel", "--trailer", "monitor16", "--fb-ladder"] + options),
         EngineCall(build: "20B82", arguments: ["build", "ios16-sshrd", "--kernel-from", "{board}-21H461", "--replace"])]
    }

    /// Kernel tests: RAM-only experiments, listed apart from the everyday boots.
    var isExperiment: Bool { kind.hasPrefix("Kernel test") || kind.hasPrefix("Test ·") || kind.hasPrefix("SEP test") }
    /// The iOS 17 kernel bring-up ladder (power, storage, GPU, display steps): kept, but folded away in the picker.
    var isKernelStep: Bool { kind.hasPrefix("Kernel test") }

    /// Engine target folder for the detected board, e.g. n66ap-20H392 (Samsung) or n66map-20H392 (TSMC).
    func engineTarget(board: String) -> String { "\(board.lowercased())-\(engineBuild)" }
}

/// What the Mac can currently see over USB.
enum DeviceState: Equatable {
    case none
    case normal(name: String, version: String)
    case recovery
    case dfu
    case booting(step: String)

    var title: String {
        switch self {
        case .none: return "No iPhone connected"
        case .normal(let name, _): return name
        case .recovery: return "Recovery mode"
        case .dfu: return "DFU mode — ready"
        case .booting: return "Booting…"
        }
    }

    var detail: String {
        switch self {
        case .none: return "Plug in your iPhone 6s Plus (iPhone8,2)"
        case .normal(_, let version): return "Running \(version) · put it in DFU to boot"
        case .recovery: return "Enter DFU mode to continue"
        case .dfu: return "checkm8-ready · iPhone8,2"
        case .booting(let step): return step
        }
    }

    var symbol: String {
        switch self {
        case .none: return "iphone.slash"
        case .normal: return "iphone"
        case .recovery: return "exclamationmark.triangle"
        case .dfu: return "bolt.horizontal.circle"
        case .booting: return "arrow.triangle.2.circlepath"
        }
    }

    var isReady: Bool { self == .dfu }
}

/// One step of the install pipeline (WORKFLOW.md order).
struct InstallStep: Identifiable, Hashable {
    let id: String              // run.sh command it maps to
    let title: String
    let detail: String
    let needsPhone: Bool
    var stage: String = ""          // state.json stage the engine records when this step completes
    var repeatable = false          // boots: never "done", they show when they last ran
    /// Ramdisk this step runs on ("stock" or "target"); the app boots it first when it isn't running.
    var ramdisk: String? = nil
    var state: StepState = .pending

    /// The pipeline step that boots a given ramdisk.
    static func bootStepID(for ramdisk: String) -> String { ramdisk == "stock" ? "boot-stock-sshrd" : "boot ios16-sshrd" }
    var lastRun: Date?

    enum StepState: Hashable {
        case pending, running, done
        case failed(String)
    }
}

extension InstallStep {
    /// The A9 (N66) flow as run on 2026-11-30. Each id is the run.sh command line.
    static let pipeline: [InstallStep] = [
        InstallStep(id: "prepare", title: "Prepare firmware", detail: "Verify and extract the pinned IPSWs", needsPhone: false, stage: "resources"),
        InstallStep(id: "kernel-build --through NT7 --package", title: "Build kernel", detail: "Rebuild the ported kernel stage by stage", needsPhone: false, stage: "kernel"),
        InstallStep(id: "boot-stock-sshrd", title: "Boot stock ramdisk", detail: "iOS 15.8.8 SSH ramdisk over DFU (RAM only)", needsPhone: true, stage: "boot-stock-sshrd", repeatable: true),
        InstallStep(id: "capture", title: "Capture device files", detail: "SEP, ticket and N66 hardware resources", needsPhone: true, stage: "capture", ramdisk: "stock"),
        InstallStep(id: "build ios16-sshrd --replace", title: "Build installer ramdisk", detail: "Builds the installer ramdisk on the Mac (no phone needed)", needsPhone: false, stage: "build-ios16-sshrd"),
        InstallStep(id: "build ios16 --replace", title: "Build boot bundle", detail: "Full-system boot files for disk1s8", needsPhone: false, stage: "build-ios16"),
        InstallStep(id: "confirm", title: "Confirm prerequisites", detail: "You type each confirmation (valid 24 h)", needsPhone: false, stage: "confirmation"),
        InstallStep(id: "boot ios16-sshrd", title: "Boot installer ramdisk", detail: "iOS 16 SSH ramdisk for the selected version (RAM only)", needsPhone: true, stage: "boot-ios16-sshrd", repeatable: true),
        InstallStep(id: "install reclaim-stock-system", title: "Make room (16 GB phones)",
                    detail: "Only if iOS 16 doesn't fit: removes the stock iOS 15 system (asks first). Skipped on bigger phones",
                    needsPhone: true, stage: "reclaim-stock-system", ramdisk: "target"),
        InstallStep(id: "install all", title: "Install to disk1s8", detail: "Writes the new system volume and stages the iOS 16 Apple apps", needsPhone: true, stage: "install-preboot", ramdisk: "target"),
        InstallStep(id: "install finalize", title: "Finalize", detail: "Disable the stock kernelcache (kept as .bak)", needsPhone: true, stage: "install-finalize", ramdisk: "target"),
        InstallStep(id: "install system-role-placeholder", title: "System placeholder volume",
                    detail: "Empty System-role volume so iOS finds its boot container (only if the stock System was removed)",
                    needsPhone: true, stage: "system-role-placeholder", ramdisk: "target"),
        InstallStep(id: "install backboardd-proximity-patch", title: "Display fix",
                    detail: "Patches backboardd for the 6s Plus proximity sensor; the original is kept",
                    needsPhone: true, stage: "system-patch-backboardd-proximity", ramdisk: "target"),
        InstallStep(id: "install virtualaudio-haptics-patch", title: "Haptics fix",
                    detail: "Partial: the audio plug-in accepts the Taptic Engine again; vibration still needs work. Original kept",
                    needsPhone: true, stage: "system-patch-virtualaudio-haptics", ramdisk: "target"),
        InstallStep(id: "boot ios16 --panic-hold", title: "First boot", detail: "Complete Setup Assistant with no passcode", needsPhone: true, stage: "boot-ios16", repeatable: true),
    ]
}

/// Optional, reversible add-ons. Each installs with backups and can be removed.
struct Extra: Identifiable, Hashable {
    let id: String
    let title: String
    let detail: String
    let symbol: String
    var available: Bool
    var enabled: Bool = false
    /// Options the user picks before enabling (TrollStore: which app hosts the helper). Empty = no picker.
    var choices: [String] = []
    var choice: String? = nil
    var choiceLabel: String = ""
}

extension Extra {
    #if arch(x86_64)
    static let intelMac = true
    #else
    static let intelMac = false
    #endif

    static let all: [Extra] = [
        Extra(id: "assistive-touch", title: "AssistiveTouch",
              detail: Extra.intelMac ? "Floating Home button. Apple Silicon only for now (its bundled libraries aren't built for Intel yet)."
                                     : "Floating Home button, handy if the physical one acts up on the port.",
              symbol: "circle.circle", available: !Extra.intelMac),
        Extra(id: "trollstore", title: "TrollStore helper",
              detail: "Persistence helper installed into the app you pick; its original is kept as a .bak. Boot the iOS 16 SSH ramdisk first, then boot iOS and open that app.",
              symbol: "shippingbox", available: true,
              choices: ["Tips", "Stocks", "Weather", "Measure", "Compass", "Voice Memos"], choice: "Tips", choiceLabel: "Host app"),
        Extra(id: "jailbreak", title: "Jailbreak (checkm8)", detail: "Rootful Procursus bootstrap, Sileo and ElleKit on the port's system volume. Backed up first; uninstall removes it.", symbol: "lock.open", available: false),
        Extra(id: "hactivate", title: "Activation bypass (hacktivation)",
              detail: "Gets the iOS 17 port past the activation screen to the home screen when it can't activate with Apple. Flips Apple's own factory hactivation flag in mobileactivationd (short-circuits the activation state to Activated). Boot the iOS 16 SSH ramdisk first; after it, rebuild the iOS 17 boot (Full system) and reboot. It's a LOCAL bypass, not real activation: iMessage/FaceTime, push and the App Store still won't work. The original is kept and the switch removes it.",
              symbol: "lock.open.laptopcomputer", available: true),
        Extra(id: "ssh", title: "Full-system SSH", detail: "Keep root SSH over USB enabled after install.", symbol: "terminal", available: true),
    ]
}

/// One transplant row from `run.sh survey` (survey.json).
struct SurveyRow: Identifiable, Hashable {
    var id: String { stage }
    let stage: String
    let driver: String
    let slot: String
    let verdict: Verdict

    enum Verdict: String {
        case portable = "Portable"
        case native = "Native"
        case newSlot = "New slot"
        case blocked = "Blocked"
        case unknown = "Not surveyed"
    }
}

struct LogLine: Identifiable, Hashable {
    let id = UUID()
    let date = Date()
    let text: String
    let tone: Tone

    enum Tone { case info, success, warning, error, trace }   // trace: engine command lines, not shown in the Log
}

/// One line of the live phone console (the phone's kernel log, i.e. the verbose text on its screen).
struct ConsoleLine: Identifiable, Hashable {
    let id = UUID()
    var date = Date()
    let text: String
    let kind: Kind

    enum Kind: Hashable { case kernel, partial, status }
}

/// What the engine's `console --format app` sends.
enum ConsoleRecord: Equatable {
    case line(String)
    case partial(String)                    // the last line, cut off when the phone stopped answering
    case status(state: String, text: String)

    /// Parses one record line (`K<TAB>…`, `P<TAB>…`, `S<TAB>state<TAB>…`); other output is ignored.
    static func parse(_ raw: String) -> ConsoleRecord? {
        let fields = raw.split(separator: "\t", maxSplits: 2, omittingEmptySubsequences: false).map(String.init)
        guard fields.count >= 2 else { return nil }
        switch fields[0] {
        case "K": return .line(fields.dropFirst().joined(separator: "\t"))
        case "P": return .partial(fields.dropFirst().joined(separator: "\t"))
        case "S" where fields.count == 3: return .status(state: fields[1], text: fields[2])
        default: return nil
        }
    }
}

enum ConsoleState: Equatable { case off, waiting, live }

/// Where the Console's lines come from: the app's own session, or a session file written by the engine
/// (for example one started from the terminal).
enum ConsoleSource: Equatable { case none, app, file(URL) }

/// Reads the engine's saved console file format: `### HH:MM:SS state: text` status lines, `[partial] text`
/// for a cut-off last line, anything else is a console line.
enum ConsoleFileFormat {
    static func parse(_ raw: String) -> (ConsoleRecord, time: String?)? {
        if raw.hasPrefix("### ") {
            let body = raw.dropFirst(4)
            let parts = body.split(separator: " ", maxSplits: 1).map(String.init)
            guard parts.count == 2, let colon = parts[1].range(of: ": ") else { return nil }
            let state = String(parts[1][..<colon.lowerBound])
            return (.status(state: state, text: String(parts[1][colon.upperBound...])), parts[0])
        }
        if raw.hasPrefix("[partial] ") { return (.partial(String(raw.dropFirst(10))), nil) }
        return (.line(raw), nil)
    }
}

/// When and where the phone stopped answering during a console session.
struct ConsoleLoss: Equatable {
    let date: Date
    let lastLine: String
}

/// The stages of a tethered boot, ticked off from the engine's output.
struct BootStage: Identifiable, Hashable {
    let id: String
    let title: String
    let markers: [String]     // any of these in an engine line means this stage has started

    static let all: [BootStage] = [
        BootStage(id: "exploit", title: "Unlocking the bootrom (checkm8)", markers: ["gaster"]),
        BootStage(id: "bootloaders", title: "Sending bootloaders", markers: ["iBSS.img4", "iBEC.img4"]),
        BootStage(id: "firmware", title: "Sending device tree and firmware", markers: ["devicetree.img4", "trustcache.img4", "sep.img4", "ramdisk.img4"]),
        BootStage(id: "kernel", title: "Starting the kernel", markers: ["kernelcache.img4", "bootx"]),
        BootStage(id: "handoff", title: "Handing over to iOS", markers: ["commands sent", "Boot commands sent", "SSH over USB works"]),
    ]
}

/// DFU button timing for the iPhone 6s Plus, by the state the phone starts in. One place: the DFU guide, the Boot
/// screen and Install all read it. 2026-11-30: from normal iOS 8 s + 8 s worked every time; from Recovery mode
/// 8 s + 5 s failed repeatedly and 10 s + 15 s worked.
struct DFUTiming {
    let holdBoth: Int        // Side + Home together
    let holdHome: Int        // then Home only
    static let getReady = 3  // seconds to get fingers on the buttons

    static let fromNormal = DFUTiming(holdBoth: 8, holdHome: 8)
    static let fromRecovery = DFUTiming(holdBoth: 10, holdHome: 15)

    var isRecovery: Bool { holdHome == DFUTiming.fromRecovery.holdHome }

    var summary: String { "hold Side + Home \(holdBoth) s, then only Home \(holdHome) s" }
    var total: Int { DFUTiming.getReady + holdBoth + holdHome }
}


/// Repair of Apple's removable apps (Tips, Stocks, Calendar…) on phones installed before the installer staged the 16.1
/// builds. Read from the engine's state.json record `install-replaced-apps`.
struct AppRepairStatus: Equatable {
    var replaced: [String] = []      // bundle names, e.g. "Tips.app"
    var at: Date? = nil
    var stagedAtInstall = false      // install staged the 16.1 apps (install-staged-apps), so the first boot handles it
    var repaired: Bool { at != nil }

    /// Apps the iPad 16.1 image has no build of: they keep their iOS 15 version.
    static let noBuild = ["Calculator", "Compass", "Watch"]

    /// Friendly names for bundle folders.
    static func name(_ bundle: String) -> String {
        let base = bundle.hasSuffix(".app") ? String(bundle.dropLast(4)) : bundle
        let map = ["MobileCal": "Calendar", "MobileMail": "Mail", "MobileNotes": "Notes", "MobileStore": "iTunes Store",
                   "MobileTimer": "Clock", "VoiceMemos": "Voice Memos", "SequoiaTranslator": "Translate",
                   "AppleTV": "TV", "FindMy": "Find My", "Books": "Books"]
        return map[base] ?? base
    }
}


/// `run.sh ramdisk-status`: can a ramdisk repair run right now?
struct RamdiskReadiness: Equatable {
    enum State: String { case checking, ready, noPhone = "no-phone", notRamdisk = "not-ramdisk", stuck, busy, unknown }
    var state: State = .unknown
    var detail: String = ""
    var ready: Bool { state == .ready }
}
