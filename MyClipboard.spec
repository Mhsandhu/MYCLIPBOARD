from pathlib import Path

root = Path(SPECPATH)
icon = root / "assets" / "myclipboard.ico"
a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(icon), "assets")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore",
              "PySide6.QtWebEngineWidgets"],
    noarchive=False,
)
pyz = PYZ(a.pure)
def launcher(name):
    return EXE(
        pyz, a.scripts, [], exclude_binaries=True, name=name,
        console=False, debug=False, strip=False, upx=False, icon=str(icon),
    )

launchers = [launcher(name) for name in ("CopyPaste", "SandhuClipboard", "MyClipboard")]
coll = COLLECT(
    *launchers, a.binaries, a.datas, strip=False, upx=False, name="MyClipboard",
)
