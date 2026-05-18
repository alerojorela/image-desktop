# Image Desktop

A photo-based application launcher. Click on objects in a photograph to launch programs. The desktop is no longer a metaphor: it is your space.

![Renaissance study theme](img/renancentist_theme_modern1.png)

## How it works

The app displays a photo with clickable regions (rectangles or polygons) defined in a companion JSON file. Hovering shows a tooltip; clicking executes the associated command. Commands are defined per operating system (Linux, Windows, macOS), so the same image works on any platform.

## Usage

```bash
source .venv/bin/activate
python3 image_desktop.py img/renancentist_theme_modern1.png
```

The app looks for a JSON config with the same base name (e.g., `renancentist_theme_modern1.json`). If it doesn't exist, it is created automatically and the editor opens.

### Display modes

| Mode | Flag | Description |
|------|------|-------------|
| Windowed | *(none)* | Normal window, scaled to fit screen |
| Maximized | `--maximized` | Window with frame, fills the screen |
| Desktop | `--desktop` | Frameless, below all windows (X11 only) |

Image is always centered with black margins if it doesn't fill the area.

### Controls

| Action | Effect |
|--------|--------|
| Left click | Execute the region's command |
| Right click | Context menu |
| Mouse hover | Shows tooltip (if enabled) |
| F2 | Toggle region editor |
| F11 | Toggle maximized / windowed |
| Ctrl+Q | Quit (with confirmation) |
| Escape | Quit (windowed only, with confirmation) |

### Special commands

| Command | Effect |
|---------|--------|
| `quit` | Quit the app (with confirmation) |

## Region editor (F2)

Semi-transparent colored overlays show each region. The selected region has a white border and handles. Each region displays its name and command.

![Editor mode](capture_editor.png)

### Drawing tools

| Key | Tool | How to create |
|-----|------|---------------|
| R | Rectangle | Click + drag + release |
| P | Polygon | Click for each vertex, click near the first one to close |

When creating a region, the app prompts for name, command (with a Browse button to find executables) and tooltip.

### Editing

| Action | Effect |
|--------|--------|
| Click on region | Select and drag to move |
| Drag handle (rectangle) | Resize (8 handles: corners + edges) |
| Drag vertex (polygon) | Reposition that vertex |
| Right click on region | Edit, delete, swap command, clear command, z-order |
| Right click on empty space | Save |
| Delete | Delete selected region |
| Ctrl+S | Save to JSON |
| Escape | Cancel polygon / exit editor |
| F2 | Exit editor |

Exiting the editor with unsaved changes prompts to save. Discarding restores the original state from disk.

### Z-order

When regions overlap, the one higher in the list has priority. Right-click a region to reorder: bring to front, move forward, move backward, send to back.

## JSON format

```json
{
    "title": "My Desktop",
    "show_tooltip": true,
    "toast_color": [200, 50, 50],
    "regions": [
        {"name": "Screen", "rect": [x1, y1, x2, y2]},
        {"name": "Sofa", "polygon": [[x1,y1], [x2,y2], ...]}
    ],
    "commands": {
        "linux": {
            "Screen": {"command": "firefox", "tooltip": "Browser"}
        },
        "windows": {
            "Screen": {"command": "start firefox", "tooltip": "Browser"}
        }
    }
}
```

The JSON file must share the same base name as the image (e.g., `photo.json` for `photo.png`).

| Field | Description |
|-------|-------------|
| `title` | Window title |
| `show_tooltip` | Show tooltips on hover (default: `true`) |
| `toast_color` | RGB color for toast notifications (default: `[200, 50, 50]`) |
| `regions` | Geometry only: name + `rect` or `polygon` |
| `commands` | Grouped by OS (`linux`, `windows`, `macos`). Regions without a command for the current OS are inert |

## Installation

Requires Python 3.6+ and pip.

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install PyQt5
```

### Windows

Install Python from [python.org](https://www.python.org/downloads/). During installation, check **"Add python.exe to PATH"**.

If you missed that step, add it from cmd (adjust the path to your Python version):

```cmd
setx PATH "%PATH%;C:\Users\abc\AppData\Local\Programs\Python\Python314;C:\Users\abc\AppData\Local\Programs\Python\Python314\Scripts"
```

Then restart the terminal.

```cmd
python -m venv .venv
.venv\Scripts\activate
pip install PyQt5
```

Desktop mode (`--desktop`) requires X11 (Linux only). Windowed and maximized modes work on all platforms.

## Autostart as desktop wallpaper

To launch Image Desktop automatically on login (behind all windows), run from the project directory:

```bash
# Create the folder if it doesn't exist
sudo mkdir -p ~/.config/autostart

# Write the file using sudo + tee; use $(pwd) so paths expand to the current directory
sudo tee ~/.config/autostart/image-desktop.desktop > /dev/null <<EOF
[Desktop Entry]
Type=Application
Name=Image Desktop
Exec=$(pwd)/.venv/bin/python3 $(pwd)/image_desktop.py --desktop $(pwd)/img/renancentist_theme_modern1.png
X-GNOME-Autostart-enabled=true
EOF

# Verify the file content
cat ~/.config/autostart/image-desktop.desktop
```

To disable, delete the file:

```bash
rm ~/.config/autostart/image-desktop.desktop
```

## Creating your own image

Use any photograph, or generate one with an AI image generator. Objects must be clearly visible and separated so you can draw regions over them.

Example prompt for a Renaissance study theme:

> A detailed Renaissance study room viewed from the front, oil painting style, warm candlelight. Each object must be clearly distinct and not overlapping. The room contains:
>
> - A desk with four visible drawers below
> - A screen showing a Linux desktop
> - A bust sculpture
> - A chessboard
> - A stereo system with two speakers
> - A document with a quill pen
> - An abacus
> - A keyboard
> - A pen holder
> - A lectern with two sheets (schema and diagram)
> - A painting with the Greek text "Πάντα ῥεῖ"
> - An orrery
> - An astrolabe
> - A cup of coffee with light steam
> - A sealed letter
> - A closed box
> - A small chest with a padlock

Then open the generated image, define regions with F2, and assign commands.

## Safety

The app does not modify system files, replace the shell, or write outside its own folder. Closing it restores the previous state. To kill from another terminal: `pkill -f image_desktop.py`.
