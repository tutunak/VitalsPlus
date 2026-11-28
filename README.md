Vitals Plus
====================================

A fork of [Vitals by corecoding](https://github.com/corecoding/Vitals).

Vitals Plus is a GNOME Shell extension for displaying your computer's temperature, voltage, fan speed, memory usage, processor load, system resources, network speed and storage stats in your GNOME Shell's top menu bar. This is a one stop shop to monitor all of your vital sensors. It uses asynchronous polling to provide a smooth user experience.

![How it works](howtouse.gif)

## This fork

Vitals Plus ([tutunak/VitalsPlus](https://github.com/tutunak/VitalsPlus)) is a fork of [corecoding/Vitals](https://github.com/corecoding/Vitals). It is its own extension: uuid `vitals-plus@tutunak.github.io`, settings at `/org/gnome/shell/extensions/vitals-plus/`, gettext domain `vitals-plus`. It shares no settings, type names or top-bar slot with the original, and updates of the original never overwrite it.

**Differs from upstream:**

- Memory usage notifications, requested in [corecoding/Vitals#617](https://github.com/corecoding/Vitals/issues/617): a desktop notification when memory usage crosses a warning or critical threshold.
- The public IP lookup uses api.ipify.org by default instead of the upstream author's server. "Core Coding" is still a choice in the preferences.

Feature requests or bugs: [github.com/tutunak/VitalsPlus/issues](https://github.com/tutunak/VitalsPlus/issues).

Publishing on extensions.gnome.org: what the rename did and what is still open is in [tools/RENAMING.md](tools/RENAMING.md).

## Installation

Vitals Plus is not on extensions.gnome.org, in Extension Manager or in the AUR yet. Install it from a checkout of this repository with `tools/install.sh`, which needs `zip`, `unzip`, `msgfmt` (gettext), `glib-compile-schemas`, `gsettings`, `gjs`, `python3` and `flock`.

### 1) Install support packages

#### Ubuntu/Debian

    sudo apt install gir1.2-gtop-2.0 lm-sensors

#### Fedora

    sudo dnf install libgtop2-devel lm_sensors

#### Arch/Manjaro

    sudo pacman -Syu libgtop lm_sensors gnome-icon-theme-symbolic gnome-icon-theme git

#### openSUSE

    sudo zypper install libgtop-devel

### 2) Install the extension

    git clone https://github.com/tutunak/VitalsPlus.git
    cd VitalsPlus
    tools/install.sh

The script builds the extension from the checkout, installs it into `~/.local/share/gnome-shell/extensions/vitals-plus@tutunak.github.io/`, and in one settings change selects Vitals Plus and deselects the original Vitals (`Vitals@CoreCoding.com`) and this fork's earlier uuid (`vitals-fork@tutunak.github.io`). Both stay installed. The switch takes effect in a fresh Shell: log out and back in (Wayland) or press Alt+F2, `r` (X11). `tools/install.sh --help` lists the options (`--migrate-settings`, `--dry-run`, `--pack-only DIR`).

**Coming from Vitals or from the earlier fork ("Vitals (fork)")?** Keep your settings:

    tools/install.sh --migrate-settings

Both keep their settings at `/org/gnome/shell/extensions/vitals/`. The flag copies your values from there to the Vitals Plus path, in one change, and checks the result before switching. It copies only while Vitals Plus has no settings of its own, and it never changes the old path, so going back to the original keeps your settings. Close the preferences windows of Vitals and Vitals Plus first. Without the flag the script tells you in one line when there is something to copy.

To update later: `git pull`, then `tools/install.sh` again.

### 3) Go back to the original Vitals

    tools/install.sh --restore-original

This checks that the original is installed and loadable, then selects it again and deselects Vitals Plus (and the earlier fork's uuid). It deletes nothing and does not touch the extensions' own settings. Log out and back in afterwards. If the original is not installed, get it from [its page on extensions.gnome.org](https://extensions.gnome.org/extension/1460/vitals/) or follow [its README](https://github.com/corecoding/Vitals#installation).

### 4) Remove Vitals Plus

Switch to the original as above (or turn Vitals Plus off in the Extensions app), then delete its folder:

    rm -rI ~/.local/share/gnome-shell/extensions/vitals-plus@tutunak.github.io

## Credits

Vitals Plus is a fork of [Vitals](https://github.com/corecoding/Vitals) by corecoding (Chris Monahan). From the original README:

> Vitals was originally forked from [gnome-shell-extension-freon](https://github.com/UshakovVasilii/gnome-shell-extension-freon). I was having trouble finding an up to date, resource friendly and fully featured system monitoring tool. My biggest pet peeve was random system delays because of I/O blocking polls, and thus, the idea for Vitals was born! It has been refactored several times over, so most of the code is new or different.

## Icons

### Original Theme
* (voltage|fan)-symbolic.svg - inherited from Freon project.
* (system|storage)-symbolic.svg - from Pop! OS theme.
* temperature-symbolic.svg - [iconnice studio](https://www.iconfinder.com/iconnice).
* (cpu|memory)-symbolic.svg - [DinosoftLabs](https://www.iconfinder.com/dinosoftlabs).
* network\*.svg - [Yannick Lung](https://www.iconfinder.com/yanlu).
* Health icon - [Dod Cosmin](https://www.iconfinder.com/icons/458267/cross_doctor_drug_health_healthcare_hospital_icon).

### GNOME Theme
* (battery | storage)-symbolic.svg - from [Adwaita Icon Theme](https://gitlab.gnome.org/GNOME/adwaita-icon-theme).
* (memory | network* | swap | system | voltage)-symbolic.svg - from [Icon Development Kit](https://gitlab.gnome.org/Teams/Design/icon-development-kit).
* fan-symbolic.svg - inherited from [Freon](https://github.com/UshakovVasilii/gnome-shell-extension-freon) project, with mild modifications.
* (temperature | cpu)-symbolic.svg - designed by [daudix](https://github.com/daudix).

## Disclaimer
Sensor data is obtained from the system using hwmon and GTop. Core Coding and the authors of Vitals and Vitals Plus are not responsible for improperly represented data. No warranty expressed or implied.

## Development Commands

| Description | Command |
| --- | --- |
| Install from the checkout | `tools/install.sh` (see `tools/install.sh --help`) |
| Launch preferences | `gnome-extensions prefs vitals-plus@tutunak.github.io` |
| View logs | `journalctl -f -o cat /usr/bin/gnome-shell` |
| Compile schemas | `glib-compile-schemas --strict schemas/` |
| Compile translation file | `msgfmt locale/de/LC_MESSAGES/vitals-plus.po -o locale/de/LC_MESSAGES/vitals-plus.mo` |
| Launch Wayland virtual window | `dbus-run-session -- gnome-shell --devkit --wayland` (GNOME 49+; GNOME 48 and earlier: `--nested --wayland`) |
| Unit tests | `for f in tools/tests/*.test.js; do gjs -m "$f"; done` |
| Installer tests (throwaway settings) | `bash tools/tests/install/run.sh` |
| Headless Shell check | `python3 tools/e2e/run.py` (see [tools/e2e/README.md](tools/e2e/README.md)) |
| Read hot-sensors value | `dconf read /org/gnome/shell/extensions/vitals-plus/hot-sensors` |
| Write hot-sensors value | `dconf write /org/gnome/shell/extensions/vitals-plus/hot-sensors "['_memory_usage_', '_system_load_1m_']"`<br/>This value configures the list of sensors that show up in the panel. To specify a sensor name, click on the extension to show the drop-down menu, then take the category label and the label of the individual sensor, convert them to `snake_case`, and format them like this: `_category_sensor_`.|
