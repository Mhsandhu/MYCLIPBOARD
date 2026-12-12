import json
import subprocess
import sys
import winreg
from dataclasses import asdict, dataclass
from pathlib import Path

from myclipboard import APP_ID

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


@dataclass(frozen=True, slots=True)
class Preferences:
    shortcut: str = "Ctrl+Shift+V"
    maximum: int = 1000
    theme: str = "Dark"
    monitoring: bool = True
    images: bool = True
    auto_paste: bool = True
    startup: bool = False

    @classmethod
    def load(cls, directory):
        try:
            values = json.loads((directory / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(values, dict):
            return cls()
        defaults = asdict(cls())
        for key, default in defaults.items():
            if type(values.get(key)) is type(default):
                defaults[key] = values[key]
        defaults["maximum"] = max(1, min(50_000, defaults["maximum"]))
        if defaults["theme"] not in {"Dark", "Light", "System"}:
            defaults["theme"] = "Dark"
        return cls(**defaults)

    def save(self, directory):
        temporary = directory / "settings.json.tmp"
        temporary.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        temporary.replace(directory / "settings.json")


def startup_command():
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([sys.executable, "--background"])
    python = Path(sys.executable).with_name("pythonw.exe")
    main = Path(__file__).resolve().parents[2] / "main.py"
    return subprocess.list2cmdline([str(python), str(main), "--background"])


def set_startup(enabled):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_ID, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(key, APP_ID)
            except FileNotFoundError:
                pass
