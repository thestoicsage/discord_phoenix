"""Graphical launcher for the runtime-only Discord Canary Phoenix helper."""

from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import sys
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

SCRIPT_DIR = Path(__file__).resolve().parent
HELPER = SCRIPT_DIR / "phoenix_runtime.py"
DEFAULT_ROOT = Path(os.environ.get(
    "LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "DiscordCanary"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _pythonw():
    executable = Path(sys.executable)
    if executable.name.lower() == "python.exe":
        candidate = executable.with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return str(executable)


class PhoenixGui:
    def __init__(self, root):
        self.root = root
        self.root.title("Discord Canary Phoenix Launcher")
        self.root.minsize(700, 470)
        self.path_var = tk.StringVar(value=str(DEFAULT_ROOT))
        self._queue = queue.Queue()
        self._busy = False
        self._build()
        self.root.after(100, self._poll)
        self.root.after(250, lambda: self.check(quiet=True))

    def _build(self):
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        ttk.Label(
            outer,
            text="Discord Canary location (folder or DiscordCanary.exe)"
        ).grid(row=0, column=0, columnspan=5, sticky="w")

        ttk.Entry(outer, textvariable=self.path_var).grid(
            row=1, column=0, sticky="ew", pady=(4, 4))
        ttk.Button(outer, text="Folder...", command=self.browse_folder).grid(
            row=1, column=1, padx=(8, 0), pady=(4, 4))
        ttk.Button(outer, text="EXE...", command=self.browse_exe).grid(
            row=1, column=2, padx=(8, 0), pady=(4, 4))
        ttk.Button(outer, text="Use default", command=self.use_default).grid(
            row=1, column=3, padx=(8, 0), pady=(4, 4))

        ttk.Label(
            outer,
            text=("Default: %LOCALAPPDATA%\\DiscordCanary. If the executable "
                  "was renamed or installed elsewhere, use EXE..."),
            foreground="#666666"
        ).grid(row=2, column=0, columnspan=5, sticky="w", pady=(0, 10))

        ttk.Label(outer, text="Status").grid(
            row=3, column=0, columnspan=5, sticky="w")
        self.status = ScrolledText(
            outer, height=10, wrap="word", state="disabled",
            font=("Consolas", 9), relief="solid", borderwidth=1)
        self.status.grid(
            row=4, column=0, columnspan=5, sticky="nsew", pady=(4, 10))

        actions = ttk.Frame(outer)
        actions.grid(row=5, column=0, columnspan=5, sticky="ew")
        actions.columnconfigure(0, weight=1)
        self.check_button = ttk.Button(
            actions, text="Check install", command=self.check)
        self.check_button.grid(row=0, column=1, padx=(0, 8))
        self.launch_button = ttk.Button(
            actions, text="Launch Canary", command=self.launch)
        self.launch_button.grid(row=0, column=2)

        ttk.Label(
            outer, text=f"Helper: {HELPER}", foreground="#666666"
        ).grid(row=6, column=0, columnspan=5, sticky="w", pady=(10, 0))

    def _initial_dir(self):
        current = Path(self.path_var.get().strip() or DEFAULT_ROOT)
        if current.is_file():
            return current.parent
        if current.is_dir():
            return current
        return DEFAULT_ROOT if DEFAULT_ROOT.is_dir() else Path.home()

    def browse_folder(self):
        selected = filedialog.askdirectory(
            parent=self.root,
            title="Select the Discord Canary folder",
            initialdir=str(self._initial_dir()))
        if selected:
            self.path_var.set(selected)
            self.check()

    def browse_exe(self):
        selected = filedialog.askopenfilename(
            parent=self.root,
            title="Select DiscordCanary.exe",
            initialdir=str(self._initial_dir()),
            filetypes=[("Discord Canary executable", "*.exe"),
                       ("All files", "*.*")])
        if selected:
            self.path_var.set(selected)
            self.check()

    def use_default(self):
        self.path_var.set(str(DEFAULT_ROOT))
        self.check()

    def check(self, quiet=False):
        path = self.path_var.get().strip()
        if not path:
            self._show("Select a Discord Canary folder or executable.")
            return
        self._run("check", path, quiet)

    def launch(self):
        path = self.path_var.get().strip()
        if not path:
            self._show("Select a Discord Canary folder or executable.")
            return
        self._run("launch", path, False)

    def _run(self, mode, path, quiet):
        if self._busy:
            return
        if not HELPER.is_file():
            text = f"Helper not found:\n{HELPER}"
            self._show(text)
            if not quiet:
                messagebox.showerror(
                    "Discord Canary Phoenix Launcher", text, parent=self.root)
            return
        self._busy = True
        self._set_buttons(False)
        self._show("Checking the selected installation..." if mode == "check"
                   else "Validating and launching Canary...")
        threading.Thread(
            target=self._worker, args=(mode, path, quiet), daemon=True).start()

    def _worker(self, mode, path, quiet):
        command = [_pythonw(), str(HELPER), "--target", path]
        if mode == "check":
            command.append("--check")
        try:
            result = subprocess.run(
                command, cwd=str(SCRIPT_DIR), capture_output=True, text=True,
                timeout=300, creationflags=CREATE_NO_WINDOW)
            output = (result.stdout or "").strip()
            error = (result.stderr or "").strip()
            ok = result.returncode == 0
            if ok:
                text = output or (
                    "Validation passed." if mode == "check"
                    else "Canary was launched. The helper exited; "
                         "no background task is running.")
            else:
                text = (error or output
                        or f"Helper exited with code {result.returncode}.")
        except Exception as error:
            ok = False
            text = f"{type(error).__name__}: {error}"
        self._queue.put((ok, text, quiet))

    def _poll(self):
        try:
            while True:
                ok, text, quiet = self._queue.get_nowait()
                self._finish(ok, text, quiet)
        except queue.Empty:
            pass
        try:
            if self.root.winfo_exists():
                self.root.after(100, self._poll)
        except tk.TclError:
            pass

    def _finish(self, ok, text, quiet):
        self._busy = False
        self._set_buttons(True)
        self._show(text)
        if not ok and not quiet:
            messagebox.showerror(
                "Discord Canary Phoenix Launcher", text, parent=self.root)

    def _set_buttons(self, enabled):
        state = "normal" if enabled else "disabled"
        self.check_button.configure(state=state)
        self.launch_button.configure(state=state)

    def _show(self, text):
        self.status.configure(state="normal")
        self.status.delete("1.0", "end")
        self.status.insert("1.0", text)
        self.status.configure(state="disabled")


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    PhoenixGui(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        ctypes.windll.user32.MessageBoxW(
            None, traceback.format_exc(),
            "Discord Canary Phoenix Launcher", 0x10)
        raise SystemExit(1)
