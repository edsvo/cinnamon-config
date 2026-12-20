# cinnamon-config

cinnamon-config is a Python script that applies a consistent workspace setup
for the Cinnamon desktop environment on Linux Mint in one command. By default,
the script sets the workspace count to 8. It binds `Super+1` through `Super+8`
to switch workspaces and `Super+Shift+1` through `Super+Shift+8` to move
windows. It also disables the `Super+<number>` shortcuts in Grouped Window
List so those keys are available for workspace navigation. The script can
restore the Cinnamon defaults for every setting it manages, so you can
reproduce or undo the setup.

## Requirements

A standard Linux Mint Cinnamon installation provides everything the script
needs:

- `python3` (3.10 or later)
- `gsettings`
- `gdbus`

## Usage

Run the script as the desktop user whose settings you want to change. Don't
use `sudo` to run it.

```sh
./configure-cinnamon.py          # apply settings
./configure-cinnamon.py --reset  # restore managed settings to defaults
./configure-cinnamon.py --help   # show options
```

Running the script repeatedly produces the same result. It exits with a
non-zero status and an error message if a required command or GSettings schema
is missing. It also exits with an error if an applet schema or settings file is
missing or invalid.

## Settings applied

The script manages the following settings:

- **Grouped Window List**: sets `super-num-hotkeys` to `false`, disabling the
  `Super+<number>` shortcuts that switch to or open apps. The script applies
  this setting to every enabled instance. If no instance is enabled, the
  script skips the setting and prints a warning.
- **Workspaces**: sets `num-workspaces` to `WORKSPACE_COUNT` (default `8`) in
  the `org.cinnamon.desktop.wm.preferences` schema.
- **Direct Navigation workspace shortcuts**: for each workspace number `N`
  from `1` through `WORKSPACE_COUNT`, sets `switch-to-workspace-N` in the
  `org.cinnamon.desktop.keybindings.wm` schema to `Super+N`.
- **Move window to workspace shortcuts**: for each workspace number `N` from
  `1` through `WORKSPACE_COUNT`, sets `move-to-workspace-N` in the
  `org.cinnamon.desktop.keybindings.wm` schema to `Super+Shift+N`.

The workspace count and shortcut loops use `WORKSPACE_COUNT` (default `8`) at
the top of the `configure-cinnamon.py` file. With the default value, the
shortcuts are `Super+1` through `Super+8` and `Super+Shift+1` through
`Super+Shift+8`.

In the Cinnamon settings window, open the **Keyboard shortcuts** section,
then **Workspaces**. The shortcuts are in the **Direct Navigation** and
**Move window to workspace** sections.

## Reset

`./configure-cinnamon.py --reset` restores Cinnamon schema defaults for all
managed settings. It doesn't restore a saved snapshot from before the script
was first run.

On the tested version (see the [Compatibility](#compatibility) section of this
document), the defaults are:

- Grouped Window List `super-num-hotkeys`: `true`, which re-enables the
  `Super+<number>` shortcuts in the applet
- `org.cinnamon.desktop.wm.preferences`: `num-workspaces = 4`
- `org.cinnamon.desktop.keybindings.wm`: `switch-to-workspace-N` and
  `move-to-workspace-N` unbound for `N` from `1` through `WORKSPACE_COUNT`
  (`@as []`)

Other Cinnamon versions might define different schema defaults.

## Compatibility

The script is developed and tested on Linux Mint 27 (Adrien) with the Cinnamon
6.8.7 desktop environment. Other Cinnamon versions and distributions are
untested. It relies on Cinnamon GSettings schemas, applet schema files under
`/usr/share/cinnamon/applets`, and the `org.Cinnamon.updateSetting` D-Bus
method.

## Technical details

- GSettings changes use `gsettings set` (or `gsettings reset` for `--reset`).
  Cinnamon applies the changes immediately when a session is running.
- Workspace count and shortcuts are core Cinnamon window-manager settings. The
  Workspace Switcher applet doesn't need to be on a panel for these settings to
  work.
- Grouped Window List stores settings per instance in the
  `$XDG_CONFIG_HOME/cinnamon/spices/UUID/INSTANCE.json` file, falling back to
  the `~/.config/cinnamon/spices/UUID/INSTANCE.json` file when
  `XDG_CONFIG_HOME` is unset or empty. Here `UUID` is the applet UUID and
  `INSTANCE` is the applet instance ID.
  - The script updates files atomically and preserves the existing file
    permission bits.
  - If a settings file is missing, the script creates it from the applet's
    `settings-schema.json` file (and the `settings-override.json` file when
    present), populated with schema defaults and the `__md5__` checksum that
    Cinnamon requires.
  - The script applies updates only to instances enabled in the
    `enabled-applets` key of the `org.cinnamon` schema. The `--reset` option
    also updates saved JSON files for disabled instances.
  - When a Cinnamon session is running, the script notifies enabled instances
    through the `org.Cinnamon.updateSetting` D-Bus method so changes take
    effect immediately. Otherwise, the saved JSON file takes effect when the
    applet next loads or at the next login.

## Development

To lint the code, check formatting, and run the test suite, use the following
commands:

```sh
uvx ruff@0.17.8 check .
uvx ruff@0.17.8 format --check .
python3 -m unittest discover -s tests -v
```

## License

This project is licensed under the [MIT License](LICENSE).

This project isn't affiliated with or endorsed by the Linux Mint or Cinnamon
projects.
