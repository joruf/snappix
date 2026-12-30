# Snappix

Snappix is a screenshot and annotation app for Linux and Windows.  
Capture quickly, annotate in a tabbed editor, record screen regions as video, and keep projects editable as `.sfp` / `.sfpv` files. Primary platform is **Linux**; **Windows 10/11** is supported as an MVP.

**[User Manual](docs/MANUAL.md)** - capture, annotate, style, export, video editing, shortcuts, troubleshooting

**[UI Overview](docs/UI_OVERVIEW.md)** - labelled screenshots of every part of the interface

**[Technical Documentation](docs/TECHNICAL.md)** - architecture, modules, config schema, capture pipeline, session workspace, video editor

---

## Install and Run

You do **not** need a suitable system Python. The launchers download a project-local `uv` toolchain, install managed **Python 3.12**, create `.venv`, install pinned packages, set up OS tools where possible, and start Snappix.

```bash
git clone https://github.com/joruf/snappix.git
cd snappix
```

### Linux

```bash
chmod +x snappix.sh install.sh
./snappix.sh          # install (if needed) + start
# or install only:
./install.sh
```

On first run the installer may ask for administrator rights (`sudo` / `pkexec`) to install packages such as `libxcb-cursor0`, `xdotool`, `xwininfo`, `tesseract-ocr`, and recommended tools (`ffmpeg`, `grim`, `slurp`).

**Manual system packages** (if the first-run installer is blocked):

```bash
# Debian / Ubuntu / Linux Mint
sudo apt install libxcb-cursor0 python3-tk python3-venv xdotool x11-utils tesseract-ocr grim slurp ffmpeg
```

| Package | Why |
|---------|-----|
| `libxcb-cursor0` | Qt cursor support |
| `python3-tk` / `python3-venv` | First-run installer UI (when using system Python) |
| `xdotool`, `x11-utils` | Window / scroll capture on X11 |
| `tesseract-ocr` | OCR tool |
| `grim`, `slurp` | Recommended for Wayland region / fullscreen capture |
| `ffmpeg` | Video recording and MP4 export |

**Fallback** when Python 3.11+ is already installed:

```bash
python3 run.py
```

### Windows

```bat
Snappix.bat
```

Or double-click `Snappix.bat` in Explorer. Install-only (no GUI start): `install.bat`.

On first run Snappix:

1. Downloads project-local `uv` and managed Python 3.12 into `.snappix-runtime\`
2. Creates `.venv` and installs PySide6 / Pillow / requests / pynput
3. Tries to install **ffmpeg** and **tesseract** via `winget` when available

**ffmpeg without administrator rights:** the same applies to video recording and MP4/GIF export. Snappix no longer installs anything machine-wide, so setup never prompts. To add ffmpeg for your account only:

```bat
install.bat --install-ffmpeg
```

That unpacks a portable build into `.snappix-runtime\ffmpeg` - a plain ZIP, so no installer runs and nobody is prompted, administrator or not. Maintainers can pre-fetch the archive with `python scripts/fetch_ffmpeg_windows.py` (it lands in `vendor/`, which is git-ignored) to make the install work offline.

**OCR without administrator rights:** the Tesseract package in `winget` installs machine-wide and prompts for elevation, which blocks accounts that do not have it. Snappix therefore treats OCR as optional and never installs it behind your back. To add it for your account only, with no prompt:

```bat
install.bat --install-ocr
```

That downloads the official installer and unpacks it into `.snappix-runtime\tesseract` inside the project folder. Nothing is written outside your user profile, `PATH` is untouched, and Snappix finds it automatically.

If `winget` is missing or blocked, install tools yourself (then restart the terminal / Snappix):

```bat
winget install --id Gyan.FFmpeg -e --source winget
winget install --id UB-Mannheim.TesseractOCR -e --source winget
```

**Fallback** when Python 3.11+ is already on PATH:

```bat
py -3.12 run.py
```

Avoid the Microsoft Store `python.exe` stub under `WindowsApps` (it prints an install hint and does nothing useful). Prefer `Snappix.bat`, `py -3.12`, or the python.org installer path.

**Windows capture modes:** Fullscreen, Area, Color Picker, **Capture Window**, and **Scroll** are available. **Capture Video** appears when `ffmpeg` is found (PATH or common winget install locations).

### Uninstall Snappix-owned dependencies

Snappix records which system packages and integration files **it** installed. To remove only those artifacts (plus `.venv` / `.snappix-runtime` when created by Snappix):

```bash
# Linux
python3 uninstall_dependencies.py
python3 uninstall_dependencies.py -y --remove-config

