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
from tkinter import filedialog, ttk

SCRIPT_DIR = Path(__file__).resolve().parent
HELPER = SCRIPT_DIR / "phoenix_runtime.py"
DEFAULT_ROOT = Path(os.environ.get(
    "LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "DiscordCanary"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

BACKGROUND = "#111319"
PANEL = "#1b1f2a"
FIELD = "#141822"
BORDER = "#343c4e"
TEXT = "#f3f5fc"
MUTED = "#b3bdd1"
ACCENT = "#b5bdff"
SUCCESS = "#81e0bd"
ERROR = "#ffaaa9"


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
        self.root.title("Phoenix Launcher · Discord Canary")
        self.root.configure(background=BACKGROUND)
        self.path_var = tk.StringVar(value=str(DEFAULT_ROOT))
        self._queue = queue.Queue()
        self._busy = False
        self._configure_styles()
        self._build()
        self.path_var.trace_add("write", self._path_changed)
        self._path_changed()
        self._poll_job = self.root.after(100, self._poll)
        self._startup_job = self.root.after_idle(self.check)
        self.root.bind("<Destroy>", self._on_destroy, add="+")

    def _configure_styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BACKGROUND, foreground=TEXT,
                        font=("Segoe UI", 10))
        style.configure("Card.TFrame", background=PANEL, bordercolor=BORDER,
                        borderwidth=1, relief="solid")
        style.configure("Kicker.TLabel", foreground=ACCENT,
                        font=("Segoe UI", 9, "bold"))
        style.configure("Title.TLabel", font=("Segoe UI", 24, "bold"))
        style.configure("Subtitle.TLabel", foreground=MUTED)
        style.configure("Card.TLabel", background=PANEL)
        style.configure("Section.Card.TLabel", font=("Segoe UI", 11, "bold"))
        style.configure("Hint.Card.TLabel", foreground=MUTED,
                        font=("Segoe UI", 9))
        style.configure("State.Card.TLabel", font=("Segoe UI", 10, "bold"))
        style.configure("TSeparator", background=BORDER)

        style.configure("TEntry", fieldbackground=FIELD, padding=(10, 7),
                        insertcolor=TEXT, selectbackground="#454d8f",
                        selectforeground=TEXT, bordercolor=BORDER,
                        lightcolor=FIELD, darkcolor=FIELD)
        style.map("TEntry", bordercolor=[("focus", ACCENT)],
                  foreground=[("disabled", MUTED)])

        style.configure("TButton", width=-1, padding=(13, 7), background="#282e3d",
                        bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                        focuscolor=ACCENT)
        style.map("TButton", background=[("disabled", PANEL),
                                         ("pressed", "#202533"),
                                         ("active", "#343c50")],
                  foreground=[("disabled", MUTED)],
                  bordercolor=[("focus", ACCENT)])
        style.configure("Accent.TButton", background="#2c3350",
                        foreground=ACCENT, bordercolor="#414b75",
                        lightcolor="#414b75", darkcolor="#414b75")
        style.map("Accent.TButton",
                  background=[("disabled", PANEL), ("pressed", "#252b44"),
                              ("active", "#353e63")],
                  foreground=[("disabled", MUTED)],
                  bordercolor=[("disabled", BORDER), ("focus", ACCENT)])
        style.configure("Primary.TButton", background="#5058ce",
                        foreground="#ffffff", bordercolor="#7078ef",
                        lightcolor="#7078ef", darkcolor="#7078ef",
                        font=("Segoe UI", 10, "bold"))
        style.map("Primary.TButton", background=[("disabled", "#2a2e49"),
                                                 ("pressed", "#444bb6"),
                                                 ("active", "#5961d8")],
                  bordercolor=[("disabled", BORDER), ("focus", ACCENT)])

        style.configure("TScrollbar", troughcolor=FIELD, background=BORDER,
                        bordercolor=FIELD, lightcolor=BORDER, darkcolor=BORDER,
                        arrowcolor=MUTED)
        style.map("TScrollbar", background=[("active", "#4a556d")])
        style.configure("Horizontal.TProgressbar", troughcolor=FIELD,
                        background=ACCENT, bordercolor=BORDER,
                        lightcolor=ACCENT, darkcolor=ACCENT, thickness=7)

    def _build(self):
        outer = ttk.Frame(self.root, padding=(28, 22, 28, 18))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="DISCORD CANARY", style="Kicker.TLabel").pack(
            anchor="w")
        ttk.Label(header, text="Phoenix Launcher", style="Title.TLabel").pack(
            anchor="w", pady=(2, 0))
        ttk.Label(
            header,
            text="Install or update Phoenix, then start Canary with the runtime patch.",
            style="Subtitle.TLabel").pack(anchor="w", pady=(4, 0))

        install = ttk.Frame(outer, style="Card.TFrame", padding=(18, 14, 18, 14))
        install.grid(row=1, column=0, sticky="ew", pady=(20, 12))
        install.columnconfigure(0, weight=1)
        ttk.Label(install, text="Installation",
                  style="Section.Card.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(install, text="Folder or executable",
                  style="Hint.Card.TLabel").grid(row=0, column=1, columnspan=3,
                                                 sticky="e")

        self.path_entry = ttk.Entry(install, textvariable=self.path_var)
        self.path_entry.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.path_entry.bind("<Return>", lambda event: self.check())
        folder = ttk.Button(install, text="Folder...", command=self.browse_folder)
        folder.grid(row=1, column=1, padx=(8, 0), pady=(8, 0))
        exe = ttk.Button(install, text="EXE...", command=self.browse_exe)
        exe.grid(row=1, column=2, padx=(6, 0), pady=(8, 0))
        default = ttk.Button(install, text="Default", command=self.use_default)
        default.grid(row=1, column=3, padx=(6, 0), pady=(8, 0))
        self.path_controls = (self.path_entry, folder, exe, default)

        ttk.Separator(install, orient="horizontal").grid(
            row=2, column=0, columnspan=4, sticky="ew", pady=(14, 12))

        actions = ttk.Frame(install, style="Card.TFrame")
        actions.grid(row=3, column=0, columnspan=4, sticky="ew")
        actions.columnconfigure(0, weight=1)
        ttk.Label(actions, text="Runtime-only: no Discord file is modified.",
                  style="Hint.Card.TLabel").grid(row=0, column=0, sticky="w")
        self.check_button = ttk.Button(
            actions, text="Check install", command=self.check)
        self.check_button.grid(row=0, column=1, padx=(8, 0))
        self.prepare_button = ttk.Button(
            actions, text="Install / Update Phoenix", command=self.prepare,
            style="Accent.TButton")
        self.prepare_button.grid(row=0, column=2, padx=(8, 0))
        self.launch_button = ttk.Button(
            actions, text="Launch Canary", command=self.launch,
            style="Primary.TButton")
        self.launch_button.grid(row=0, column=3, padx=(8, 0))

        activity = ttk.Frame(outer, style="Card.TFrame", padding=(18, 14))
        activity.grid(row=2, column=0, sticky="nsew")
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(2, weight=1)
        ttk.Label(activity, text="Activity", style="Section.Card.TLabel").grid(
            row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(activity, mode="indeterminate", length=96)
        self.progress.grid(row=0, column=1, sticky="e")
        self.progress.grid_remove()
        self.state_label = ttk.Label(activity, style="State.Card.TLabel")
        self.state_label.grid(row=1, column=0, columnspan=2, sticky="w",
                              pady=(4, 8))

        details = ttk.Frame(activity, style="Card.TFrame")
        details.grid(row=2, column=0, columnspan=2, sticky="nsew")
        details.columnconfigure(0, weight=1)
        details.rowconfigure(0, weight=1)
        self.status = tk.Text(
            details, width=1, height=6, wrap="word", state="disabled",
            font=("Consolas", 10), background=FIELD, foreground=TEXT,
            selectbackground="#454d8f", selectforeground=TEXT,
            relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=FIELD, highlightcolor=ACCENT,
            padx=10, pady=8, takefocus=True)
        self.status.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(details, orient="vertical", command=self.status.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.status.configure(yscrollcommand=scrollbar.set)

        self.root.update_idletasks()
        width = max(700, outer.winfo_reqwidth())
        height = max(560, outer.winfo_reqheight())
        self.root.minsize(width, height)
        self.root.geometry(f"{max(860, width)}x{max(600, height)}")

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

    def _path_changed(self, *_):
        self._set_controls()
        if self._busy:
            return
        if self.path_var.get().strip():
            self._show("Ready",
                       "Use Install / Update Phoenix first, then Launch Canary.")
        else:
            self._show("Choose an installation",
                       "Enter a Discord Canary folder or executable above.")

    def check(self):
        self._run("check")

    def prepare(self):
        self._run("prepare")

    def launch(self):
        self._run("launch")

    def _run(self, mode):
        path = self.path_var.get().strip()
        if self._busy or not path:
            return
        if not HELPER.is_file():
            self._show("Helper not found", str(HELPER), ERROR)
            return
        self._busy = True
        self._set_controls()
        self.progress.grid()
        self.progress.start(15)
        if mode == "check":
            self._show("Checking installation…", path, ACCENT)
        elif mode == "prepare":
            self._show("Installing / updating Phoenix…",
                       "Canary will open while Phoenix installs, then close.", ACCENT)
        else:
            self._show("Launching Canary…", path, ACCENT)
        threading.Thread(
            target=self._worker, args=(mode, path), daemon=True).start()

    def _worker(self, mode, path):
        command = [_pythonw(), "-u", str(HELPER), "--target", path]
        if mode == "check":
            command.append("--check")
        elif mode == "prepare":
            command.append("--prepare")
        try:
            process = subprocess.Popen(
                command, cwd=str(SCRIPT_DIR), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", creationflags=CREATE_NO_WINDOW)
            lines = []
            assert process.stdout is not None
            for line in process.stdout:
                text = line.strip()
                if not text:
                    continue
                lines.append(text)
                self._queue.put(("progress", path, text))
            try:
                code = process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
                code = process.wait()
            if code == 0:
                ok = True
                text = "\n".join(lines) or (
                    "Validation passed." if mode == "check"
                    else "Phoenix is ready." if mode == "prepare"
                    else "Canary was launched. The helper exited; "
                         "no background task is running.")
            else:
                ok = False
                errors = [line for line in lines
                          if line.lower().startswith("error:")]
                text = (errors[-1] if errors else "\n".join(lines[-4:])
                        or f"Helper exited with code {code}.")
        except Exception as error:
            ok = False
            text = f"{type(error).__name__}: {error}"
        self._queue.put((mode, path, ok, text))

    def _poll(self):
        try:
            result = self._queue.get_nowait()
        except queue.Empty:
            result = None
        if result is not None:
            if result[0] == "progress":
                self._show_progress(result[1], result[2])
            else:
                self._finish(*result)
        self._poll_job = self.root.after(100, self._poll)

    def _on_destroy(self, event):
        if event.widget is self.root:
            self.root.after_cancel(self._poll_job)
            self.root.after_cancel(self._startup_job)

    def _finish(self, mode, path, ok, text):
        self._busy = False
        self.progress.stop()
        self.progress.grid_remove()
        if path != self.path_var.get().strip():
            self._path_changed()
            return
        self._set_controls()
        if mode == "check":
            title = "Installation check passed" if ok else "Installation check failed"
        elif mode == "prepare":
            title = "Phoenix ready" if ok else "Phoenix install failed"
        else:
            title = "Canary launched" if ok else "Launch failed"
        self._show(title, text, SUCCESS if ok else ERROR)

    def _set_controls(self):
        editing_state = "disabled" if self._busy else "normal"
        for control in self.path_controls:
            control.configure(state=editing_state)
        action_state = editing_state if self.path_var.get().strip() else "disabled"
        self.check_button.configure(state=action_state)
        self.prepare_button.configure(state=action_state)
        self.launch_button.configure(state=action_state)

    def _show(self, title, text, color=MUTED):
        self.state_label.configure(text=title, foreground=color)
        self.status.configure(state="normal")
        self.status.delete("1.0", "end")
        self.status.insert("1.0", text)
        self.status.configure(state="disabled")

    def _show_progress(self, path, text):
        if path != self.path_var.get().strip():
            return
        self.state_label.configure(text="Working…", foreground=ACCENT)
        self.status.configure(state="normal")
        if self.status.get("1.0", "end-1c"):
            self.status.insert("end", "\n")
        self.status.insert("end", text)
        self.status.see("end")
        self.status.configure(state="disabled")


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    root.withdraw()
    PhoenixGui(root)
    root.deiconify()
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
