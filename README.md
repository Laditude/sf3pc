# SF3PC

A native Windows version of Shining Force III, made from your own discs. Scenarios 1, 2 and 3 play in one program, one at a time or together in story order. The same app also builds disc images for the Sega Saturn.

**[Download the latest release](https://github.com/Laditude/sf3pc/releases/latest)**. This is an early test version: keep copies of saves you care about.

## What you need

- Windows 10 or 11, 64-bit, and a graphics card with Direct3D 12 or Vulkan.
- Your own disc images (`.cue`, `.bin` or `.iso`):

  | Disc | Version |
  |---|---|
  | Scenario 1 | US release, MK-81383, version 1.001 |
  | Scenario 2 | Japanese Rev A, GS-9188, version 2.000 |
  | Scenario 3 | Japanese, GS-9203, version 1.001 |

  Scenario 3 can be installed on its own. Scenarios 1 and 2 need all three discs.
- For Scenarios 2 and 3 in English: the Shining Force III Translation Project's disc images, or its Patches folder.
- About 5 GB of free space to install, and about 3 to 3.5 GB afterwards with all three discs.

The game's files and the translation are not in the download.

## Start

1. Extract the whole zip into a folder of its own.
2. Start `sf3pc-launcher.exe`. The programs are not signed, so Windows may show a warning.
3. Link your discs, then choose Install. It took 30 to 40 minutes with all three discs on the test PC.
4. Choose Launch.

## What it does

- Runs the game's logic as native code, at 30 or 60 frames per second and up to 8 times the original resolution.
- Shows the picture in 4:3, 16:9 or 21:9.
- Takes a keyboard or a controller, and brings in saves from Saturn emulators.
- Has three editions, Base, Definitive and Enhanced, with settings for each change to the game.
- Builds Saturn disc images of the same editions. These were tested in an emulator only, not on a real Saturn.

The Premium Disc can't be installed yet. Each [release](https://github.com/Laditude/sf3pc/releases) lists what is new, what is missing and the known faults.

## For developers

The game's C is in [sf3-decomp](https://github.com/Laditude/sf3-decomp). This repository holds the PC side: the runtime, the renderer, the sound model, the saves and the installer.

| | |
|---|---|
| [docs/DEVELOPING.md](docs/DEVELOPING.md) | Building and running from source |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Memory model, renderer, audio, files, saves, input, testing |
| [docs/INSTALL.md](docs/INSTALL.md) | The installer |
| [docs/SAVES.md](docs/SAVES.md) | Save files and emulator images |
| [docs/MOD_SYSTEM.md](docs/MOD_SYSTEM.md) | Mods and profiles |
| [docs/PC_NATIVE.md](docs/PC_NATIVE.md) | How the PC version was built, step by step |
| [docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md) | The plan, and the decisions by date |

Building from source isn't ready for other people yet: the build also reads analysis files that are not published.

## Licence

This repository's own work is under the GNU General Public License version 3 ([LICENSE](LICENSE)). The released program, `sf3pc64.exe`, also contains the SF3 Decomp project's work, which is under the same licence.

The licence does not cover the game. The released program contains C code decompiled from Shining Force III. That code, the game and everything on its discs belong to their owners. The translation belongs to the Shining Force III Translation Project.

This is a fan project. It is not made, supported or approved by SEGA.
