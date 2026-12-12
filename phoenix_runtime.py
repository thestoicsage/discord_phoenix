r"""Run Discord Canary with Phoenix's access gate bypassed in memory only.

The installer-owned executable is validated read-only. A suspended child
process is created, two verified code bytes are changed in that process's
private memory, and the process is resumed. The executable file is never
written. The helper exits after launch, so it adds no background task.

When the default installation has no Phoenix build yet, use --prepare first.
It writes the Phoenix launcher setting, starts Canary once so its updater
installs the Phoenix build, and closes Canary again. A normal launch only
patches an already-installed Phoenix build.

Usage:
    python phoenix_runtime.py --check
    python phoenix_runtime.py --prepare
    python phoenix_runtime.py --test
    python phoenix_runtime.py --target "C:\path\to\DiscordCanary.exe"
    python phoenix_runtime.py
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import mmap
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_APPDATA = Path(os.environ.get(
    "LOCALAPPDATA", Path.home() / "AppData" / "Local"))
DISCORD_DIR = LOCAL_APPDATA / "DiscordCanary"
SETTINGS_PATH = DISCORD_DIR / "launcher_settings.toml"
RECORDS = SCRIPT_DIR / "records"
LOG_PATH = SCRIPT_DIR / "phoenix-runtime.log"

CAMPAIGN = b"2026-11-phoenix-app-access"
GRANT_PROLOGUE = bytes.fromhex("55 41 57 41 56 41 55 41 54 56 57 53")
MAPPER = bytes.fromhex("80 f9 ff 0f b6 c9 b8 02 00 00 00 0f 45 c1 c3")

GRANT_PATTERN = re.compile(
    rb"\x48\x8b\x85(?P<frame>....)\x48\x8b\x10"
    rb"\x4c\x8d\x05(?P<campaign>....)\x48\x8d\x8d...."
    rb"\x41\xb9\x1a\x00\x00\x00\xe8....\x90"
    rb"\x48\x83\xbd....\xff\x74\x25\x48\x8d\x8d....\xe8....\x90"
    rb"\x48\x8b\x85(?P=frame)\x48\x8b\x08"
    rb"(?P<call>\xe8....)\x90(?P<site>\x84\xc0|\x0c\x01)"
    rb"\x0f\x84(?P<denied>....)\x48\x8b\x85(?P=frame)\x48\x8b\x10",
    re.DOTALL,
)
SELECTOR_PATTERN = re.compile(
    rb"\x48\x85\xc0\x74\x04\x8a\x08\xeb\x02\xb1\xff"
    rb"(?P<mapper>\xe8....)\x90\x89\xc3\x48\x8d\x4d\xc8\xe8...."
    rb"(?P<site>\x89\xd8|\xb0\x02)\x48\x83\xc4\x68\x5b\x5f\x5e\x5d\xc3",
    re.DOTALL,
)

CREATE_SUSPENDED = 0x00000004
CREATE_UNICODE_ENVIRONMENT = 0x00000400
STARTF_USESHOWWINDOW = 0x00000001
SW_SHOWNORMAL = 1
PAGE_EXECUTE_READWRITE = 0x40
PROCESS_TERMINATE = 0x0001
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
ERROR_ALREADY_EXISTS = 183
POLL_INTERVAL = 2.0
PHOENIX_INSTALL_TIMEOUT = 900
MUTEX_NAME = r"Local\DiscordCanaryPhoenixRuntimeAccess"


class PatchError(Exception):
    pass


@dataclass(frozen=True)
class Site:
    name: str
    file_offset: int
    original: bytes
    patched: bytes
    rva: int


@dataclass(frozen=True)
class Validation:
    version: str
    target: Path
    size: int
    sha256: str
    sites: tuple[Site, ...]
    patched_on_disk: bool


class Image:
    """Minimal PE32+ parser with section-aware file-offset and RVA mapping."""

    def __init__(self, data):
        self.data = data
        try:
            if data[:2] != b"MZ":
                raise PatchError("Not a Windows executable.")
            pe = struct.unpack_from("<I", data, 0x3C)[0]
            if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
                raise PatchError("Invalid PE signature.")
            machine, count = struct.unpack_from("<HH", data, pe + 4)
            optional_size = struct.unpack_from("<H", data, pe + 20)[0]
            if machine != 0x8664:
                raise PatchError("Only 64-bit Windows executables are supported.")
            if struct.unpack_from("<H", data, pe + 24)[0] != 0x20B:
                raise PatchError("Only PE32+ executables are supported.")
            table_end = pe + 24 + optional_size + count * 40
            if table_end > len(data):
                raise PatchError("Truncated PE section table.")
            self.preferred_base = struct.unpack_from("<Q", data, pe + 24 + 24)[0]
            self.size_of_image = struct.unpack_from("<I", data, pe + 24 + 56)[0]
            if not 0 < self.size_of_image <= 0x100000000:
                raise PatchError("Invalid PE image size.")
            self.sections = []
            for index in range(count):
                pos = pe + 24 + optional_size + index * 40
                name = data[pos:pos + 8].rstrip(b"\0")
                virtual_size, virtual_address, raw_size, raw_offset = (
                    struct.unpack_from("<IIII", data, pos + 8))
                if raw_size and (raw_offset == 0 or raw_offset + raw_size > len(data)):
                    raise PatchError("Truncated PE section.")
                self.sections.append((name, virtual_address, raw_size, raw_offset))
            text = [s for s in self.sections if s[0] == b".text" and s[2] > 0]
            if len(text) != 1:
                raise PatchError("Executable must have exactly one non-empty .text section.")
            self.text = text[0]
        except (struct.error, IndexError) as error:
            raise PatchError("Invalid PE headers.") from error

    def relative(self, displacement):
        """Resolve a rel32 operand to a raw-file offset through the PE sections."""
        source = next((s for s in self.sections
                       if s[2] and s[3] <= displacement < s[3] + s[2]), None)
        if source is None:
            raise PatchError("Relative operand is outside mapped sections.")
        operand = struct.unpack_from("<i", self.data, displacement)[0]
        rva = source[1] + (displacement - source[3]) + 4 + operand
        target = next((s for s in self.sections
                       if s[2] and s[1] <= rva < s[1] + s[2]), None)
        if target is None:
            raise PatchError("Relative target is outside mapped sections.")
        return target[3] + rva - target[1]

    def rva(self, file_offset):
        for name, virtual_address, raw_size, raw_offset in self.sections:
            if raw_size and raw_offset <= file_offset < raw_offset + raw_size:
                value = virtual_address + file_offset - raw_offset
                if value >= self.size_of_image:
                    raise PatchError("Patch site is outside the PE image.")
                return value
        raise PatchError("Patch site is outside the PE sections.")

    def unique(self, pattern, name):
        start, size = self.text[3], self.text[2]
        matches = list(pattern.finditer(self.data, start, start + size))
        if len(matches) != 1:
            raise PatchError(
                f"Unsupported build: {name} has {len(matches)} matches; no patch applied.")
        return matches[0]

    def sites(self):
        grant = self.unique(GRANT_PATTERN, "Phoenix grant check")
        campaign = self.relative(grant.start("campaign"))
        if self.data[campaign:campaign + len(CAMPAIGN)] != CAMPAIGN:
            raise PatchError("Grant check references an unexpected campaign.")
        function = self.relative(grant.start("call") + 1)
        if self.data[function:function + len(GRANT_PROLOGUE)] != GRANT_PROLOGUE:
            raise PatchError("Unexpected grant-check function.")
        denied = self.relative(grant.start("denied"))
        expected = b"\x48\x8b\x85" + grant.group("frame") + b"\x48\x8b\x08"
        if self.data[denied:denied + len(expected)] != expected:
            raise PatchError("Unexpected denial branch.")

        selector = self.unique(SELECTOR_PATTERN, "access-screen selector")
        mapper = self.relative(selector.start("mapper") + 1)
        if self.data[mapper:mapper + len(MAPPER)] != MAPPER:
            raise PatchError("Unexpected optional-gate state mapping.")

        raw_sites = (
            Site("grant", grant.start("site"), b"\x84\xc0", b"\x0c\x01", 0),
            Site("access-screen", selector.start("site"), b"\x89\xd8", b"\xb0\x02", 0),
        )
        states = []
        for site in raw_sites:
            actual = bytes(self.data[site.file_offset:site.file_offset + len(site.original)])
            if actual == site.original:
                states.append("original")
            elif actual == site.patched:
                states.append("patched")
            else:
                raise PatchError(f"Unexpected bytes at {site.name}.")
        if len(set(states)) != 1:
            raise PatchError(
                "The executable has a partial access patch on disk; restore it first.")
        sites = tuple(Site(s.name, s.file_offset, s.original, s.patched,
                           self.rva(s.file_offset)) for s in raw_sites)
        return sites, states[0] == "patched"


def _read_version(root):
    state_path = Path(root) / "install-state" / "phoenix.toml"
    if not state_path.is_file():
        return None
    state = state_path.read_text(encoding="utf-8")
    match = re.search(r'(?m)^\s*next\s*=\s*"(\d+\.\d+\.\d+)"\s*$', state)
    return match.group(1) if match else None


def _version_key(folder):
    match = re.fullmatch(r"phoenix-(\d+)\.(\d+)\.(\d+)", folder.name)
    return tuple(int(part) for part in match.groups()) if match else (0, 0, 0)


def _find_executable(folder):
    folder = Path(folder)
    preferred = folder / "DiscordCanary.exe"
    if preferred.is_file():
        return preferred
    exes = sorted(
        (path for path in folder.glob("*.exe") if path.is_file()),
        key=lambda path: path.name.lower())
    return exes[0] if exes else None


def _explicit_target(target, root=None):
    target = Path(target).resolve()
    version = None
    match = re.fullmatch(r"phoenix-(\d+\.\d+\.\d+)", target.parent.name)
    if match:
        version = match.group(1)
    if version is None:
        version = _read_version(target.parent)
    if version is None:
        version = _read_version(target.parent.parent)
    if version is None and root is not None:
        version = _read_version(root)
    return (version or "custom"), target


def selected_target(root=DISCORD_DIR, target=None):
    root = Path(root).resolve()
    if target is not None:
        candidate = Path(target).expanduser()
        if candidate.is_dir():
            candidate = candidate.resolve()
            match = re.fullmatch(r"phoenix-(\d+\.\d+\.\d+)", candidate.name)
            if match:
                exe = _find_executable(candidate)
                if exe is not None:
                    return _explicit_target(exe, candidate.parent)
            if (candidate / "install-state" / "phoenix.toml").is_file():
                return selected_target(candidate)
            folders = sorted(
                (path for path in candidate.glob("phoenix-*") if path.is_dir()),
                key=_version_key, reverse=True)
            for folder in folders:
                exe = _find_executable(folder)
                if exe is not None:
                    return _explicit_target(exe, candidate)
            if (candidate / "install-state").is_dir():
                raise PatchError(
                    f"Discord Canary Phoenix is not installed under {candidate}. "
                    "Use Install / Update Phoenix in the launcher (or run "
                    "--prepare) so Canary can install it, or use EXE... to "
                    "select the actual executable.")
            exe = _find_executable(candidate)
            if exe is not None:
                return _explicit_target(exe, candidate.parent)
            raise PatchError(f"No Discord Canary executable found under {candidate}.")
        if not candidate.is_file():
            raise PatchError(f"Selected Discord Canary path does not exist: {candidate}")
        return _explicit_target(candidate, root)

    state_path = root / "install-state" / "phoenix.toml"
    version = None
    if state_path.is_file():
        version = _read_version(root)
        if version is None:
            raise PatchError(
                f"Cannot safely determine the installed Phoenix version from {state_path}.")
    else:
        candidates = []
        for folder in root.glob("phoenix-*"):
            match = re.fullmatch(r"phoenix-(\d+\.\d+\.\d+)", folder.name)
            if match and (folder / "DiscordCanary.exe").is_file():
                key = tuple(int(part) for part in match.group(1).split("."))
                candidates.append((key, match.group(1)))
        if not candidates:
            raise PatchError(
                f"Discord Canary Phoenix is not installed under {root}. "
                "Use Install / Update Phoenix in the launcher (or run "
                "--prepare) so Canary can install it.")
        version = max(candidates)[1]
    target = (root / f"phoenix-{version}" / "DiscordCanary.exe").resolve()
    if not target.is_file():
        raise PatchError(f"Installed executable is missing: {target}")
    try:
        target.relative_to(root)
    except ValueError as error:
        raise PatchError("Installed executable is outside the Discord Canary folder.") from error
    return version, target


def ensure_launcher_settings(discord_dir=DISCORD_DIR, settings_path=SETTINGS_PATH):
    """Create or update launcher_settings.toml with distribution = "phoenix"."""
    discord_dir = Path(discord_dir)
    settings_path = Path(settings_path)
    discord_dir.mkdir(parents=True, exist_ok=True)
    desired = 'distribution = "phoenix"'
    original = None
    lines = []
    if settings_path.exists():
        original = settings_path.read_text(encoding="utf-8")
        lines = original.splitlines()
    result = []
    replaced = False
    for line in lines:
        if re.match(r'^\s*distribution\s*=', line):
            if not replaced:
                result.append(desired)
                replaced = True
        else:
            result.append(line)
    if not replaced:
        result.insert(0, desired)
    new_text = "\n".join(result) + "\n"
    if original == new_text:
        return settings_path
    if original is not None:
        backup = settings_path.with_name(settings_path.name + ".bak")
        if not backup.exists():
            backup.write_text(original, encoding="utf-8")
    temporary = settings_path.with_name(
        f".{settings_path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(new_text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, settings_path)
    finally:
        if temporary.exists():
            temporary.unlink()
    logging.info("Ensured %s contains %s", settings_path, desired)
    return settings_path


def phoenix_installed(root=DISCORD_DIR):
    """Return True when the Phoenix distribution is fully installed under root."""
    root = Path(root)
    state_path = root / "install-state" / "phoenix.toml"
    if not state_path.is_file():
        return False
    try:
        version = _read_version(root)
    except OSError:
        return False
    if version is None:
        return False
    executable = root / f"phoenix-{version}" / "DiscordCanary.exe"
    return executable.is_file()


def _running_build(win, root=DISCORD_DIR):
    """True when the Canary app (not the root launcher) is running from root."""
    root = Path(root)
    for _, path in win.list_canary_processes():
        if path.name.lower() == "discordcanary.exe" and path.parent.parent == root:
            return True
    return False


def _stock_launch_command(root=DISCORD_DIR):
    """Command that starts Canary through its own launcher."""
    root = Path(root)
    launcher = root / "DiscordCanary.exe"
    if launcher.is_file():
        return [str(launcher)]
    update = root / "Update.exe"
    if update.is_file():
        return [str(update), "--processStart", "DiscordCanary.exe"]
    return None


def wait_for_phoenix(root=DISCORD_DIR, timeout=PHOENIX_INSTALL_TIMEOUT):
    """Block until Canary's updater has installed the Phoenix build."""
    deadline = time.monotonic() + timeout
    last_note = time.monotonic()
    while True:
        if phoenix_installed(root):
            try:
                return selected_target(root)
            except PatchError:
                pass
        if time.monotonic() >= deadline:
            raise PatchError(
                "Timed out waiting for Discord Canary to install the Phoenix "
                "build. Launch Canary normally once from the Start menu or "
                "desktop shortcut, let the update finish, then try again.")
        if time.monotonic() - last_note >= 30:
            print("  still waiting for the Phoenix update to finish...",
                  flush=True)
            last_note = time.monotonic()
        time.sleep(POLL_INTERVAL)


