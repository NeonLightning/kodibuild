# Terminal 80 Build Wizard

Install the Terminal 80 build from Kodi 21 (Omega).

1. Enable **Unknown sources** in **Settings → System → Add-ons**.
2. Add https://neonlightning.github.io/kodibuild/ as a source in Kodi's File Manager.
3. Open **Add-ons → Install from zip file**, select the source, and install repository.terminal80.build-1.0.1.zip.
4. Open **Install from repository → Terminal 80 Build Repository → Program add-ons → Terminal 80 Build Wizard**, install it, then choose **Open**.

If you already use the **NeonLightning Repository** from https://neonlightning.github.io/repo/, refresh that repository and install the wizard from its **Program add-ons** section.

Use the wizard on Kodi 21 for the intended layout. It verifies packages before copying them, updates older selected add-ons, enables them through Kodi, and offers to switch to Terminal 80. It replaces only the Terminal 80 skin settings and Home menu with the shared build settings; other add-ons and their sign-in/account data are preserved. Replaced files are backed up under special://profile/addon_data/script.terminal80.wizard/backups/. Kodi may show first-run add-on notices and ask you to confirm the skin change. If the Home menu reload interrupts the first skin switch, the wizard offers a second attempt.

Version 1.2.5 snapshots the current Terminal 80 skin and Home menu. It upgrades repository bootstrap add-ons when needed, refreshes Kodi repositories, applies the shared skin/Home settings before installing selected add-ons, then asks Kodi to install each selected add-on from its upstream repository. Its Jellyfin repository package points at the current Python 3 feed. Repository bootstrap archives are SHA-256 pinned in addons/script.terminal80.wizard/resources/addons-lock.json; add-ons and their dependencies are resolved and updated by Kodi from the configured repositories. Umbrella, POV, and Simkl account settings and state are not included. Users sign in and configure their own accounts, sources, and hardware after installation. The export contains no logins, passwords, tokens, or API keys. Platform-specific binary add-ons, such as InputStream Adaptive, use the platform's normal installation method.

AniCli Couch and VacuumTube Launcher are Linux-only. On Android and other unsupported operating systems, the wizard skips those packages and removes their Home menu actions without showing a warning. On Linux, the wizard checks for ani-cli, bash, curl, and a VacuumTube desktop installation; it warns if any are missing.

The separate [VacuumTube Launcher add-on](https://github.com/NeonLightning/vacuumtube-launcher) is included in the install list on Linux and is also available from the [NeonLightning Kodi repository](https://neonlightning.github.io/repo/).

Run python3 tools/build_repository.py to rebuild the GitHub Pages files in docs/. The icon is from [Terminal 80](https://github.com/NeonLightning/kodiskin), which derives from Eminence 2.0 by jurialmunkey under CC BY-NC-SA 3.0.
