# cinnamon-config

A Cinnamon configuration script for Linux Mint. It sets the workspace count
and related keyboard shortcuts, and can restore the Cinnamon schema defaults
for the settings it manages.

## Requirements

A standard Linux Mint Cinnamon installation provides everything the script
needs:

- `bash`
- `python3`
- `gsettings`
- `gdbus`

## Usage

Run the script as the desktop user whose settings you want to change. Don't
run it with `sudo`. Use one of the following commands:

```sh
./configure-cinnamon.sh          # apply settings
./configure-cinnamon.sh --reset  # restore managed settings to defaults
./configure-cinnamon.sh --help   # show options
```

You can run the script repeatedly with the same result. It exits with a
non-zero status and an error message if a required command or GSettings schema
is missing, or if an applet schema or settings file is missing or invalid.

## Settings applied

- **Grouped Window List**: disables the `Super+<number>` shortcut that
  switches to or opens apps (`super-num-hotkeys = false`). The script applies
  this setting to every enabled Grouped Window List instance. If no instance
  is enabled, the script skips the setting and prints a warning.
- **Workspaces**: sets `num-workspaces` to `8` in the
  `org.cinnamon.desktop.wm.preferences` schema.
  - The workspace count and the shortcut loops for workspaces 1 through 8 use
    `WORKSPACE_COUNT` (default `8`) at the top of the `configure-cinnamon.sh`
    script.
- **Keyboard shortcuts > Workspaces > Direct Navigation**: `Super+1` through
  `Super+8` switch to workspaces 1 through 8.
  - The script sets `switch-to-workspace-1` through `switch-to-workspace-8`
    in the `org.cinnamon.desktop.keybindings.wm` schema.
- **Keyboard shortcuts > Workspaces > Move window to workspace**:
  `Super+Shift+1` through `Super+Shift+8` move the focused window to
  workspaces 1 through 8.
  - The script sets `move-to-workspace-1` through `move-to-workspace-8` in the
    `org.cinnamon.desktop.keybindings.wm` schema.

## How changes are applied

- GSettings changes use `gsettings set` (or `gsettings reset` for `--reset`).
  Cinnamon applies them immediately when a session is running.
- The workspace count and the shortcuts that switch or move windows between
  workspaces are core Cinnamon window-manager settings. The Workspace Switcher
  applet doesn't need to be on a panel for them to work.
- Cinnamon stores Grouped Window List settings for each instance in
  `$XDG_CONFIG_HOME/cinnamon/spices/<uuid>/<instance>.json`. When
  `XDG_CONFIG_HOME` is unset, the path is
  `~/.config/cinnamon/spices/<uuid>/<instance>.json`.
  - The script updates the JSON file atomically and preserves the existing
    permission bits.
  - If the file doesn't exist, the script creates it from the applet's
    `settings-schema.json` file (and `settings-override.json` file when
    present), using the schema defaults and the `__md5__` checksum that
    Cinnamon expects.
  - For a normal apply, the script updates only Grouped Window List instances
    that are enabled in the `enabled-applets` key of the `org.cinnamon`
    schema.
  - When a Cinnamon session is running, the script calls the
    `org.Cinnamon.updateSetting` D-Bus method for enabled instances so the
    change takes effect immediately. If no Cinnamon session is running, the
    script only saves the JSON file. The change takes effect when the applet
    next loads.

## Reset

`./configure-cinnamon.sh --reset` restores the Cinnamon schema defaults for
all settings managed by the script. It doesn't restore a saved snapshot of
values from before the script was first run.

The schema on Linux Mint 27 with Cinnamon 6.8.7 defines the following defaults:

- Grouped Window List `super-num-hotkeys`: `true`, which re-enables the
  applet's `Super+<number>` shortcuts. The reset writes this value to every
  enabled instance and every saved applet settings file, including files for
  disabled instances.
- `org.cinnamon.desktop.wm.preferences`: `num-workspaces = 4`
- `org.cinnamon.desktop.keybindings.wm`: `switch-to-workspace-1` through
  `switch-to-workspace-8` and `move-to-workspace-1` through
  `move-to-workspace-8` are unbound (`@as []`).

Other Cinnamon versions can define different schema defaults. When a Cinnamon
session is running, reset changes apply immediately to GSettings and enabled
applet instances. Saved files for disabled applet instances take effect when
those instances load.

## Compatibility

The script is developed and tested on Linux Mint 27 (Adrien) with Cinnamon
6.8.7. Other Cinnamon versions and distributions are untested. It relies on
Cinnamon GSettings schemas, applet schema files under
`/usr/share/cinnamon/applets`, and the `org.Cinnamon.updateSetting` D-Bus
method.

## License

This project is licensed under the [MIT License](LICENSE).

This project is not affiliated with or endorsed by the Linux Mint or Cinnamon
projects.
