# Terminal 80 Build Wizard

Install the Terminal 80 build from Kodi 21 (Omega).

1. Enable **Unknown sources** in **Settings → System → Add-ons**.
2. Add https://neonlightning.github.io/kodibuild/ as a source in Kodi's File Manager.
3. Open **Add-ons → Install from zip file**, select the source, and install repository.terminal80.build-1.0.1.zip.
4. Open **Install from repository → Terminal 80 Build Repository → Program add-ons → Terminal 80 Build Wizard**, install it, then choose **Open**.

If you already use the **NeonLightning Repository** from https://neonlightning.github.io/repo/, refresh that repository and install the wizard from its **Program add-ons** section.

Use the wizard on Kodi 21 for the intended layout. It first shows Kodi-native checkboxes for installed add-ons, add-on settings/data (including sign-ins), and Kodi preferences/local data (sources, favorites, keymaps, and playlists). All three are selected by default; uncheck any group you want to keep. The wizard and required build repositories are always kept. Those repositories are installed and refreshed before the selected cleanup begins, so add-ons can be resolved from the right feeds. The add-on install plan puts required dependencies before their dependents. Kodi install confirmations are accepted automatically. JellyCon is installed but left disabled, so its server setup does not open during the build. Terminal 80 is selected automatically at the end, and the wizard opens its Home screen so the exported menu is built. The Live Terminal service is included when the host skin's Live Terminal toggle is enabled. Kodi's active SQLite database files are retained while Kodi is running; the existing media and music libraries therefore remain. The shared build does not package databases.

Version 1.4.5 enables every staged dependency after the profile reset, so skin shortcuts, Home menus, and Python modules load after Kodi restarts. It installs the Terminal 80 PCjr startup splash at Kodi special://home/media/splash.png, along with the CocoScrapers repository and module, and configures Umbrella to use script.module.cocoscrapers. It exports sanitized settings from the host profile whenever the repository is built. It packages settings.xml files only for add-ons in the build list, plus the host's Terminal 80 skin settings and complete script.skinshortcuts Home menu. It excludes auth JSON, API-key files, databases, caches, watch history, sources.xml, passwords.xml, and hardware-specific Kodi settings. Account credentials, tokens, API keys, server addresses, and local paths are filtered out; users sign in and configure local media sources on the target. Repository and add-on packages are staged, registered with Kodi, and loaded on restart; the wizard applies host settings and the Home menu before closing Kodi. The catalog check uses the configured repository for each pinned add-on. Existing add-on settings are merged so target credentials remain when their data group is not wiped.

AniCli Couch and VacuumTube Launcher are Linux-only. On Android and other unsupported operating systems, the wizard skips those packages and removes their Home menu actions without showing a warning. On Linux, the wizard checks for ani-cli, bash, curl, and a VacuumTube desktop installation; it warns if any are missing.

The separate [VacuumTube Launcher add-on](https://github.com/NeonLightning/vacuumtube-launcher) is included in the install list on Linux and is also available from the [NeonLightning Kodi repository](https://neonlightning.github.io/repo/).

Run python3 tools/build_repository.py to rebuild the GitHub Pages files in docs/. The icon is from [Terminal 80](https://github.com/NeonLightning/kodiskin), which derives from Eminence 2.0 by jurialmunkey under CC BY-NC-SA 3.0.