# Windows (from the project folder, using the venv if present)
.venv\Scripts\python.exe uninstall_dependencies.py
.venv\Scripts\python.exe uninstall_dependencies.py -y --remove-config
```

Pre-existing system packages are left untouched.

### Supported operating systems

| Environment | Screenshots | Video recording | Window / scroll capture |
|-------------|----------------|-----------------|-------------------------|
| **Linux + X11** (tools installed) | Yes | Yes (`ffmpeg` x11grab) | Yes (`xdotool`, `xwininfo`) |
| **Linux + Wayland** | Yes (prefer `grim`/`slurp`; else Qt overlay) | No (X11-only) | No (X11-only) |
| **Windows** (MVP) | Yes (Qt overlay) | Yes (`ffmpeg` gdigrab; button shown when ffmpeg is found) | Window + Scroll (Win32; scroll best-effort) |
| **macOS** | No | No | No |

#### Tested and verified

| Platform | What was verified |
|----------|-------------------|
| **[Linux Mint](https://linuxmint.com/) 22.3 + X11** | Primary development platform. Real probes: fullscreen screenshot CLI, 1 s video capture via `ffmpeg` x11grab, window/scroll tools present, OCR/ffmpeg/grim/slurp available, compatibility unit tests green. |
| **Linux Mint 22.3 + Wayland (tool check)** | `grim`/`slurp` present; video and window/scroll marked X11-only (as designed). |
| **Ubuntu 22.04 / 24.04 (CI)** | Automated `unittest` suite on GitHub Actions with Python 3.11 and 3.12 (headless / offscreen). |
| **Windows** | Code paths + unit tests for gdigrab, Win32 window/scroll pick, `%APPDATA%` config, Startup-folder autostart. |

Other Debian/Ubuntu-based desktops with the packages above should work similarly; detailed probe logs live under [`docs/vm-compat-reports`](docs/vm-compat-reports/COMPATIBILITY.md).

### Requirements

- No system Python required when using `Snappix.bat` / `./snappix.sh` (they provision managed Python **3.12**)
- Or any host Python that can start bootstrap; the app itself runs on **3.11+** inside `.venv`
- Linux desktop (X11 or Wayland), or **Windows 10/11** (MVP)
- Network access on first run (download `uv` / Python / pip packages)
- Python packages (installed into `.venv`): PySide6 (+ Addons/Essentials), Pillow, requests, pynput

### Packages / releases

Each build script needs the tool below installed on the machine you run it on (CI installs
these automatically for tagged releases, see `.github/workflows/release.yml`):

| Format | Build machine | Extra local tooling |
|--------|--------------|----------------------|
| `.deb` | Linux (Debian/Ubuntu-based) | none - uses `dpkg-deb`, already present |
| AppImage | Linux | [`appimagetool`](https://github.com/AppImage/AppImageKit/releases) on `PATH` |
| Flatpak | Linux | `flatpak-builder` (`sudo apt install flatpak-builder`); the script installs the `org.kde.Platform`/`org.kde.Sdk` 6.9 runtime itself on first run |
| Windows `.zip` | Windows | `pip install pyinstaller` |

The version is derived from the commit history - `build` counts commits, `minor` counts feature rounds, `patch` counts changes since the last one - so every commit is a new version and nothing has to be raised by hand. `python -m src.version` prints it; the About dialog shows it. The About dialog also names the short hash and day of the newest commit, so a reported number leads back to an exact commit. Passing a version to a build script still overrides it.

The number lands in an untracked `VERSION` file next to `run.py`, written after every commit by `.githooks/post-commit` and refreshed whenever Snappix reads the history; a copy without `.git` reads it from there. The installer turns the hook on for a checkout; by hand it is `git config core.hooksPath .githooks`.

```bash
# Debian package (Ubuntu / Linux Mint)
./packaging/build_deb.sh 0.1.0

# AppImage (portable, any modern Linux)
./packaging/build_appimage.sh 0.1.0

# Flatpak (Ubuntu / Linux Mint / most distros)
./packaging/build_flatpak.sh 0.1.0

