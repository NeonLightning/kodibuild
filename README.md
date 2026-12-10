# Terminal 80 Build Wizard

Install the Terminal 80 build from Kodi 21 (Omega).

1. Enable **Unknown sources** in **Settings → System → Add-ons**.
2. Add https://neonlightning.github.io/kodibuild/ as a source in Kodi's File Manager.
3. Open **Add-ons → Install from zip file**, select the source, and install repository.terminal80.build-1.0.1.zip.
4. Open **Install from repository → Terminal 80 Build Repository → Program add-ons → Terminal 80 Build Wizard**, install it, then choose **Open**.

If you already use the **NeonLightning Repository** from https://neonlightning.github.io/repo/, refresh that repository and install the wizard from its **Program add-ons** section.

Use the wizard on Kodi 21 for the intended layout. A clean install removes existing add-ons (except the wizard and required repositories), add-on settings and data, Kodi settings and file sources, and caches before installing the selected build. The wizard keeps Kodi's open SQLite database files in place while it runs, so the existing media library can remain until Kodi can close those files. The shared build does not package those databases. Host add-on settings, Terminal 80 skin settings, and the complete Home menu are exported from the CachyOS Kodi profile. Account credentials, tokens, API keys, server addresses, local paths, histories, and caches are filtered out, so sign in and configure local media sources on the target after installation.

Version 1.3.0 exports sanitized settings from the host profile whenever the repository is built. It packages settings.xml files only for add-ons in the build list, plus the host's Terminal 80 skin settings and script.skinshortcuts Home menu. It never packages add-on auth JSON, API-key files, databases, caches, watch history, sources.xml, passwords.xml, or hardware-specific Kodi settings. The installer clears the target's add-on and user-settings profile before installing; it retains the repository database files Kodi has open while the wizard is running.

AniCli Couch and VacuumTube Launcher are Linux-only. On Android and other unsupported operating systems, the wizard skips those packages and removes their Home menu actions without showing a warning. On Linux, the wizard checks for ani-cli, bash, curl, and a VacuumTube desktop installation; it warns if any are missing.

The separate [VacuumTube Launcher add-on](https://github.com/NeonLightning/vacuumtube-launcher) is included in the install list on Linux and is also available from the [NeonLightning Kodi repository](https://neonlightning.github.io/repo/).

Run python3 tools/build_repository.py to rebuild the GitHub Pages files in docs/. The icon is from [Terminal 80](https://github.com/NeonLightning/kodiskin), which derives from Eminence 2.0 by jurialmunkey under CC BY-NC-SA 3.0.
