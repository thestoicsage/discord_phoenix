# Discord Canary Phoenix Access Bypass (Runtime)

A small, standalone Windows helper that opens **Discord Canary's Phoenix client**
without the **"No Access" / "This account does not have access to Phoenix"**
screen.

The helper does **not** modify any Discord executable. It starts Canary
suspended, applies two verified code changes in the new process's private
memory, verifies them, and then resumes the process. The executable on disk
stays byte-for-byte original. The helper exits immediately after launch, so it
adds no background service, driver, or scheduled task.

> **Unofficial project.** Not affiliated with or endorsed by Discord. Use at
> your own risk. Runtime modification of the client may violate Discord's Terms
> of Service.

## Contents

- [Requirements](#requirements)
- [Step 1 - Install Discord Canary](#step-1---install-discord-canary)
- [Step 2 - Install Python](#step-2---install-python)
- [Step 3 - Run the helper](#step-3---run-the-helper)
- [What the helper changes](#what-the-helper-changes)
- [Diagnostics](#diagnostics)
- [Troubleshooting](#troubleshooting)
- [Discord updates](#discord-updates)
- [Uninstall](#uninstall)
- [License](#license)
- [Files](#files)

## Requirements

- Windows 10 or 11, 64-bit.
- 64-bit Python 3.10 or newer (only needed for the helper, not for Discord).
- Discord **Canary** installed normally for the current Windows user.

The helper expects the standard per-user install under:

```text
%LOCALAPPDATA%\DiscordCanary
```

## Step 1 - Install Discord Canary

1. Open the official Discord Testing Clients article:

   <https://support.discord.com/hc/en-us/articles/360035675191-Discord-Testing-Clients>

2. Under **Windows**, click the **Canary 64-bit** download link. This is the
   **Canary (Alpha)** client - not Stable and not PTB. On some versions of the
   page the link is labelled **Download for Windows**. Direct installer link:

   <https://discord.com/api/downloads/distributions/app/installers/latest?platform=win&channel=canary&arch=x64>

3. Run the downloaded installer and wait for it to finish.
4. Start Canary once and sign in. Let it finish any first-run update.
5. Quit Canary completely, including the notification-area (tray) icon.

The helper launches the Phoenix build that Canary installs. It does not download
or install Discord itself.

## Step 2 - Install Python

Install **64-bit Python 3.10 or newer** from:

<https://www.python.org/downloads/windows/>

During setup, select **Add python.exe to PATH**. To verify the install, open
Command Prompt and run:

```powershell
python --version
```

You should see `Python 3.10` or newer. If Windows opens the Microsoft Store
instead, install Python from python.org and disable the `python.exe` app
execution alias in Windows Settings.

## Step 3 - Run the helper

1. Download this repository (**Code > Download ZIP**) and extract it, or
   clone it. Place the folder anywhere, for example:

   ```text
   D:\discord\phoenix-runtime
   ```

2. Make sure Canary is fully closed.

3. Double-click:

   ```text
   D:\discord\phoenix-runtime\run_phoenix.bat
   ```

   Administrator rights are not required. Do not run Canary itself as
   administrator.

4. Canary starts and should open directly on **Friends**, without the Phoenix
   access screen.

The batch file finds a suitable 64-bit Python installation, then starts the
quiet wrapper `phoenix_runtime.pyw`. If you prefer a terminal:

```powershell
cd /d D:\discord\phoenix-runtime
python phoenix_runtime.py
```

Before launching, the helper creates or updates:

```text
%LOCALAPPDATA%\DiscordCanary\launcher_settings.toml
```

with:

```toml
distribution = "phoenix"
```

Existing launcher settings are preserved. If the file needs to change, the old
version is saved as `launcher_settings.toml.bak`.

If Canary is already running, the helper refuses to patch it and asks you to
quit it completely before trying again.

## What the helper changes

Only two code sites are changed, four bytes total, and only inside the newly
created process's memory:

| Site | Original | Runtime value |
| --- | --- | --- |
| Phoenix grant result | `84 C0` | `0C 01` |
| Access-screen selector | `89 D8` | `B0 02` |

Nothing is written to `DiscordCanary.exe` or any other executable. The helper
also validates the installed build before touching it:

- Reads the installed version from
  `%LOCALAPPDATA%\DiscordCanary\install-state\phoenix.toml`.
- Falls back to the newest `phoenix-*` folder if that pointer is missing.
- Checks the PE layout and requires exactly one match for each code signature.
- Verifies the campaign string, function prologue, denial branch, and
  access-screen state mapper.
- Records the full-file SHA-256 outside the updater-owned version folder.

If any check fails, the helper stops and does not launch the unvalidated build.

## Diagnostics

Run these from the helper folder:

```powershell
cd /d D:\discord\phoenix-runtime

# Validate the installed build without launching anything.
python phoenix_runtime.py --check

# Apply the patch to a suspended test process, verify it, then stop that process.
python phoenix_runtime.py --test
```

`--check` and `--test` only read the executable. `--test` creates a suspended
process and terminates it before its entry point runs.

Successful output looks like this:

```text
Phoenix 2.0.101368: signature validation passed
  executable: C:\Users\<you>\AppData\Local\DiscordCanary\phoenix-2.0.101368\DiscordCanary.exe
  size: 531,284,920 bytes
  sha256: cf955bf7...
  grant: file 0xec963a7 -> rva 0xec96fa7; 84 c0 -> 0c 01
  access-screen: file 0x6e0ae1b -> rva 0x6e0ba1b; 89 d8 -> b0 02
  on-disk state: original (runtime-only)
  launcher settings: C:\Users\<you>\AppData\Local\DiscordCanary\launcher_settings.toml
```

## Troubleshooting

| Problem | Fix |
| --- | --- |
| The batch window closes immediately | Open Command Prompt, run `D:\discord\phoenix-runtime\run_phoenix.bat`, and read the error. Usually Python is missing. |
| `64-bit Python 3.10 or newer was not found` | Install 64-bit Python from python.org and enable **Add python.exe to PATH**. |
| `Discord Canary is already running` | Quit Canary completely, including the tray icon, then run the batch file again. |
| `Unsupported build` or a signature error | The installed Phoenix build has different code. No patch was applied and nothing was launched. Check `python phoenix_runtime.py --check` and wait for a helper update. |
| "No Access" still appears | Make sure Canary was started by `run_phoenix.bat`, not by the normal shortcut, autostart, or a self-restart after an update. Quit it fully and relaunch through the helper. |
| Antivirus warning | The helper writes to a suspended child process it just created. That is the intended runtime-only mechanism. No Discord executable is modified. |
| App not found under `%LOCALAPPDATA%\DiscordCanary` | Reinstall Canary from the official download link above, then start it once before using the helper. |

## Discord updates

Canary updates by installing a new `phoenix-<version>` folder. The helper reads
`install-state\phoenix.toml` on every launch and automatically targets the new
build.

If an update changes the relevant code layout, the helper fails closed and
reports an unsupported build instead of launching an unvalidated executable.

After Canary updates or restarts itself, quit it completely and start it again
through `run_phoenix.bat`.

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
| `phoenix_runtime.py` | Runtime helper and build validation. |
| `phoenix_runtime.pyw` | Quiet wrapper for double-clicking. |
| `run_phoenix.bat` | Finds 64-bit Python 3.10+ and starts the helper. |
| `README.md` | This guide. |
| `LICENSE` | MIT license. |
| `.gitignore` | Keeps generated logs and records out of Git. |
| `records/` | Validation records, created after a successful launch. |
| `phoenix-runtime.log` | Local log, created at runtime. |

Verified against Phoenix `2.0.101368`. Other builds are accepted only when all
code signatures match.