# Windows executable (run on Windows)
python packaging/build_windows.py 0.1.0
```

Artifacts land in `dist/`: `.deb`, `.AppImage`, `Snappix-{version}-x86_64.flatpak`, and a
`Snappix-{version}-windows-x64.zip` (one-folder PyInstaller build - unzip and run `Snappix.exe`,
no Python required). Tag `v1.2.0` (or run **Release Build** in GitHub Actions) to build all four
and publish them as GitHub Release assets.

The Flatpak sandboxes the PySide6/Python runtime but, like the `.deb`, still expects `xdotool`,
`x11-utils`, and (on Wayland) `grim`/`slurp`/`ffmpeg`/`tesseract` to be installed on the host
(`--filesystem=host` in `packaging/flatpak/io.github.joruf.Snappix.yml`) - bundling those as
Flatpak modules too would be a much larger, slower build.

### Single-file executable (no Python needed)

Snappix can also be built as one executable file that carries Python, PySide6 and every package it
needs. One script does the whole build:

```bash
./build-exe.py          # Linux   -> dist/snappix-linux-x86_64-<version>-build<build>
py build-exe.py         # Windows -> dist/snappix-windows-x86_64-<version>-build<build>.exe
```

The file name carries the version, e.g. `snappix-linux-x86_64-0.39.0-build129`. The script writes
`VERSION` from the commit history first, so it has to run in a git checkout.

- **Build on the system the file is for.** PyInstaller cannot build for another system: the Linux
  file runs on Linux only, the `.exe` on Windows only. Both come from the same code.
- **Linux: the file runs on systems with the same or a newer glibc as the build machine.** Build on
  the oldest system you want to support. The release workflow uses Ubuntu 22.04.
- **Build machine:** Python 3.11+ with `venv`; the script creates its own build environment in
  `build/exe/` and installs PyInstaller plus the pinned `requirements.txt` there.
  `--clean` rebuilds that environment, `--keep-env` reuses it without updating.
- **Linux:** make the downloaded file executable once (`chmod +x snappix-linux-*`), then start it.
- **Windows:** SmartScreen warns about the unsigned `.exe` ("More info" → "Run anyway").

What stays outside the file, on purpose:

| Component | How the executable gets it |
|---|---|
| ffmpeg, Tesseract (Windows) | per user, without administrator rights: `snappix-windows-….exe --install-ffmpeg` / `--install-ocr` (what `install.bat` does for a checkout), into `%LOCALAPPDATA%\snappix\.snappix-runtime` |
| ffmpeg, Tesseract, xdotool, x11-utils, grim/slurp (Linux) | as before: the package manager |
| `vendor/ffmpeg-windows.zip` | not built in (170 MB); the Windows ffmpeg setup downloads the archive instead |

Every push to `main` runs `.github/workflows/release-exe.yml`. It builds both files on GitHub
(Ubuntu 22.04 and Windows) and publishes them as the release `v<version>-build<build>`. The
executable updates itself from these releases: *Check for Updates* compares build numbers, saves the
new file next to the running one under its own versioned name and restarts into it; the new program
points an existing desktop shortcut and autostart entry at itself and deletes the old file. Those
tags are created with `GITHUB_TOKEN` and therefore do **not** trigger `release.yml`; the packages
above still come from tags pushed by hand.

---

## Key Features

### Capture

- Compact **Capture Panel** with delay (0-20 s); startup width fits Fullscreen / Area / Window on one row, with Scroll / Video / Color Picker / MeasureBox / OCR / Open Editor wrapping below
- Modes: **Fullscreen**, **Area**, **Color Picker**, **OCR** (select a region, recognized text is copied to clipboard - the screenshot itself is discarded), **Capture Window**, **Scroll**; **Capture Video** when tools are present
- On Windows: Scroll uses Win32 PageDown (best-effort); Capture Video appears when `ffmpeg` is available
- **Auto scroll capture** for long pages on Linux (scrollbar detect + stitch)
- Post-capture: open editor, copy clipboard, or save to folder
- **Capture Screen**: captures only the monitor the mouse is on (`Ctrl+Shift+S`) instead of the whole virtual desktop
- **Same area**: `Ctrl+Shift+D` repeats the region captured last without dragging it again - a hotkey, no panel button
- Region overlay shows the **live selection size** and a **magnifier** with the cursor's screen coordinate, for pixel-exact edges
- **Print key (PrtScn)**: starts the area selection at once (no delay) and only copies the result to the clipboard, so `Ctrl+V` pastes it elsewhere. No editor tab, no file, and the focus stays with your application. Active while global hotkeys are enabled. The desktop may bind the key too: on Cinnamon run `gsettings set org.cinnamon.desktop.keybindings.media-keys screenshot "[]"` (undo with `gsettings reset ...`), on Windows 11 turn off *Use the Print screen key to open screen capture*
- Global hotkeys (defaults include `Ctrl+Shift+A/W/F/S/D/V/P/R`; unavailable modes are not registered)
- Wayland region capture via `grim` + `slurp` when available
- **Black-screenshot recovery**: on some X11 stacks (virtual GPUs, compositors that stop painting the root window) Qt's own screen grab intermittently returns a valid but completely black image - the overlay froze a black desktop and the export was black. Snappix measures every grab **per screen** (one black monitor out of two used to pass, because the composed desktop still looked half full) and repeats the capture through an external tool (`ffmpeg` x11grab, `maim`, ImageMagick `import`, `gnome-screenshot`, or `grim` on Wayland) whenever a screen comes back empty or nearly empty, keeping the working tool for the rest of the session. Degraded captures are recorded in `~/.cache/snappix/crash.log`. Override the source under **View → Settings → Screenshot source** (`Automatic` / `Qt only` / `External tool only`)
- **Autostart mode**: launching via the OS boot/login entry (`--autostart`) keeps Snappix tray-only - no Capture window, no restored Editor tabs; a normal manual start is unaffected

### Video (X11)

- **Capture Video**: select a region, record with `ffmpeg` (requires `ffmpeg`)
- Pause / Resume / Stop from the system tray or global hotkeys
- Optional microphone audio; drag the red border during recording to reposition the capture area
- Elapsed recording timer above the capture border
- **Video Editor** tab: playback canvas, vector toolbar (parity with image editor), scrubbable **timeline** with page navigation
- Time-ranged annotations (Rectangle, Ellipse, Line, Arrow, Text, …) with draggable/resizable bars
- Timeline: click anywhere sets the playhead; double-click and hold, then drag left/right to stretch/compress the visible time range (shows a resize cursor while held)
- Click a track bar and press `Del` to remove that annotation - the timeline row and the object on the canvas both disappear in one undoable step; `↑`/`↓` walk the track rows, and after a delete the previous row is selected so you can keep pruning from the keyboard
- Effect summaries (`Fade In`, `Zoom Out`, …) are written inside the track bar on the right, where there is room, instead of squeezed into the narrow label column
- `|◀` / `▶|` jump the playhead to the previous/next annotation, scrolling it into view - the practical way to navigate a long recording instead of paging through it
- MP4 export runs behind a cancellable progress dialog that follows ffmpeg's own encode progress
- **GIF export** (`File → Export GIF...`) for short click-by-click instructions: a palette is generated from the clip so screen recordings do not band, and the width is capped (never enlarged)
- Selection footer in **both** editors: `size(x/y):10x10px pos(x/y):30x20px`, whole pixels only, plus every corner for polyline/polygon/bent-arrow
- **Editable vertices**: select a polyline, polygon, or bent arrow and drag any corner handle; the shape still moves as a whole when dragged from anywhere else. Hold **Shift** while dragging a corner to lock it to one axis
- Copying a drawn object also puts a transparent picture of it on the system clipboard, so it can be pasted straight into any other application - in-app paste still uses the richer Snappix payload
- Videos may be up to **30 minutes** long; recordings, imported files, and opened projects beyond that are rejected with a "video is too long" message (a too-long recording is still kept on disk, and the dialog names its location)
- **Entry/exit effects** per annotation: Fade, Zoom, and Slide, each applied at the object's start or end with its own duration - right-click a timeline bar → *Add Effect...*; applied effects are listed on the bar (e.g. `[Fade In, Zoom Out]`), render live in the editor preview, and are baked into the exported MP4 as stepped animation
- Playback automatically rewinds to the start and re-arms the Play button once a clip finishes
- Full menu parity with the Image editor where it makes sense for video: Duplicate, layer order (Bring Forward/Send Backward/Bring/Send to Front/Back), Copy/Paste Drawing Area, Scale Selection, Theme, Settings, Help (Flatten Annotations has no video equivalent - Export MP4 already burns annotations in permanently)
- Save a re-editable project (`.sfpv`) or export a flattened MP4 with annotations burned in

### Editor

- Tabbed **Editor Host** for multiple image and video tabs
- The Editor keeps a **File / View / Help menu without any open tab**, so New Canvas, Open Project, Import Image/Video, Theme, Settings, and Help → Check for Updates / About / Manual stay reachable in the empty editor; once a tab is open, that tab's own menu bar takes over
- Drawing tools: Select, Rectangle, Ellipse, Line, Arrow, Text, Step, Crop, Polyline, Polygon, Bent Arrow, …
- Pixel tools: Rect/Ellipse/Lasso selection, Magic Wand, Brush, Eraser, Fill, Eyedropper
- Redaction: **Blur**; background paint: **Bg Fill**; **OCR** region → clipboard
- **Per-tool menus** (Thickness, Hard, Style) set the *default* for newly drawn objects - they no longer edit an existing selection
- **Style panel**: selecting one drawn object shows its Thickness, Style, Radius (rectangles), and colors together, editable in place; hidden again on deselect or when multiple objects are selected (since they may have different settings)
- Text tool menu: font, size, plain / box / bubble, spacing, padding
- One-shot tools → return to Select; **double-click** locks a tool; **Esc** unlocks it again
- Corner radius (0-90) for rectangles **and triangles**, in both editors
- Layers, geometry inspector (`X/Y/W/H`), document footer when nothing is selected
- History with labeled undo list; zoom, grid, snap, smart guides
- **Import Image...** is offered in both the File and Edit menus, next to the "as new tab" variant
- **Two-finger zoom** on touchpads and touchscreens; `Ctrl`/`Shift` plus wheel zoom as well
- `Esc` drops the current selection once nothing is being drawn
- **Save** (`Ctrl+S`) on an opened image or a capture writes straight back into that file (PNG, JPEG, WebP, BMP), with drawings and crop; a JPEG keeps its camera data. This replaces the original without asking. GIF, TIFF and SVG are never overwritten. A new document writes an image by default: PNG is preselected, with JPEG, WebP, BMP, PDF, SVG and the editable project file in the same dialog. A typed extension wins over the drop-down, and saving again writes the same file without asking. "Save Project" keeps the annotations editable and has its own entry
- **Elements panel** beside the canvas lists everything in the document, topmost first, with the background as the last entry. The marked entry is what Delete, Fill, Brush, and Blur apply to - with a picture in the foreground over a background, that question otherwise has no answer. Nothing selected means the background, as before; an element without pixels of its own says so instead of quietly hitting the background
- **Cut Out of Element** (Edit menu): mark a region with Marquee, Lasso, or Magic Wand and remove it from the selected element only, leaving the picture underneath untouched
- **Crop**: picking the tool frames the whole picture at once - the discarded area is dimmed, a thirds grid and corner brackets sit on the frame, and the resulting pixel size is shown live. Drag the frame or its eight handles, choose a fixed ratio from the tool menu (Free, Original, 1:1, 4:3, 3:2, 16:9, 9:16), then `Enter` to apply or `Esc` to cancel
- **Freehand**: draw by dragging and keep an object you can select, move, and delete - with a **Smoothing** slider that rounds the corners live and stays adjustable, because the recorded stroke is never overwritten (the Brush still paints pixels)
- **Rotate Left** / **Rotate Right** (`Ctrl+L` / `Ctrl+R`, Edit menu and Image toolbar): turns the whole picture by 90°, drawings included; `Ctrl+S` then writes it turned into the file
- **Image Size...** (Edit menu): resize the whole document; geometry, stroke widths, and font sizes scale with it
- **Pin to Screen** (View menu): keep the image floating above all windows as a reference - drag to move, wheel to zoom, `Esc` closes
- **Drag Out** (Export tab) and Copy now also publish the image as a **PNG file**, so it can be dropped or pasted into a file manager, a mail, or an upload field
- Export PNG / JPEG / PDF / SVG, batch export profiles
- **Print preview** (File → Print, Ctrl+P): a sheet of paper (A3, A4, A5, Letter, Legal; portrait or landscape) with the picture on it. Choose *Color* or *Black & white* for the print job. Drag the picture to move it, pull a corner to resize it (the proportions stay), or type width, height and position in millimetres; *Fit to page*, *Fill page*, *Original size* and *Center* are one click. *Print* sends exactly what the preview shows to a printer, or to a PDF file (*Save as PDF…*)
- **Presentation frame** for exports (`Presentation` in the Export tab): padding, rounded corners, drop
  shadow, solid/gradient/transparent backdrop, and optional 16:9 / 4:3 / 3:2 / 1:1 letterboxing.
  `Presentation...` opens a live preview of the actual screenshot being exported.

### Session workspace

- Unsaved image and video tabs persist in a configurable **workspace folder** (default `~/.snappix/`)
- Closing Snappix restores all open tabs on the next launch - annotations, timeline, and tab titles included
- Closing a tab deletes that tab's workspace data; tabs with unsaved annotations ask via a Cancel / Close Tab dialog first
- Auto-save every 30 s into the workspace
- Closing the last tab closes the whole editor window
- While a screenshot is taken the editor is minimized, so it cannot cover the area being captured; it comes back when the screenshot is done. Screenshots open at their original size
- **Every screenshot and recording is a file at once.** A capture that opens as a tab is written to the capture save folder (default `~/Downloads/snappix/`) before the tab appears, so a crash or a lost tab never costs the picture
- A tab with a capture file has **two close buttons side by side**: an **X** that closes the tab and keeps the image in the project folder, and a red **trash can** that closes the tab and deletes the image from the folder. They differ in shape and colour, and each says what it does in its tooltip. Tabs without a capture file (imported or new) keep the single default X. A tab with annotations first asks the usual "close anyway?". The close shortcut (Ctrl+W) keeps the file
- On start, the capture folder is searched for files Snappix made that no restored tab shows, and each gets a tab again, with its annotations when the recovery data survived. Files Snappix did not create are never opened and never deleted: the folder keeps a hidden index (`.snappix-captures.json`) of its own captures

### Desktop integration

- Single-instance lock, system tray, autostart (XDG)
- **Image viewer**: Snappix opens PNG, JPEG, GIF, BMP, WebP, TIFF and SVG files, with the editor at the picture's original size (SVGs are rasterized sharply for editing and print scaling). It is listed under "Open with" in file managers, and **Settings → General → Default image viewer** makes it the program an image opens with (Linux: `xdg-mime`; Windows: Snappix registers itself and opens *Default apps*, where Windows asks you to pick it - a program cannot set that choice itself). `snappix photo.png` does the same from a terminal, and a file opened while Snappix is running goes to the running window. With an image opened from a file, **Left / Right** shows the previous / next image of its folder in the same tab (names in file-manager order, wrapping around, unreadable files skipped). The arrows keep nudging a selected annotation, and a tab with annotations or edits is not replaced - it says so instead. Opened files are never changed or deleted unless you save over them
- Themes: Dark, Light, Slate, Sepia
- Settings: hotkeys, post-capture action, save folder, **workspace folder**, editor shortcuts, auto-crop

---

## Screenshots

### Capture Panel - UI Overview

Labeled English callouts for the Capture window:

![Snappix Capture Panel Annotated](docs/screenshots/capture-panel-annotated.png)

### Capture Panel

![Snappix Capture Panel](docs/screenshots/capture-panel.png)

### Region Overlay

![Snappix Region Overlay](docs/screenshots/region-overlay.png)

### Window Overlay

![Snappix Window Overlay](docs/screenshots/capture-window-preview.png)

### Image Editor - UI Overview

Labeled English callouts for the Editor window:

![Snappix Editor Window Annotated](docs/screenshots/editor-window-annotated.png)

### Image Editor (tabbed host)

![Snappix Editor Window](docs/screenshots/editor-window.png)

### Video Editor - UI Overview

Labeled English callouts for the Video Editor window:

![Snappix Video Editor Annotated](docs/screenshots/video-editor-annotated.png)

### Video Editor

![Snappix Video Editor](docs/screenshots/video-editor.png)

### System Tray Menu

![Snappix System Tray Menu](docs/screenshots/system-tray-menu.png)

### First-Time Setup

![Snappix First-Time Setup](docs/screenshots/first-time-setup.png)

Regenerate after UI changes (requires Qt display + optional `ffmpeg` for the video-editor sample):

```bash
.venv/bin/python scripts/generate_readme_screenshots.py
```

---

## Usage

### Capture Panel

| Control | Action |
|---------|--------|
| Capture Fullscreen | Full virtual desktop |
| Capture Area | Drag-selection overlay |
| Capture Window | Window pick (X11 via xdotool; Windows via Win32); on Wayland prefer Area/Scroll. A green frame marks the window that will be captured, drawn just **outside** it so nothing in the shot is covered |
| Scroll | Auto-scroll + stitch long content |
| Capture Video | Select region and record (X11, requires `ffmpeg`) |
| Color picker | Sample screen color → clipboard |
| Open Editor | Editor host / blank canvas |

### Scroll Capture

1. Click **Scroll** and select the target window.
2. Snappix finds the scrollbar, scrolls from top to bottom, and stitches frames.
3. The result opens in the editor. Press **Esc** during window pick to cancel.

### Video recording

1. Click **Capture Video** and drag a region.
2. Use tray menu or `Ctrl+Shift+P` / `Ctrl+Shift+R` to pause or stop.
3. Drag the blinking border during recording to move the capture area without changing its size.
4. The recording opens in a video editor tab; draw time-ranged annotations on the timeline.

### Editor tools (overview)

| Tool | Notes |
|------|--------|
| Brush / Eraser | Soft stamps; **Width** + **Hard** in the tool menu |
| Line / Arrow / Rect / Ellipse | **Width** + **Style** (solid/dash/dot/dash-dot) |
| Text | Typography in the Text tool menu |
| Blur | Pixel-block size in the Blur tool menu |
| Magic Wand / selections | Tolerance and erase mode in tool menus |
| Step | Numbered tutorial badges |
| OCR | Drag a region; text copied to clipboard |

### Settings

**View → Settings** (editor) or tray **Settings**:

- Global hotkeys on/off and bindings (capture + recording)
- Action after capture (editor / clipboard / save)
- **Screenshot source**: `Automatic` (Qt grab, external tool when it returns black), `Qt only`, `External tool only`
- Capture save folder (default `~/Downloads/snappix/`)
- **Hide to tray when unused**: a Capture panel or Editor you have not worked in for 1, 5, 10, 30 or 60 minutes leaves the taskbar (default: never), whether it is minimized or still open. The tray icon opens the Capture panel; **Open Editor** there brings the editor back. The window you are working in stays, and nothing is hidden during a capture, a recording or an open dialog
- **Workspace folder** for unsaved tabs (default `~/.snappix/`)
- **Language**: `System language`, `English`, or `Deutsch`
- **File name** template for saved captures: `{date}`, `{time}`, `{year}`, `{month}`, `{day}`, `{counter}`
- Editor keyboard shortcut overrides
- Auto-crop unused canvas margins
- Behavior when the last editor tab closes

---

## CLI

```bash
# Fullscreen PNG
python3 run.py capture --mode full_screen --delay 1 --output /tmp/shot

