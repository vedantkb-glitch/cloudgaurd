"""CloudGuard AI Windows GUI launcher.

Double-click this .pyw file, enter the CloudGuard URL and one-time token,
then click Start Agent. The token is kept in process memory and environment
variables only; it is not written to disk by this launcher.
"""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.request import urlopen, Request
from pathlib import Path

APP_DIR = Path.home() / "CloudGuardAgent"

def download(url, destination):
    request = Request(url, headers={"User-Agent": "CloudGuard-Agent-Launcher/1.0"})
    with urlopen(request, timeout=20) as response:
        destination.write_bytes(response.read())

class Launcher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CloudGuard AI — Agent Launcher")
        self.geometry("620x470")
        self.minsize(560, 420)
        self.process = None
        self.messages = queue.Queue()
        self.url = tk.StringVar(value="http://127.0.0.1:8000")
        self.token = tk.StringVar()
        self.interval = tk.StringVar(value="30")
        self.status = tk.StringVar(value="Ready — enter the token shown in CloudGuard.")
        self.build_ui()
        self.after(250, self.drain_messages)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def build_ui(self):
        pad = {"padx": 16, "pady": 7}
        ttk.Label(self, text="CloudGuard AI Agent", font=("Segoe UI", 18, "bold")).pack(anchor="w", **pad)
        ttk.Label(self, text="This window installs and runs the local monitoring agent. The token is used only in memory.", wraplength=570).pack(anchor="w", **pad)
        form = ttk.Frame(self); form.pack(fill="x", **pad)
        ttk.Label(form, text="CloudGuard URL").grid(row=0, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.url, width=58).grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Label(form, text="One-time agent token").grid(row=1, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.token, show="•", width=58).grid(row=1, column=1, sticky="ew", pady=5)
        ttk.Label(form, text="Interval (seconds)").grid(row=2, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.interval, width=12).grid(row=2, column=1, sticky="w", pady=5)
        form.columnconfigure(1, weight=1)
        buttons = ttk.Frame(self); buttons.pack(anchor="w", **pad)
        self.start_button = ttk.Button(buttons, text="Install dependencies and start", command=self.start)
        self.start_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Stop agent", command=self.stop).pack(side="left")
        ttk.Label(self, textvariable=self.status, foreground="#8b1e2d", wraplength=570).pack(anchor="w", **pad)
        self.log = tk.Text(self, height=13, state="disabled", font=("Consolas", 9))
        self.log.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def write_log(self, text):
        self.messages.put(text.rstrip())

    def drain_messages(self):
        try:
            while True:
                line = self.messages.get_nowait()
                self.log.configure(state="normal"); self.log.insert("end", line + "\n"); self.log.see("end"); self.log.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(250, self.drain_messages)

    def start(self):
        if self.process and self.process.poll() is None:
            messagebox.showinfo("CloudGuard AI", "The agent is already running."); return
        base = self.url.get().strip().rstrip("/"); token = self.token.get().strip()
        if not base or not token:
            messagebox.showerror("Missing information", "Enter both the CloudGuard URL and one-time token."); return
        try: interval = max(5, int(self.interval.get()))
        except ValueError:
            messagebox.showerror("Invalid interval", "Interval must be a number of seconds."); return
        threading.Thread(target=self.install_and_run, args=(base, token, interval), daemon=True).start()
        self.start_button.configure(state="disabled"); self.status.set("Installing dependencies and starting agent…")

    def install_and_run(self, base, token, interval):
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            agent_path = APP_DIR / "agent.py"; requirements_path = APP_DIR / "requirements.txt"
            self.write_log(f"Downloading agent files to {APP_DIR}")
            download(base + "/agent-assets/python/agent.py", agent_path)
            download(base + "/agent-assets/python/requirements.txt", requirements_path)
            self.write_log("Installing required Python packages…")
            pip = subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(requirements_path)], capture_output=True, text=True)
            if pip.returncode != 0: raise RuntimeError(pip.stderr[-2000:] or "pip installation failed")
            env = os.environ.copy(); env.update({"CLOUDGUARD_URL": base, "CLOUDGUARD_TOKEN": token, "CLOUDGUARD_INTERVAL": str(interval)})
            self.write_log("Starting agent. Keep this window open to keep telemetry flowing.")
            self.process = subprocess.Popen([sys.executable, str(agent_path)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.status.set("Agent running — return to CloudGuard to see Connected status.")
            for line in self.process.stdout:
                self.write_log(line)
            self.status.set("Agent stopped. Click Start to reconnect.")
        except Exception as exc:
            self.write_log("ERROR: " + str(exc)); self.status.set("Unable to start agent."); messagebox.showerror("CloudGuard agent error", str(exc))
        finally: self.start_button.configure(state="normal")

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate(); self.status.set("Stopping agent…")
        else: self.status.set("No agent is running.")

    def close(self):
        if self.process and self.process.poll() is None:
            if not messagebox.askyesno("Stop agent?", "The agent is still running. Close this window and stop telemetry?"): return
            self.process.terminate()
        self.destroy()

if __name__ == "__main__": Launcher().mainloop()
