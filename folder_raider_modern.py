# folder_raider_modern.py
# Modernized Tackis Folder Raider with Slide-in Markdown panel, skeleton loader, and rotating logging.
from __future__ import annotations
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import uuid
import logging
from logging.handlers import RotatingFileHandler
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, List, Tuple
import time
import html

import customtkinter as ctk
from tkinter import messagebox
import markdown
from tkhtmlview import HTMLLabel

# --- Paths ---
def _resolve_paths() -> tuple[Path, Path]:
    app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    data_dir = Path(os.environ.get("APPDATA", str(app_dir))) / "Tackis Folder Raider"
    data_dir.mkdir(parents=True, exist_ok=True)
    return app_dir, data_dir / "clients.json"

APP_DIR, DATA_FILE = _resolve_paths()

# --- Logging with rotation ---
LOG_FILE = APP_DIR / "folder_raider.log"
logger = logging.getLogger("FolderRaider")
logger.setLevel(logging.INFO)
handler = RotatingFileHandler(str(LOG_FILE), maxBytes=1024*1024, backupCount=3, encoding="utf-8")
formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
handler.setFormatter(formatter)
logger.addHandler(handler)
stream = logging.StreamHandler(sys.stdout)
stream.setFormatter(formatter)
logger.addHandler(stream)