# Interactive region or window
python3 run.py capture --mode region --output /tmp/area.png
python3 run.py capture --mode window --output /tmp/window.png

# Color picker
python3 run.py pick-color --clipboard

# Export project
python3 run.py export --project ./example.sfp --format jpg --preset docs --output ./export.jpg
python3 run.py export --project ./example.sfp --format pdf --preset print --output ./export.pdf

# Batch export
python3 run.py batch-export \
  --project ./a.sfp \
  --project ./b.sfp \
  --formats png jpg pdf \
  --preset web \
  --output-dir ./exports

# Open project in the GUI
python3 run.py open --project ./example.sfp
```

---

## Keyboard Shortcuts

### Editor (defaults; configurable in Settings)

| Shortcut | Action |
|----------|--------|
| `Ctrl+N` | New canvas |
| `Ctrl+T` | New empty tab |
| `Ctrl+O` | Open project |
| `Ctrl+S` / `Ctrl+Shift+S` | Save / Save as |
| `Ctrl+Shift+E` | Export |
| `Ctrl+P` | Print |
| `Ctrl+W` | Close tab |
| `Ctrl+Z` | Undo |
| `Ctrl+Y` / `Ctrl+Shift+Z` | Redo |
| `Ctrl+D` | Duplicate selection |
| `Ctrl+C` / `Ctrl+V` | Copy / Paste |
| `Ctrl+Shift+C` / `Ctrl+Shift+V` | Copy / paste drawing area across tabs |
| `+` / `-` (also `Ctrl++` / `Ctrl+-`) / `Ctrl+0` | Zoom in / out / reset |
| Mouse wheel | Zoom; `Alt`+wheel or touchpad scroll moves the view |
| `Ctrl+Shift++` / `Ctrl+Shift+-` | Grow / shrink selection |
| `Left` / `Right` | Previous / next image of the folder (image opened from a file, nothing selected) |
| `Enter` | Apply crop |
| `Esc` | Cancel crop / overlay |
| `Del` | Delete selected objects (image + video editors) |

### Global (default)

| Shortcut | Action |
|----------|--------|
| `Ctrl+Shift+A` | Capture area |
| `Ctrl+Shift+W` | Capture window |
| `Ctrl+Shift+F` | Capture fullscreen |
| `Ctrl+Shift+V` | Start video capture |
| `Ctrl+Shift+P` | Pause / resume recording |
| `Ctrl+Shift+R` | Stop recording |

---

## Project Formats

### Image projects (`.sfp`)

ZIP-based projects:

- `manifest.json` - metadata and annotations
- `assets/screenshot.png` - base image
- optional `assets/image-*.png` - pasted images

### Video projects (`.sfpv`)

ZIP-based projects:

- `manifest.json` - annotation timeline and metadata
- `assets/source.mp4` - embedded source video (stored uncompressed)

Details: [Technical Documentation → Storage](docs/TECHNICAL.md#project-storage-sfp).

### Configuration and workspace

| Path | Purpose |
|------|---------|
| `~/.config/snappix/config.json` | User settings (hotkeys, theme, folders, tool defaults) |
| `~/.config/snappix/install-manifest.json` | Packages/files installed by Snappix (for uninstall) |
| `~/.snappix/` | Default workspace for unsaved tabs (configurable) |

Workspace layout:

```text
~/.snappix/
  session.json
  tabs/tab-<uuid>.sfp
  tabs/tab-<uuid>.sfpv
  video-sources/
  video-assets/
