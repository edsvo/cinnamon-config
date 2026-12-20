# cinnamon-config

This script configures a personal workspace layout on Linux Mint Cinnamon:

- Sets the workspace count and related keyboard shortcuts.
- Disables the `Super+<number>` app shortcuts in Grouped Window List.
- Can restore the Cinnamon schema defaults for the settings it manages.

## Requirements

A standard Linux Mint Cinnamon installation provides everything the script
needs:

- `python3`
- `gsettings`
- `gdbus`

## Usage

Run the script as the desktop user whose settings you want to change. Do not
run it with `sudo`.

```sh
./configure-cinnamon.py          # apply settings
./configure-cinnamon.py --reset  # restore managed settings to defaults
./configure-cinnamon.py --help   # show options
```

The script is idempotent: repeated runs produce the same result. It exits with
a non-zero status and an error message if a required command or GSettings
schema is missing. It also exits with an error if an applet schema or settings
file is missing or invalid.

## Settings applied

The script manages the following settings:

- **Grouped Window List**: sets `super-num-hotkeys` to `false`—disables the
  `Super+<number>` shortcut that switches to or opens apps. The script applies
  this setting to every enabled instance. If no instance is enabled, the
  script skips the setting and prints a warning.
- **Workspaces**: sets `num-workspaces` to `8` in the
  `org.cinnamon.desktop.wm.preferences` schema.
- **Direct Navigation workspace shortcuts**: sets `switch-to-workspace-1`
  through `switch-to-workspace-8` in the
  `org.cinnamon.desktop.keybindings.wm` schema to `Super+1` through `Super+8`.
- **Move window to workspace shortcuts**: sets `move-to-workspace-1` through
  `move-to-workspace-8` in the `org.cinnamon.desktop.keybindings.wm` schema to
  `Super+Shift+1` through `Super+Shift+8`.

The workspace count and shortcut loops use `WORKSPACE_COUNT` (default `8`) at
the top of the `configure-cinnamon.py` file. In the Cinnamon settings window,
the shortcut keys are in **Keyboard shortcuts**, under **Workspaces**, in
**Direct Navigation** and **Move window to workspace**.

## How changes are applied

- GSettings changes use `gsettings set` (or `gsettings reset` for `--reset`).
  Cinnamon applies them immediately when a session is running.
- Workspace count and shortcuts are core Cinnamon window-manager settings. The
  Workspace Switcher applet does not need to be on a panel for these settings
  to work.
- Grouped Window List stores settings per instance in the
  `$XDG_CONFIG_HOME/cinnamon/spices/UUID/INSTANCE.json` file, falling back to
  `~/.config/cinnamon/spices/UUID/INSTANCE.json` when `XDG_CONFIG_HOME` is
  unset or empty. Here `UUID` is the applet UUID and `INSTANCE` is the applet
  instance ID.
  - The script updates files atomically and preserves the existing file
    permission bits.
  - If a settings file is missing, the script creates it from the applet's
    `settings-schema.json` file (and the `settings-override.json` file when
    present), using schema defaults and the `__md5__` checksum that Cinnamon
    expects.
  - The script applies updates only to instances enabled in the
    `enabled-applets` key of the `org.cinnamon` schema. The `--reset` option
    also updates saved JSON files for disabled instances.
  - When a Cinnamon session is running, the script notifies enabled instances
    through the `org.Cinnamon.updateSetting` D-Bus method so changes take
    effect immediately. Otherwise, the saved JSON file takes effect when the
    applet next loads or at the next login.

## Reset

`./configure-cinnamon.py --reset` restores Cinnamon schema defaults for all
managed settings. It does not restore a saved snapshot from before the script
was first run.

On Linux Mint 27 with Cinnamon 6.8.7, the defaults are:

- Grouped Window List `super-num-hotkeys`: `true`, which re-enables the
  `Super+<number>` shortcuts in the applet
- `org.cinnamon.desktop.wm.preferences`: `num-workspaces = 4`
- `org.cinnamon.desktop.keybindings.wm`: `switch-to-workspace-1..8` and
  `move-to-workspace-1..8` unbound (`@as []`)

Other Cinnamon versions may define different schema defaults. When a session
is running, the `--reset` option updates GSettings and enabled applet instances
immediately. Saved JSON files for disabled instances take effect when those
instances load.

## Compatibility

The script is developed and tested on Linux Mint 27 (Adrien) with Cinnamon
6.8.7. Other Cinnamon versions and distributions are untested. It relies on
Cinnamon GSettings schemas, applet schema files under
`/usr/share/cinnamon/applets`, and the `org.Cinnamon.updateSetting` D-Bus
method.

## Development

The runtime script has no third-party dependencies. Use the following commands
to lint the code, check formatting, and run the test suite:

```sh
uvx ruff check .
uvx ruff format --check .
python3 -m unittest discover -s tests -v
```

## License

This project is licensed under the [MIT License](LICENSE).

This project is not affiliated with or endorsed by the Linux Mint or Cinnamon
projects.
