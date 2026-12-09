# 28-gpudisp boot (e3 + GPU + display d5b kernel 45bcf581) - 2026-12-07 ET
DFU 14:27:00; boot rc=0 14:27:39; USB +0 Recovery, +2 none, +25 iOS. Watcher ran full 423 s.
SSH: alive +0..+29; dead +40..+64; alive +69 to end (+423) and later probes (14:36).
/var: 1% (+4) 26% (+19) 32% (+72) 41% (+145) 42% (+294..+378). Never full.
ioreg: disp0 -> AppleMobileADBE0; sgx -> AGXAcceleratorG5P_C0 (+AGXFirmwareKextG5P); backlight -> AppleARMBacklight; lcd -> ApplePinotLCD; display-pmu -> Chestnut; LM3539 x2 unchanged.
User clients, all IOUserClientCreator "pid 67, backboardd": 3x IOMobileFramebufferUserClient, AGXDeviceUserClient, IOSurfaceRootUserClient.
backboardd pid 67: xpcproxy 11:27:59 PST -> running 11:28:30 (31 s); never exited. Stackshot 11:36:19 PST: 19 threads, NEW com.apple.coreanimation.display.primary + frameinfo.primary (27-bbd had only wireless0-4); all waiting.
SpringBoard: pid 36 SIGKILL by backboardd after 50 s (11:28:49); pid 176 running since, alive at 11:36. No SIGABRT loop. Stuck: ControlCenter.ModuleRepository thread in mach_msg receive; frontboard.repositorymanager.init waits on its lock. 0.34 s CPU.
pkd SIGABRT loop (~40 s): NSException in -[PKDAnnotationStore containerURL] <- initWithDatabase. lsd SIGABRT loop (~40 s) in CoreServices launchservices.defaults queue.
AGX: kernel personality MetalPluginName AGXMetalA9 / AGXA9Device; disk has only AGXMetalA10.bundle.
Other: iomfb_fdr_loader exit(1) after 40.9 s; cryptexd SIGSEGV loop (throttled); bluetoothd exit(1) loop; DumpPanic SIGTRAP; no panic.