```

Schema: [Technical Documentation → Configuration](docs/TECHNICAL.md#configuration).

---

## Testing

```bash
# Full suite (Linux)
.venv/bin/python -m unittest discover -s tests -t . -v

# Full suite (Windows)
.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
```

Before GitHub upload, run the cross-platform guard (contract tests + full suite):

```bash
# Linux
./scripts/check_cross_platform.sh

# Windows
scripts\check_cross_platform.bat
```

CI runs the same contract tests and full suite on Ubuntu 22.04/24.04 and `windows-latest` (Python 3.11 and 3.12).

### Regression guards

Focused suites lock UX and platform contracts that have regressed before. Prefer these when changing copy, clipboard, selection, or OS path helpers:

| Area | Module | What must stay true |
|------|--------|---------------------|
| **Copy feedback (Ctrl+C)** | `tests/test_copy_feedback.py` | Every Ctrl+C path (pixel selection, selected annotation, full drawing area, Copy Drawing Area) shows the short dashed animated outline around the copied place; animation advances and clears itself. |
| **Opening large pictures** | `tests/test_fast_open.py`, `tests/test_image_viewer.py` | A preview stands in while the editor is built; large opened pictures come up fitted, small ones are not enlarged. |
| **Hide to tray** | `tests/test_tray_autohide.py` | Only windows left without focus or minimized are hidden, never while busy or without a tray; they come back not minimized. |
| **Ctrl+S and rotation** | `tests/test_original_save.py`, `tests/test_rotate_document.py` | Ctrl+S writes into the source file (camera data kept, never GIF/TIFF/SVG); rotation turns drawings with the pixels and can be undone. |
| **Print key** | `tests/test_post_capture_handling.py`, `tests/test_global_hotkeys.py` | Print selects an area and only copies it (no tab, no file, no focus change); modified Print keys are ignored; other hotkeys keep the post-capture setting. |
| **Region cutout copy/paste** | `tests/test_selection_cutout_paste.py` | Marked region wins over whole-tab copy; cutout pastes repeatedly with cascade offset; Ctrl+C still flashes feedback. |
| **Annotation clipboard** | `tests/test_editor_multi_select_clipboard.py` | Multi-select copy prefers the selection; clipboard also carries a picture for other apps. |
| **Cross-platform paths** | `tests/test_paths.py`, `tests/test_cross_platform_contract.py` | Linux XDG / Windows APPDATA contracts stay green on both CI OSes (path checks use `Path` parts, not slash-only strings). |
| **OS capability matrix** | `tests/test_os_compatibility_matrix.py` | X11 / Wayland / Windows capability routing stays consistent when tools are present or missing. |

```bash
# Copy-feedback + cutout regression (Linux)
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest \
  tests.test_copy_feedback tests.test_selection_cutout_paste -v