def wait_for_running_build(win, root=DISCORD_DIR, timeout=300):
    """Wait until the Canary launcher has started the app it just installed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _running_build(win, root):
            return True
        time.sleep(0.5)
    return False


def stop_canary(win, root=DISCORD_DIR, timeout=30):
    """Close every Discord Canary process running from root. Returns a count."""
    root_key = _path_key(root)
    deadline = time.monotonic() + timeout
    stopped = 0
    while True:
        running = [
            pid for pid, path in win.list_canary_processes()
            if _path_key(path).startswith(root_key + os.sep)]
        if not running:
            return stopped
        for pid in running:
            if win.terminate_pid(pid):
                stopped += 1
        if time.monotonic() >= deadline:
            raise PatchError(
                "Discord Canary is still running and could not be closed. "
                "Quit it completely (including the tray icon) and try again.")
        time.sleep(0.25)


def prepare_phoenix(win):
    """Write the Phoenix setting, let Canary install/update, then close it."""
    root = DISCORD_DIR
    print("Step 1/3: launcher_settings.toml points at the Phoenix distribution.",
          flush=True)
    closed = stop_canary(win, root)
    if closed:
        print("  closed a running Discord Canary first.", flush=True)
    launcher = _stock_launch_command(root)
    if launcher is None:
        raise PatchError(
            f"Discord Canary's launcher was not found under {root}. Install "
            "Discord Canary and open it once, then try again.")

    print("Step 2/3: starting Discord Canary to install or update Phoenix. "
          "This can take a few minutes on the first run...", flush=True)
    try:
        subprocess.Popen(launcher, cwd=str(root))
    except OSError as error:
        raise PatchError(
            f"Could not start Discord Canary to install Phoenix: {error}") from error

    wait_for_phoenix(root)
    if not wait_for_running_build(win, root):
        print("  could not confirm that Canary opened; continuing.",
              flush=True)
    print("Step 3/3: closing Canary...", flush=True)
    stop_canary(win, root)
    # The updater can race us and respawn the app while it settles.
    time.sleep(2)
    stop_canary(win, root)
    version, target = selected_target(root)
    print(f"Phoenix {version} is ready. Click Launch Canary to start it.",
          flush=True)
    return version, target


def validate(version, target):
    with target.open("rb") as stream:
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            image = Image(data)
            sites, patched_on_disk = image.sites()
            digest = hashlib.sha256(data).hexdigest()
            size = len(data)
    return Validation(version, target, size, digest, sites, patched_on_disk)


def record_payload(validation):
    return {
        "schema": 2,
        "mode": "runtime",
        "version": validation.version,
        "executable": str(validation.target),
        "size": validation.size,
        "sha256": validation.sha256,
        "sites": [
            {
                "name": site.name,
                "file_offset": site.file_offset,
                "rva": site.rva,
                "original": site.original.hex(),
                "patched": site.patched.hex(),
            }
            for site in validation.sites
        ],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def save_record(validation, records=RECORDS):
    records.mkdir(exist_ok=True)
    suffix = (f"custom-{validation.sha256[:12]}"
              if validation.version == "custom" else validation.version)
    path = records / f"runtime-{suffix}.json"
    payload = record_payload(validation)
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise PatchError(f"Existing runtime record is unreadable: {path}") from error
        for key in ("schema", "mode", "version", "size", "sha256", "sites"):
            if existing.get(key) != payload[key]:
                raise PatchError(
                    f"Existing runtime record does not match this build: {path}. "
                    "Move it aside only if you trust the new executable.")
        return
    temporary = records / f".runtime-{validation.version}.{os.getpid()}.tmp"
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def print_validation(validation):
    label = (validation.version if validation.version != "custom"
             else "custom build")
    print(f"Phoenix {label}: signature validation passed")
    print(f"  executable: {validation.target}")
    print(f"  size: {validation.size:,} bytes")
    print(f"  sha256: {validation.sha256}")
    for site in validation.sites:
        print(f"  {site.name}: file {site.file_offset:#x} -> rva {site.rva:#x}; "
              f"{site.original.hex(' ')} -> {site.patched.hex(' ')}")
    print("  on-disk state: original (runtime-only)")
    print(f"  launcher settings: {SETTINGS_PATH}")


def show_error(error, check_only=False):
    message = (f"{error}\n\nNo unvalidated build was launched.\n"
               f"Log: {LOG_PATH}")
    if check_only or sys.stderr is not None:
        print(f"Error: {error}", file=sys.stderr or sys.__stderr__)
        return
    try:
        ctypes.windll.user32.MessageBoxW(
            None, message, "Discord Canary runtime helper", 0x10)
    except Exception:
        pass


def clean_app_args(items):
    result = []
    skip = False
    for item in items:
        if skip:
            skip = False
            continue
        if item == "--":
            continue
        if item == "--processStart":
            skip = True
            continue
        if item.startswith("--processStart="):
            continue
        result.append(item)
    return result


class PROCESS_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("ExitStatus", ctypes.c_long),
        ("PebBaseAddress", ctypes.c_void_p),
        ("AffinityMask", ctypes.c_void_p),
        ("BasePriority", ctypes.c_long),
        ("UniqueProcessId", ctypes.c_void_p),
        ("InheritedFromUniqueProcessId", ctypes.c_void_p),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class Win32:
    def __init__(self):
        if os.name != "nt":
            raise PatchError("This helper only runs on Windows.")
        if struct.calcsize("P") != 8:
            raise PatchError("64-bit Python is required.")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        self._prototypes()

    def _prototypes(self):
        k32 = self.kernel32
        k32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
        k32.CreateProcessW.restype = wintypes.BOOL
        k32.ResumeThread.argtypes = [wintypes.HANDLE]
        k32.ResumeThread.restype = wintypes.DWORD
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateProcess.restype = wintypes.BOOL
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k32.ReadProcessMemory.restype = wintypes.BOOL
        k32.WriteProcessMemory.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k32.WriteProcessMemory.restype = wintypes.BOOL
        k32.VirtualProtectEx.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        k32.VirtualProtectEx.restype = wintypes.BOOL
        k32.FlushInstructionCache.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t]
        k32.FlushInstructionCache.restype = wintypes.BOOL
        k32.CreateMutexW.argtypes = [
            ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32NextW.restype = wintypes.BOOL
        k32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.ntdll.NtQueryInformationProcess.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
            wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
        self.ntdll.NtQueryInformationProcess.restype = ctypes.c_long

    def close(self, handle):
        if handle:
            self.kernel32.CloseHandle(handle)

    def read(self, process, address, size):
        buffer = ctypes.create_string_buffer(size)
        read = ctypes.c_size_t()
        ok = self.kernel32.ReadProcessMemory(
            process, ctypes.c_void_p(address), buffer, size, ctypes.byref(read))
        if not ok or read.value != size:
            raise PatchError(
                f"Unable to read process memory at {address:#x}: "
                f"{ctypes.WinError(ctypes.get_last_error())}")
        return buffer.raw

    def write(self, process, address, data):
        old = wintypes.DWORD()
        if not self.kernel32.VirtualProtectEx(
                process, ctypes.c_void_p(address), len(data),
                PAGE_EXECUTE_READWRITE, ctypes.byref(old)):
            raise PatchError(
                f"Unable to make process memory writable at {address:#x}: "
                f"{ctypes.WinError(ctypes.get_last_error())}")
        try:
            buffer = ctypes.create_string_buffer(data, len(data))
            written = ctypes.c_size_t()
            if not self.kernel32.WriteProcessMemory(
                    process, ctypes.c_void_p(address), buffer, len(data),
                    ctypes.byref(written)) or written.value != len(data):
                raise PatchError(
                    f"Unable to write process memory at {address:#x}: "
                    f"{ctypes.WinError(ctypes.get_last_error())}")
            if not self.kernel32.FlushInstructionCache(
                    process, ctypes.c_void_p(address), len(data)):
                raise PatchError(
                    f"Unable to flush the instruction cache at {address:#x}: "
                    f"{ctypes.WinError(ctypes.get_last_error())}")
        finally:
            restored = wintypes.DWORD()
            self.kernel32.VirtualProtectEx(
                process, ctypes.c_void_p(address), len(data),
                old.value, ctypes.byref(restored))


    def create_suspended(self, target, app_args):
        command_line = subprocess.list2cmdline([str(target), *app_args])
        command_buffer = ctypes.create_unicode_buffer(command_line)
        startup = STARTUPINFOW()
        startup.cb = ctypes.sizeof(startup)
        startup.dwFlags = STARTF_USESHOWWINDOW
        startup.wShowWindow = SW_SHOWNORMAL
        info = PROCESS_INFORMATION()
        flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT
        ok = self.kernel32.CreateProcessW(
            str(target), command_buffer, None, None, False, flags, None,
            str(target.parent), ctypes.byref(startup), ctypes.byref(info))
        if not ok:
            raise PatchError(
                f"Could not start Discord Canary: "
                f"{ctypes.WinError(ctypes.get_last_error())}")
        return info

    def query_image_base(self, process):
        info = PROCESS_BASIC_INFORMATION()
        returned = wintypes.ULONG()
        status = self.ntdll.NtQueryInformationProcess(
            process, 0, ctypes.byref(info), ctypes.sizeof(info),
            ctypes.byref(returned))
        if status != 0:
            raise PatchError(
                f"Could not query the new process (NTSTATUS {status & 0xffffffff:#x}).")
        peb = int(info.PebBaseAddress or 0)
        if not peb:
            raise PatchError("The new process has no PEB address.")
        base = struct.unpack("<Q", self.read(process, peb + 0x10, 8))[0]
        if not base or base % 0x1000:
            raise PatchError("The new process has an invalid image base.")
        header = self.read(process, base, 0x40)
        if header[:2] != b"MZ":
            raise PatchError("The new process image header is not valid.")
        pe_offset = struct.unpack_from("<I", header, 0x3C)[0]
        if pe_offset > 0x1000 or self.read(process, base + pe_offset, 4) != b"PE\0\0":
            raise PatchError("The new process image is not a valid PE executable.")
        return base

    def patch_process(self, process, base, sites):
        addresses = []
        for site in sites:
            address = base + site.rva
            current = self.read(process, address, len(site.original))
            if current == site.patched:
                raise PatchError(
                    f"{site.name} is already patched in the new process; refusing to launch.")
            if current != site.original:
                raise PatchError(
                    f"{site.name} has unexpected bytes in the new process "
                    f"({current.hex(' ')}); refusing to launch.")
            addresses.append((site, address))
        for site, address in addresses:
            self.write(process, address, site.patched)
        for site, address in addresses:
            if self.read(process, address, len(site.patched)) != site.patched:
                raise PatchError(f"{site.name} did not verify after the memory write.")

    def resume(self, thread):
        result = self.kernel32.ResumeThread(thread)
        if result == 0xFFFFFFFF:
            raise PatchError(
                f"Could not resume Discord Canary: "
                f"{ctypes.WinError(ctypes.get_last_error())}")

    def terminate(self, process):
        try:
            if not self.kernel32.TerminateProcess(process, 1):
                return
            self.kernel32.WaitForSingleObject(process, 5000)
        except Exception:
            logging.exception("Could not terminate the suspended process")

    def terminate_pid(self, pid):
        handle = self.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
        if not handle:
            return False
        try:
            return bool(self.kernel32.TerminateProcess(handle, 1))
        except Exception:
            logging.exception("Could not terminate process %s", pid)
            return False
        finally:
            self.kernel32.CloseHandle(handle)

    def close_process_info(self, info):
        if info.hThread:
            self.kernel32.CloseHandle(info.hThread)
        if info.hProcess:
            self.kernel32.CloseHandle(info.hProcess)

    def create_mutex(self, name):
        handle = self.kernel32.CreateMutexW(None, False, name)
        if not handle:
            raise PatchError(
                f"Could not create the launcher mutex: "
                f"{ctypes.WinError(ctypes.get_last_error())}")
        return handle, ctypes.get_last_error() == ERROR_ALREADY_EXISTS

    def _process_path(self, pid):
        handle = self.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not self.kernel32.QueryFullProcessImageNameW(
                    handle, 0, buffer, ctypes.byref(size)):
                return None
            return buffer.value
        finally:
            self.kernel32.CloseHandle(handle)

    def list_canary_processes(self):
        snapshot = self.kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        invalid = ctypes.c_void_p(-1).value
        if not snapshot or snapshot == invalid:
            raise PatchError(
                f"Could not enumerate processes: "
                f"{ctypes.WinError(ctypes.get_last_error())}")
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        result = []
        try:
            ok = self.kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.lower() == "discordcanary.exe":
                    path = self._process_path(entry.th32ProcessID)
                    if path:
                        result.append((entry.th32ProcessID, Path(path)))
                ok = self.kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            self.kernel32.CloseHandle(snapshot)
        return result

    def process_patch_state(self, pid, sites):
        handle = self.kernel32.OpenProcess(
            PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
        if not handle:
            return "unknown"
        try:
            base = self.query_image_base(handle)
            states = []
            for site in sites:
                current = self.read(handle, base + site.rva, len(site.original))
                if current == site.patched:
                    states.append("patched")
                elif current == site.original:
                    states.append("original")
                else:
                    return "unknown"
            if all(state == "patched" for state in states):
                return "patched"
            if all(state == "original" for state in states):
                return "original"
            return "unknown"
        except PatchError:
            return "unknown"
        finally:
            self.kernel32.CloseHandle(handle)

    def existing_state(self, root, target, sites):
        target_key = _path_key(target)
        root_key = _path_key(root)
        root_launcher_key = _path_key(root / "DiscordCanary.exe")
        matches = []
        for pid, path in self.list_canary_processes():
            key = _path_key(path)
            if key == target_key:
                matches.append((pid, "target"))
            elif key == root_launcher_key or (
                    key.startswith(root_key + os.sep)
                    and path.name.lower() == "discordcanary.exe"):
                matches.append((pid, "other"))
        if not matches:
            return None
        if any(kind == "other" for _, kind in matches):
            return "other"
        states = [self.process_patch_state(pid, sites) for pid, _ in matches]
        if all(state == "patched" for state in states):
            return "patched"
        if all(state == "original" for state in states):
            return "original"
        return "unknown"


def _path_key(path):
    return os.path.normcase(os.path.abspath(str(path)))


def launch_suspended(win, target, sites, app_args=(), test=False):
    info = win.create_suspended(target, app_args)
    try:
        base = win.query_image_base(info.hProcess)
        win.patch_process(info.hProcess, base, sites)
        if test:
            win.terminate(info.hProcess)
            logging.info("Suspended memory test passed for %s", target)
            return
        win.resume(info.hThread)
        logging.info("Launched %s with the in-memory Phoenix access patch", target)
    except BaseException:
        win.terminate(info.hProcess)
        raise
    finally:
        win.close_process_info(info)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true",
        help="validate the installed build without launching it")
    parser.add_argument(
        "--prepare", action="store_true",
        help="write the Phoenix launcher setting, install or update Phoenix, "
             "then close Canary")
    parser.add_argument(
        "--test", action="store_true",
        help="validate and test the memory patch on a suspended process, then stop it")
    parser.add_argument(
        "--launch", action="store_true",
        help="launch Canary (the default action)")
    parser.add_argument(
        "--target", metavar="PATH",
        help="Discord Canary install folder or executable to use")
    args, extra = parser.parse_known_args(argv)
    if sum([args.check, args.prepare, args.test]) > 1:
        parser.error("--check, --prepare, and --test are mutually exclusive")
    app_args = clean_app_args(extra)

    logging.basicConfig(
        filename=LOG_PATH, level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")

    win = None
    mutex = None
    try:
        ensure_launcher_settings()
        if args.check:
            version, target = selected_target(DISCORD_DIR, args.target)
            validation = validate(version, target)
            if validation.patched_on_disk:
                raise PatchError(
                    "The installed executable contains the access patch on disk. "
                    "This helper is runtime-only; restore the original executable first.")
            print_validation(validation)
            return 0

        win = Win32()
        mutex, already_running = win.create_mutex(MUTEX_NAME)
        if already_running:
            logging.info("Another runtime helper is already launching Canary; exiting.")
            return 0

        if args.prepare:
            prepare_phoenix(win)
            return 0

        version, target = selected_target(DISCORD_DIR, args.target)

        validation = validate(version, target)
        if validation.patched_on_disk:
            raise PatchError(
                "The installed executable contains the access patch on disk. "
                "This helper is runtime-only; restore the original executable first.")
        if args.test:
            launch_suspended(win, target, validation.sites, test=True)
            print(f"Runtime patch test passed for Phoenix {version}; "
                  "the suspended test process was terminated.")
            for site in validation.sites:
                print(f"  {site.name}: rva {site.rva:#x}; "
                      f"{site.original.hex(' ')} -> {site.patched.hex(' ')}")
            return 0

        target_root = (target.parent.parent
                       if re.fullmatch(r"phoenix-\d+\.\d+\.\d+", target.parent.name)
                       else target.parent)
        state = win.existing_state(target_root, target, validation.sites)
        if state == "patched":
            logging.info("Canary is already running with the runtime patch; exiting.")
            return 0
        if state is not None:
            raise PatchError(
                "Discord Canary is already running. Fully quit it (including "
                "the tray icon), then launch it again through this helper.")

        save_record(validation)
        launch_suspended(
            win, target, validation.sites, app_args=app_args, test=False)
        return 0
    except Exception as error:
        logging.exception("Phoenix runtime helper failed")
        show_error(error, check_only=args.check or args.test)
        return 1
    finally:
        if mutex and win:
            win.close(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