# --- Defaults ---
UNC_PATTERN = re.compile(r"^\\\

\[^\\]

+\

\[^\\]

+(?:\\.*)?$", re.IGNORECASE)


+(?:\\.*)?$", re.IGNORECASE)
DEFAULT_CLIENTS = [
    {"name":"Desktop-PC","ip":"192.168.178.20","status":"Offline","os":"Windows 11 Pro","ping":"-","space":"-","folders":["\\\\Desktop-PC\\ScannerInbox"],"notify":True},
    {"name":"Surface 11 Pro Elite","ip":"192.168.178.21","status":"Offline","os":"Windows 11 ARM","ping":"-","space":"-","folders":["\\\\Surface\\Dokumente\\Export"],"notify":True}
]

# --- Data model ---
@dataclass
class Client:
    name: str
    ip: str
    status: str = "Offline"
    os: str = "Windows"
    ping: str = "-"
    space: str = "-"
    folders: List[str] = field(default_factory=list)
    notify: bool = True
    @classmethod
    def from_dict(cls, data: dict) -> "Client":
        return cls(name=data.get("name","Unbenannt"), ip=data.get("ip",""), status=data.get("status","Offline"),
                   os=data.get("os","Windows"), ping=data.get("ping","-"), space=data.get("space","-"),
                   folders=list(data.get("folders",[])), notify=bool(data.get("notify",True)))
    def to_dict(self) -> dict:
        return asdict(self)

# --- Persistence ---
def load_data() -> tuple[str, List[Client]]:
    if not DATA_FILE.exists():
        return "dark", [Client.from_dict(c) for c in DEFAULT_CLIENTS]
    try:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        theme = raw.get("theme","dark")
        clients = [Client.from_dict(c) for c in raw.get("clients", DEFAULT_CLIENTS)]
        return theme, clients
    except Exception as exc:
        logger.exception("load_data failed, using defaults: %s", exc)
        return "dark", [Client.from_dict(c) for c in DEFAULT_CLIENTS]

def save_data(theme: str, clients: List[Client]) -> None:
    payload = {"theme": theme, "clients": [c.to_dict() for c in clients]}
    try:
        DATA_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        logger.exception("save_data failed")

# --- Network helpers ---
def ping_host(host: str, timeout_ms: int = 2000) -> Tuple[bool, str]:
    host = host.strip()
    if not host:
        return False, "-"
    try:
        count_flag = "-n" if sys.platform.startswith("win") else "-c"
        proc = subprocess.run(["ping", count_flag, "1", host], capture_output=True, text=True, timeout=timeout_ms/1000)
        output = (proc.stdout or "") + (proc.stderr or "")
        match = re.search(r"(?:time|zeit)[=<]?\s*([\d,\.]+)\s*ms", output, re.IGNORECASE)
        if match:
            return True, f"{match.group(1)}ms"
        if proc.returncode == 0 or "ttl=" in output.lower():
            return True, "<1ms"
        return False, "-"
    except Exception as exc:
        logger.debug("ping_host exception: %s", exc)
        return False, "-"

def test_smb_port(host: str, port: int = 445, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        if port == 445:
            return test_smb_port(host, 139, timeout)
        return False

def validate_unc(path: str) -> bool:
    return bool(UNC_PATTERN.match(path.strip()))

def format_free_space(path: str) -> str:
    try:
        usage = shutil.disk_usage(path)
        free_gb = usage.free / (1024 ** 3)
        if free_gb >= 1:
            return f"{free_gb:.0f} GB frei"
        free_mb = usage.free / (1024 ** 2)
        return f"{free_mb:.0f} MB frei"
    except OSError:
        return "-"

def test_share_access(unc_path: str) -> Tuple[bool, bool, str]:
    path = unc_path.strip()
    if not validate_unc(path):
        return False, False, f"[FEHLER] Ungültiger UNC-Pfad: {path}"
    readable = False
    writable = False
    details: List[str] = []
    try:
        os.listdir(path)
        readable = True
        details.append(f"[OK] Lesen: {path}")
    except OSError as exc:
        details.append(f"[FEHLER] Lesen: {path} – {exc}")
    test_file = None
    try:
        fd, test_file = tempfile.mkstemp(prefix=".tackis_test_", dir=path, text=True)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("tackis")
        os.remove(test_file)
        writable = True
        details.append(f"[OK] Schreiben: {path}")
    except OSError as exc:
        details.append(f"[FEHLER] Schreiben: {path} – {exc}")
        if test_file and os.path.exists(test_file):
            try:
                os.remove(test_file)
            except OSError:
                pass
    return readable, writable, "\n".join(details)

def run_connection_test(ip: str, folders: List[str]) -> str:
    lines: List[str] = []
    ip = ip.strip()
    if not ip:
        return "[FEHLER] Keine IP-Adresse angegeben."
    reachable, ping = ping_host(ip)
    if reachable:
        lines.append(f"[OK] Host erreichbar ({ping})")
    else:
        lines.append("[FEHLER] Host nicht erreichbar (ICMP/Ping fehlgeschlagen)")
    if test_smb_port(ip):
        lines.append("[OK] SMB-Dienst erreichbar (Port 445/139)")
    else:
        lines.append("[FEHLER] SMB-Dienst nicht erreichbar (Port 445/139)")
    if not folders:
        lines.append("[HINWEIS] Keine UNC-Pfade konfiguriert.")
        return "\n".join(lines)
    for folder in folders:
        folder = folder.strip()
        if not folder:
            continue
        if not validate_unc(folder):
            lines.append(f"[FEHLER] Ungültiges UNC-Format: {folder}")
            continue
        readable, writable, detail = test_share_access(folder)
        lines.append(detail)
        if readable and writable:
            lines.append(f"[OK] Lese-/Schreibzugriff gewährt: {folder}")
        elif readable:
            lines.append(f"[WARNUNG] Nur Lesezugriff: {folder}")
        else:
            lines.append(f"[FEHLER] Kein Zugriff: {folder}")
    return "\n".join(lines)

def refresh_client_status(client: Client) -> None:
    reachable, ping = ping_host(client.ip)
    client.ping = ping
    client.status = "Aktiv" if reachable else "Offline"
    if not reachable:
        client.space = "-"
        return
    for folder in client.folders:
        if validate_unc(folder):
            try:
                os.listdir(folder)
                client.space = format_free_space(folder)
                return
            except OSError:
                continue
    client.space = "-"

# --- UI helpers ---
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

class MarkdownPanel(ctk.CTkToplevel):
    def __init__(self, master, title: str, md_source: str | Path):
        super().__init__(master)
        self.master = master
        self.title(title)
        self.geometry("520x720")
        self.resizable(True, True)
        self.transient(master)
        self.grab_set()
        self.configure(fg_color=master.card_color)
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=12, pady=8)
        ctk.CTkLabel(header, text=title, font=ctk.CTkFont(size=16, weight="bold")).pack(side="left")
        ctk.CTkButton(header, text="Kopieren", width=90, command=self._copy_raw).pack(side="right", padx=6)
        ctk.CTkButton(header, text="Roh", width=60, command=self._toggle_raw).pack(side="right", padx=6)
        self.container = ctk.CTkFrame(self, fg_color="transparent")
        self.container.pack(fill="both", expand=True, padx=12, pady=(0,12))
        self.html_label = HTMLLabel(self.container, html="", background=master.card_color)
        self.html_label.pack(fill="both", expand=True)
        if isinstance(md_source, Path):
            md_text = md_source.read_text(encoding="utf-8")
        else:
            md_text = str(md_source)
        self._raw_md = md_text
        self._raw_visible = False
        self._show_html(md_text)
    def _show_html(self, md_text: str):
        html_content = markdown.markdown(md_text, extensions=["fenced_code","tables"])
        styled = f"<div style='font-family:Segoe UI,Arial; color:#E6F0FF; padding:8px'>{html_content}</div>"
        self.html_label.set_html(styled)
    def _copy_raw(self):
        self.clipboard_clear()
        self.clipboard_append(self._raw_md)
    def _toggle_raw(self):
        if self._raw_visible:
            self._show_html(self._raw_md)
            self._raw_visible = False
        else:
            raw_html = f"<pre style='color:#E6F0FF; background:#071021; padding:8px'>{html.escape(self._raw_md)}</pre>"
            self.html_label.set_html(raw_html)
            self._raw_visible = True

class SkeletonCard(ctk.CTkFrame):
    def __init__(self, master, width=320, height=140):
        super().__init__(master, fg_color=master.card_color, corner_radius=12)
        self.pack_propagate(False)
        self.configure(width=width, height=height)
        self._build()
    def _build(self):
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", pady=(12,6), padx=12)
        ctk.CTkLabel(top, text=" ", width=120, height=18, fg_color="#1b2430").pack(side="left")
        ctk.CTkLabel(top, text=" ", width=60, height=18, fg_color="#1b2430").pack(side="right")
        for _ in range(3):
            ctk.CTkLabel(self, text=" ", width=260, height=12, fg_color="#11161d").pack(pady=6, padx=12)

# --- Main App ---
class SettingsDialog(ctk.CTkToplevel):
    def __init__(self, master, client: Client, on_save: Callable[[Client,str],None], on_delete: Callable[[Client],None]):
        super().__init__(master)
        self.client = client
        self.on_save = on_save
        self.on_delete = on_delete
        self.title(f"Einstellungen: {client.name}")
        self.geometry("560x520")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()
        self.configure(fg_color=master.card_color)
        self._build_ui()
    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        tk = ctk
        tk.CTkLabel(self, text=f"Einstellungen: {self.client.name}", font=ctk.CTkFont(size=16, weight="bold")).grid(row=0, column=0, sticky="we", padx=20, pady=(20,10))
        tk.CTkLabel(self, text="Gerätename:").grid(row=1, column=0, sticky="w", padx=20)
        self.name_var = ctk.StringVar(value=self.client.name)
        tk.CTkEntry(self, textvariable=self.name_var).grid(row=2, column=0, sticky="we", padx=20, pady=(0,10))
        tk.CTkLabel(self, text="IP-Adresse / Hostname:").grid(row=3, column=0, sticky="w", padx=20)
        self.ip_var = ctk.StringVar(value=self.client.ip)
        tk.CTkEntry(self, textvariable=self.ip_var).grid(row=4, column=0, sticky="we", padx=20, pady=(0,10))
        tk.CTkLabel(self, text="Zu überwachende UNC-Pfade:").grid(row=5, column=0, sticky="w", padx=20)
        self.folder_listbox = ctk.CTkTextbox(self, height=80)
        self.folder_listbox.grid(row=6, column=0, sticky="we", padx=20, pady=(0,10))
        self.folder_listbox.insert("0.0", "\n".join(self.client.folders))
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=7, column=0, sticky="we", padx=20, pady=(0,10))
        btn_frame.grid_columnconfigure((0,1,2), weight=1)
        tk.CTkButton(btn_frame, text="Test", command=self._run_test).grid(row=0, column=0, padx=6)
        tk.CTkButton(btn_frame, text="Löschen", fg_color="#ff6b6b", hover_color="#ff8b8b", command=self._trigger_delete).grid(row=0, column=2, padx=6)
        tk.CTkButton(btn_frame, text="Speichern", command=self._save).grid(row=0, column=1, padx=6)
        self.result_text = ctk.CTkTextbox(self, height=8)
        self.result_text.grid(row=8, column=0, sticky="we", padx=20, pady=(0,20))
        self.result_text.configure(state="disabled")
    def _collect_folders(self):
        raw = self.folder_listbox.get("0.0", "end").strip()
        return [line.strip() for line in raw.splitlines() if line.strip()]
    def _run_test(self):
        self.result_text.configure(state="normal")
        self.result_text.delete("0.0", "end")
        self.result_text.insert("0.0", "Prüfe SMB-Freigaben...\n")
        self.result_text.configure(state="disabled")
        self.update_idletasks()
        ip = self.ip_var.get().strip()
        folders = self._collect_folders()
        def worker():
            result = run_connection_test(ip, folders)
            self.after(0, lambda: self._show_result(result))
        threading.Thread(target=worker, daemon=True).start()
    def _show_result(self, result: str):
        self.result_text.configure(state="normal")
        self.result_text.delete("0.0", "end")
        self.result_text.insert("0.0", result)
        self.result_text.configure(state="disabled")
    def _save(self):
        ip = self.ip_var.get().strip()
        name = self.name_var.get().strip()
        if not ip or not name:
            messagebox.showerror("Fehler", "Bitte Name und IP-Adresse eingeben.", parent=self)
            return
        folders = self._collect_folders()
        for folder in folders:
            if not validate_unc(folder):
                messagebox.showerror("Fehler", f"Ungültiger UNC-Pfad: {folder}", parent=self)
                return
        self.client.ip = ip
        self.client.folders = folders
        self.on_save(self.client, name)
        self.destroy()
    def _trigger_delete(self):
        if messagebox.askyesno("Löschen?", f"Möchtest du '{self.client.name}' wirklich löschen?", parent=self):
            self.on_delete(self.client)
            self.destroy()

class FolderRaiderApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Tackis Folder Raider – Modern")
        self.geometry("1200x780")
        self.minsize(900,600)
        self.theme_name, self.clients = load_data()
        self.card_color = "#0f1724"
        self.bg_color = "#071021"
        self.configure(fg_color=self.bg_color)
        self._scanning