# Cross-platform contract (same as CI’s first test step)
.venv/bin/python -m unittest \
  tests.test_cross_platform_contract tests.test_paths \
  tests.test_os_compatibility_matrix -v
```

Do not remove or weaken these assertions without replacing equivalent coverage: silent drops (for example copying a marked region without the dashed outline) have already shipped once.

### Multi-OS matrix (local Linux host)

From a Linux development machine, the companion suite `os-test-matrix` (clone or keep it
next to your projects, e.g. under `~/os-test-matrix`) can run Snappix contract tests on
several Linux distros via Docker and on real Windows via GitHub Actions (`windows-latest`).

```bash
# Windows only (GitHub Actions runner)
~/os-test-matrix/bin/test-project /path/to/snappix --only windows-gha

# Full enabled matrix (Linux Docker targets + Windows)
~/os-test-matrix/bin/test-project /path/to/snappix

# From inside this checkout
~/os-test-matrix/bin/test-project "$PWD" --only windows-gha
```

If you symlink `test-project` into `~/bin`, the same commands work as `./bin/test-project …`
from your home directory.

On-demand Windows/Linux runs use the [`OS Matrix`](.github/workflows/os-matrix.yml) workflow
(`workflow_dispatch`). Results are written under `~/os-test-matrix/results/`.

Platform compatibility (X11 vs Wayland, optional tools present/missing) is covered by mocked matrix tests in `tests/test_os_compatibility_matrix.py`. The dual-OS API contract lives in `tests/test_cross_platform_contract.py`.

---

## License

See the repository license file for terms.
