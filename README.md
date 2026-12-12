# COPY PASTE

COPY PASTE is a local clipboard history app for Windows 10 x64 (version 1809 or newer). It records text, copied images, and screenshots while it runs in the system tray.

## Run the Windows app

Open `dist\MyClipboard` and double-click `CopyPaste.exe`. Keep the `_internal` directory next to the executable. The bundle includes Python and Qt. The first launch opens the popup. Existing shortcuts to `MyClipboard.exe` or `SandhuClipboard.exe` open the same app.

- Press **Ctrl+Shift+V** in any application to toggle the popup. If Windows has reserved that shortcut, COPY PASTE tries **Ctrl+Alt+V**, then **Ctrl+Alt+F9**, then **Ctrl+Alt+F11**. The active binding appears in the popup and Settings.
- Click an item or press **Enter** to restore it and paste into the previous app. Use **Ctrl+Enter** or right-click and choose **Copy to clipboard** for manual pasting. If Windows blocks automatic paste, the app leaves the item on the clipboard for **Ctrl+V**.
- Type in Search to find text. Use **Up** and **Down** to move through the list. Right-click an item to pin, unpin, or delete it.
- Click the down arrow on a text card or press **Ctrl+E** to expand it in place. Scroll inside long clips and use **Ctrl+C** to copy a selection. Click the up arrow or press **Esc** to collapse.
- Use **Clear history** to remove unpinned items or confirm deletion of all items. Pinned items are kept in addition to the configured history limit.
- Clicking outside the popup, pressing **Esc**, or clicking **×** hides it. Use **Exit** from the system tray menu to stop recording and quit.

Windows may place the tray icon under the **Show hidden icons** arrow near the clock.

### Desktop shortcut and startup

1. Right-click `CopyPaste.exe` in File Explorer and select **Send to → Desktop (create shortcut)**.
2. To launch in the tray at sign-in, open **Settings**, enable **Start with Windows**, and click **Save**. If you move the bundle, open it in its new location and toggle this option off and back on to update the saved path.

### Storage and privacy

History, images, settings, and thumbnail files stay in `%LOCALAPPDATA%\MyClipboard`. The application makes no network requests. It respects Windows clipboard-history opt-outs and the common `Clipboard Viewer Ignore` marker. Apps that copy a password as ordinary text can leave it indistinguishable from other text, so use **Pause clipboard history** from the tray before copying sensitive content.

Use **Reset app data** in Settings to delete all history, restore default preferences, and disable startup. Windows may keep a separate clipboard history. The application's clear commands affect its own saved history.

## Run from source or rebuild

The original workspace has a ready-to-use `.venv`. Open PowerShell in the folder containing `main.py` and run:

```powershell
.\.venv\Scripts\python.exe main.py
```

For a fresh checkout, install 64-bit [Python 3.13](https://www.python.org/downloads/windows/) or another compatible Python 3.11+ release, then run:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm MyClipboard.spec
```

The spec builds a self-contained folder so Windows can load the application directly without extracting Qt and Pillow to a temporary directory on every launch.

## Architecture and verification

- `main.py` starts Qt, handles startup arguments, and passes repeat launches to the running instance.
- `myclipboard/ui` owns the reusable popup, paged history view, and settings.
- `myclipboard/clipboard` listens for Windows notifications and restores native clipboard formats. Image preparation runs separately.
- `myclipboard/database` keeps full text and metadata in SQLite and original native image formats on disk.
- `myclipboard/services` coordinates worker threads, the Windows hotkey, and the system tray.

Run the automated SQLite tests and the Windows benchmark from PowerShell:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m tools.smoke_package
.\.venv\Scripts\python.exe -m tools.benchmark
```

To include native copy and paste checks, exit any running instance, then run `python -m tools.benchmark --native-clipboard` with the same virtual-environment Python. This mode uses synthetic text and images, temporarily replaces supported clipboard content, and restores it when the run ends. For an unsupported clipboard format, the test stops before overwriting it. Let the benchmark control focus and the keyboard until it exits. The full benchmark measures the registered hotkey to first paint, search with 5,000 items, idle CPU, text and image capture, and pasting into a separate process.

On Windows 10 22H2, the final benchmark measured 29.9 ms median, 56.2 ms p95, and 98.8 ms maximum from the global hotkey to first paint across 16 openings. Median text capture was 7.9 ms and median search across 5,000 entries was 41.1 ms. The 1080p and 4K capture samples took 45.9 ms and 164.4 ms, respectively. Text, 1080p, and 4K paste samples reached the separate test process in 63.7 ms, 84.8 ms, and 227.7 ms, respectively. The process used 0.00% CPU during the five-second idle sample. The packaged executable also passed the background launch, same-window reopen, hide, and storage smoke test.
# MYCLIPBOARD
