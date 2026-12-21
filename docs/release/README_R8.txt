SF3PC, release R8 (19 December 2026)
A native Windows version of Shining Force III, made from your own discs.

YOU NEED
- Windows 10 or 11, 64-bit, and a graphics card with Direct3D 12 or Vulkan.
- Your own disc images (.cue, .bin or .iso). The game's own files are not in this download.
    Scenario 1: the US release (MK-81383, version 1.001)
    Scenario 2: the Japanese Rev A disc (GS-9188, version 2.000)
    Scenario 3: the Japanese disc (GS-9203, version 1.001)
  Scenario 3 can be installed on its own. Scenarios 1 and 2 need all three discs.
  The Premium Disc can't be installed yet.
- For Scenarios 2 and 3 in English: the Shining Force III Translation Project's disc images, or its Patches folder
  (version 25.1 was used in testing). The translation is not in this download.
- About 5 GB of free space while it installs. The finished install takes about 2.6 GB with all three scenarios.

START
1. Extract the whole zip into a folder of its own. Don't run it from inside the zip.
2. Start sf3pc-launcher.exe. The programs are not signed, so Windows may show "Windows protected your PC": choose
   More info, then Run anyway, if you trust this download.
3. PC is already chosen. On step 1, Link, pick an edition (Definitive is the usual one), then choose your discs and, if
   you have it, the Patches folder.
4. Go to step 5, Install. The install with all three discs took 14 minutes on the test PC.
5. Go back to step 4, Build, and choose Launch.
Keep this folder after installing: it updates, repairs and checks the install.

WHAT IS MISSING OR KNOWN TO BE WRONG
See NOTES.txt.

LICENCE
- The GNU General Public License version 3 (COPYING.txt) covers the SF3 Decomp project's own work: its tools, data and
  own C code in sf3sync_src.
- The Apache License 2.0 (LICENSE.txt) covers the SF3PC project's own work: the runtime's own code, sf3pc-launcher.exe and
  the installer folder.
- sf3pc64.exe is built from both projects' code, so the program as a whole is released under the GNU General Public
  License version 3 (COPYING.txt).
Neither licence covers the game's code. sf3pc64.exe contains, and the decomp folder in sf3sync_src holds, C code
decompiled from Shining Force III. That code, the game and everything on its discs belong to their owners. The
translation belongs to the Shining Force III Translation Project.
Other people's software in this download keeps its own licence: see NOTICE.txt.
This is a fan project. It is not made, supported or approved by SEGA.

SOURCE
The source code of the programs in this download:
- https://github.com/Laditude/sf3pc, commit 5a6ef1a
- https://github.com/Laditude/sf3-decomp, commit 5067fd8f
