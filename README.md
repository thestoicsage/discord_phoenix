# Discord Canary Phoenix Access Bypass (Runtime)

A small, standalone Windows helper that opens **Discord Canary's Phoenix client**
without the **"No Access" / "This account does not have access to Phoenix"**
screen.

The helper does **not** modify any Discord executable. It starts Canary
suspended, applies two verified code changes in the new process's private
memory, verifies them, and then resumes the process. The executable on disk
stays byte-for-byte original. The helper exits immediately after launch, so it
adds no background service, driver, or scheduled task.

The included GUI lets you choose the Discord Canary folder or the actual
executable if the install was moved or the file was renamed.

> **Unofficial project.** Not affiliated with or endorsed by Discord. Use at
> your own risk. Runtime modification of the client may violate Discord's Terms
> of Service.

[Quick start](#quick-start) · [Workflow](#workflow) ·
[Using the GUI](#using-the-gui) · [Troubleshooting](#troubleshooting) ·
[Technical details](#what-the-helper-changes)

## Quick start

Use **64-bit Windows 10 or 11**. Skip steps 1 and 2 if Canary and Python are
already installed.

1. **Install [Discord Canary (64-bit)](https://support.discord.com/hc/en-us/articles/360035675191-Discord-Testing-Clients).**
   Open Canary once, let first-run updates finish, then close it from the system tray.
2. **Install [64-bit Python 3.10 or newer](https://www.python.org/downloads/windows/).**
   Select **Add python.exe to PATH** during setup.
3. **Extract and open the launcher.** On GitHub, choose **Code > Download ZIP**
   and extract it anywhere. Open the extracted folder and double-click
   `run_phoenix.bat`. Keep the launcher and helper files together. In the
   launcher, click **Install / Update Phoenix**, wait for Canary to install the
   Phoenix build, then click **Launch Canary** with the runtime patch. See
   [Workflow](#workflow) for the full sequence.

## Workflow

The launcher has a button for each step: install or update Phoenix on the first
run, then launch. After Phoenix is installed, a normal launch is one click.

![Phoenix Launcher with step 1 on Install / Update Phoenix and step 2 on Launch Canary; Check install is outlined as optional](docs/images/workflow.png)

*Example path shown. First run or after a Canary update: **1 Install / Update
Phoenix** then **2 Launch Canary**. **Check install** (dashed) is optional.*

### First run or after a Canary update

1. **Install / Update Phoenix** creates or updates
   `%LOCALAPPDATA%\DiscordCanary\launcher_settings.toml` so it contains
   `distribution = "phoenix"` (an existing file is backed up as `.bak`), starts
   Discord Canary normally, waits for its updater to install or update the
   Phoenix build, and then fully closes Canary.
2. **Launch Canary** validates the selected build and applies the access patch
   in memory only. The helper exits immediately after the client starts.

**Check install** is optional. It validates the selected build, prints the
version, code offsets, and SHA-256 in **Activity**, and does not start Canary.

Nothing downloads until you click **Install / Update Phoenix**. The first run
can take a few minutes while Canary downloads the Phoenix build; the **Activity**
panel shows `Step 1/3`, `Step 2/3`, and `Step 3/3` while it works. Once Phoenix
is installed, **Launch Canary** is enough.

### Every later launch

1. Quit Canary completely, including the tray icon.
2. Open `run_phoenix.bat` and click **Launch Canary**.

If Canary updates itself and installs a new `phoenix-<version>` build, click
**Install / Update Phoenix** once, then **Launch Canary** again. See
[Discord updates](#discord-updates).

## Using the GUI

`run_phoenix.bat` opens the launcher on the default location
`%LOCALAPPDATA%\DiscordCanary` and checks it. The batch file itself never
launches or downloads anything.

| To… | Use… |
| --- | --- |
| Install or update the Phoenix build | **Install / Update Phoenix** |
| Select a different installation folder | **Folder...** |
| Select an executable directly | **EXE...** |
| Switch back to the standard location | **Default** |
| Check a path you typed or pasted | **Check install**, or press **Enter** in the path field |
| Start Canary with the runtime patch | **Launch Canary** |

The browse buttons and **Default** check the selected path automatically.
Editing the path clears the previous result. The **Activity** panel shows progress,
results, and errors inline.

![Phoenix Launcher showing the Installation controls and the Activity panel with an example path](docs/images/launcher.png)

The custom folder or executable applies to **Check install** and
**Launch Canary**. The Phoenix install/update step always uses the standard
`%LOCALAPPDATA%\DiscordCanary` location.

Administrator rights are not required. Do not run Canary itself as
administrator.

For the terminal example, open Command Prompt in the extracted folder:

```console
python phoenix_runtime.py --target "C:\path\to\DiscordCanary.exe"
```

Before installing, updating, or launching, the helper creates or updates:

```text
%LOCALAPPDATA%\DiscordCanary\launcher_settings.toml
```

with:

```toml
distribution = "phoenix"
```

Existing launcher settings are preserved. If the file needs to change, the old
version is saved as `launcher_settings.toml.bak`.

If Canary is already running, quit it completely (including the tray icon)
before using **Launch Canary**, unless the helper is still installing Phoenix:
during the install/update step it closes any running Canary from the default
location so the next launch is clean.

If the helper stops while Canary is running, it refuses to patch that process
and asks you to quit it completely before trying again.

## What the helper changes

Only two code sites are changed, four bytes total, and only inside the newly
created process's memory:

| Site | Original | Runtime value |
| --- | --- | --- |
| Phoenix grant result | `84 C0` | `0C 01` |
| Access-screen selector | `89 D8` | `B0 02` |

Nothing is written to `DiscordCanary.exe` or any other executable. The helper
also validates the selected build before touching it:

- Accepts the folder or executable selected in the GUI as `--target`.
- For a folder, checks `install-state\phoenix.toml`, then the newest
  `phoenix-*` subfolder, then any executable in that folder.
- Reads the build version from a `phoenix-<version>` folder or nearby
  `install-state`; otherwise records it as a custom build.
- Checks the PE layout and requires exactly one match for each code signature.
- Verifies the campaign string, function prologue, denial branch, and
  access-screen state mapper.
- Records the full-file SHA-256 outside the updater-owned version folder.

If any check fails, the helper stops and does not launch the unvalidated build.

## Diagnostics

Run these from the helper folder:

```powershell
# Validate the default installation without launching anything.
python phoenix_runtime.py --check

# Validate a specific folder or executable (what the GUI does).
python phoenix_runtime.py --target "C:\path\to\DiscordCanary.exe" --check
python phoenix_runtime.py --target "C:\path\to\DiscordCanary" --check

# Apply the patch to a suspended test process, verify it, then stop that process.
python phoenix_runtime.py --target "C:\path\to\DiscordCanary.exe" --test

# Write the Phoenix setting and let Canary install or update Phoenix, then close it.
python phoenix_runtime.py --prepare
```

`--check` and `--test` only read the executable. `--test` creates a suspended
process and terminates it before its entry point runs. `--prepare` launches
Canary normally once, so it is the only diagnostic that opens Discord.

Successful output looks like this:

```text
Phoenix 2.0.101557: signature validation passed
  executable: C:\Users\<you>\AppData\Local\DiscordCanary\phoenix-2.0.101557\DiscordCanary.exe
  size: 546,495,416 bytes
  sha256: 2fb5bbff...
  grant: file 0xf0ed713 -> rva 0xf0ee313; 84 c0 -> 0c 01
  access-screen: file 0x72c74c2 -> rva 0x72c80c2; 89 d8 -> b0 02
  on-disk state: original (runtime-only)
  launcher settings: C:\Users\<you>\AppData\Local\DiscordCanary\launcher_settings.toml
```

## Troubleshooting

Start with the message in **Activity**. In the example below, the selected path
doesn't exist. Check the path in File Explorer or choose another location.

![Activity panel showing Installation check failed because an example folder does not exist](docs/images/activity-error.png)

| Problem | Fix |
| --- | --- |
| The GUI does not open | Open Command Prompt in the extracted folder and run `python phoenix_gui.pyw` to see the error. |
| The batch window closes immediately | Open Command Prompt in the extracted folder, run `run_phoenix.bat`, and read the message. |
| `64-bit Python 3.10 or newer was not found` | Install 64-bit Python from python.org and enable **Add python.exe to PATH**. |
| `No Discord Canary executable found` | Click **EXE...** and select the actual `DiscordCanary.exe`, even if it has been renamed. |
| `Discord Canary is already running` | Quit Canary completely, including the tray icon, then run the GUI again. If the helper is stuck during the Phoenix install step, close Canary and rerun `run_phoenix.bat`. |
| `Timed out waiting for Discord Canary to install the Phoenix build` | Open Canary once normally (for example from the desktop shortcut), let the update finish, then click **Install / Update Phoenix** again. |
| **Install / Update Phoenix** does not open Canary | Make sure Canary is installed under `%LOCALAPPDATA%\DiscordCanary` and quit it completely, then try again. |
| `Unsupported build` or a signature error | The selected executable has different code. No patch was applied and nothing was launched. Use **Check install** with the correct executable and wait for a helper update. |
| "No Access" still appears | Make sure Canary was started with **Launch Canary**, not by the normal shortcut, autostart, or a self-restart after an update. Quit it fully and relaunch through the GUI. |
| Antivirus warning | The helper writes to a suspended child process it just created. That is the intended runtime-only mechanism. No Discord executable is modified. |
| App not found under `%LOCALAPPDATA%\DiscordCanary` | Reinstall Canary from the official download link above, or use **EXE...** to select a custom location. |

## Discord updates

Canary updates by installing a new `phoenix-<version>` folder. With the default
location, the helper reads `install-state\phoenix.toml` on every launch and
automatically targets the new build.

When Canary updates itself, click **Install / Update Phoenix** again. The helper
starts the launcher so it can apply the update, detects the newly installed
build, and closes Canary again. Then click **Launch Canary**.

If you selected a custom folder or executable in the GUI, select it again after
the update if the path changed.

If an update changes the relevant code layout, the helper fails closed and
reports an unsupported build instead of launching an unvalidated executable.

After Canary updates or restarts itself, quit it completely and start it again
through the launcher.

## Uninstall

1. Quit Canary.
2. Delete this folder.
3. Optionally remove the launcher setting:

   ```text
   %LOCALAPPDATA%\DiscordCanary\launcher_settings.toml
   ```

   or restore `launcher_settings.toml.bak` if it exists.

No Discord executable was changed, so the Discord installation needs no repair.

## License

MIT. See [LICENSE](LICENSE).

## Files

| File | Purpose |
| --- | --- |
| `phoenix_gui.pyw` | GUI launcher with install/update, check, and launch actions. |
| `phoenix_runtime.py` | Runtime helper, Phoenix preparation, and build validation. |
| `run_phoenix.bat` | Finds 64-bit Python 3.10+ and opens the GUI. |
| `README.md` | This guide. |
| `docs/images/` | Annotated workflow shot, launcher shot, and error example. |
| `LICENSE` | MIT license. |
| `.gitignore` | Keeps generated logs and records out of Git. |
| `records/` | Validation records, created after a successful launch. |
| `phoenix-runtime.log` | Local log, created at runtime. |

Verified against Phoenix `2.0.101557`. Other builds are accepted only when all
code signatures match.
