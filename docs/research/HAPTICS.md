# Haptics (Taptic Engine) on the 16.x port — off-device analysis, part 3

**Date:** 2026-12-02. Static analysis only (phone offline). Inputs: the iPad 5 and iPhone 8 (`iPhone10,1`, D20)
16.7.16 system images, and the phone's captured 15.8.8 `Tunings/N66`.

## Where things stood (PORTING_NOTES, 2026-11-30, part 2)
With `virtualaudio-haptics` applied, mediaserverd adds the Actuator HAL device and lists port `Actuator`, but nothing
vibrates: `FigVibratorPlayVibrationWithDictionary` → `-16490` because the vibrator is only created when a HAL device
with UID **`VirtualAudioDevice_Actuator`** exists, and VirtualAudio never creates it (a `StandardUtilities.h:324
Precondition failure (:73)` follows the Default device). Part 2 guessed "this is the iPad build of VirtualAudio".

## Correction: the plug-in is the same on iPhone and iPad
`VirtualAudio.plugin/VirtualAudio` is **byte-identical** in the iPhone 8 and iPad 5 16.7.16 images
(sha256 `9a0ad619…2eb8ff`). There is no "phone build". What differs is **data**: the per-board tuning folders.

## What an actuator-capable iPhone ships that the port doesn't
| file (iPhone 8, `Library/Audio/Tunings/D20/`) | role | port (N66) |
|---|---|---|
| `VAD/d20_actuator_general.austrip` | DSP strip for the actuator device: `AUHapticsProtection` (actuator over-drive protection, tuned per model) + `AUVolume` | **missing** |
| `Haptics/hapticengineconfig.plist` | CoreHaptics engine: waveform layers, `RootFreq 150` Hz | **missing** |
| `ButtonHaptics/buttonhapticsconfig.plist` | Home/side-button click haptics | **missing** |
| — | — | `VibeEngine/vibeengineconfig.plist` (iOS 15 6s Plus closed-loop actuator control: mass 2.6 g, resonance 100–200 Hz, power limit 2) |

The iPad has none of the three (it has no Taptic Engine). The phone's 15.8.8 had none either: iOS 15 drove the 6s
Plus Taptic through VibeEngine, a different format (closed-loop calibration) that does **not** translate mechanically
into the iOS 16 CoreHaptics/actuator-DSP files.

In the plug-in (`RoutingSettings_Aspen.cpp`, the same function as the `virtualaudio-haptics` jump table), the actuator
DSP name is built as `<board>_actuator_general`; if the file isn't there the DSP setup is skipped rather than failing
outright. Which virtual devices get instantiated at all (including `VirtualAudioDevice_Actuator`, mapped from its
type at `0x20888c`) is decided further upstream by the routing configuration; that part was not traced.

## Candidate experiment (not built: needs the owner's OK)
Install the three iPhone 8 files for N66 (`n66_actuator_general.austrip`, `Haptics/`, `ButtonHaptics/`), boot, and
check for `VirtualAudioDevice_Actuator` and a ring-switch vibration.

**Risk:** `AUHapticsProtection` and the haptic waveforms are tuned for the iPhone 8's actuator, not the first-generation
6s Plus Taptic. The waveforms' 150 Hz root sits inside the 6s Plus resonance window (100–200 Hz), and the CS35L19 amp
keeps its own limits in the kernel driver, but protection parameters for the wrong actuator could under- or
over-drive it. Low but non-zero hardware risk, so this stays off by default and needs explicit approval.

Reference copies (sha256): `d20_actuator_general.austrip` `bfb55ca9…3bce`, `hapticengineconfig.plist`
`521fc583…597a`, `buttonhapticsconfig.plist` `50f0767b…562b` (all from `iPhone_4.7_P3_16.7.16_20H392`, `087-86684-044.dmg`).

## Before trying it: one cheap on-device check
On the booted system, `log show`/`idevicesyslog | grep -iE 'actuator|VirtualAudio|Precondition'` right after
`killall mediaserverd`, to see whether the precondition failure names the actuator strip. If it does, the experiment
above is well-aimed; if not, trace the routing configuration that lists which virtual devices to create.
