#!/usr/bin/env python3
"""
Image Desktop — a photo-based launcher with visual region editor.

Usage:
    python3 image_desktop.py <image>
    python3 image_desktop.py --desktop <image>
    python3 image_desktop.py --shutdown <image>

F2        — toggle editor mode
F11       — toggle maximized / windowed
R / P     — switch to rectangle / polygon tool (in editor)
Ctrl+S    — save regions to JSON (in editor)
Ctrl+Q    — quit
Escape    — cancel polygon creation / exit editor / quit
"""

import copy
import json
import math
import os
import shutil
import subprocess
import sys

from PyQt5.QtCore import Qt, QPoint, QRect, QRectF, QTimer
from PyQt5.QtGui import (
    QPixmap, QCursor, QPainter, QColor, QPen, QFont, QBrush,
    QPolygon,
)
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QToolTip, QMenu, QWidget,
    QMessageBox, QInputDialog, QFileDialog, QDialog,
    QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QDialogButtonBox,
)


# ── Constants ────────────────────────────────────────────────────────

REGION_COLORS = [
    QColor(255, 80, 80, 100),   QColor(80, 180, 255, 100),
    QColor(80, 220, 120, 100),  QColor(255, 200, 60, 100),
    QColor(200, 100, 255, 100), QColor(255, 140, 60, 100),
    QColor(60, 220, 220, 100),  QColor(255, 100, 200, 100),
    QColor(160, 200, 80, 100),  QColor(120, 120, 255, 100),
]
HANDLE_SIZE = 8
CLOSE_TOLERANCE = 15  # pixels in display coords to close a polygon
MIN_VISIBLE = 20      # min pixels of a region that must stay inside the image
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp"}


# ── Region helpers ───────────────────────────────────────────────────

def region_contains(region, img_point: QPoint) -> bool:
    """Test if an image-space point is inside a region."""
    if "rect" in region:
        return region["rect"].contains(img_point)
    poly = region["polygon"]
    return QPolygon(poly).containsPoint(img_point, Qt.OddEvenFill)


# ── Canvas widget ────────────────────────────────────────────────────

class CanvasWidget(QWidget):

    def __init__(self, parent):
        super().__init__(parent)
        self.setMouseTracking(True)

    @property
    def app(self):
        return self.parent()

    def sizeHint(self):
        if self.app.display_pixmap:
            return self.app.display_pixmap.size()
        return super().sizeHint()

    def paintEvent(self, event):
        """Render the canvas: background, image, editor overlays, and toast."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # Black background (visible as margins when image doesn't fill)
        p.fillRect(self.rect(), QColor(0, 0, 0))

        if self.app.display_pixmap:
            ox, oy = self.app.pixmap_offset()
            p.drawPixmap(ox, oy, self.app.display_pixmap)

        if not self.app.editor_mode:
            self._draw_toast(p)
            p.end()
            return

        font = QFont("Sans", 9, QFont.Bold)
        p.setFont(font)

        for i, region in enumerate(self.app.regions):
            self._draw_region(p, region, i)

        # In-progress polygon
        if self.app.poly_points:
            self._draw_poly_creation(p)

        # In-progress rectangle
        if self.app.creating_rect:
            p.setBrush(QBrush(QColor(255, 255, 255, 40)))
            p.setPen(QPen(QColor(255, 255, 255), 2, Qt.DashLine))
            p.drawRect(self.app.creating_rect)

        # Handles on selected region
        if self.app.selected_region:
            self._draw_handles(p, self.app.selected_region)

        # Tool indicator
        if self.app.editor_mode:
            tool = self.app.editor_tool
            label = f"[{tool.upper()}]  R=rectangle  P=polygon"
            p.setPen(QColor(255, 255, 255))
            p.setFont(QFont("Sans", 10, QFont.Bold))
            p.drawText(10, self.height() - 10, label)

        self._draw_toast(p)
        p.end()

    def _draw_toast(self, p):
        """Draw the fading notification text in the top-right corner."""
        toast = self.app._toast_text
        alpha = self.app._toast_alpha
        if not toast or alpha <= 0:
            return
        p.setFont(QFont("Sans", 12, QFont.Bold))
        r, g, b = self.app.toast_color
        color = QColor(r, g, b, alpha)
        p.setPen(color)
        margin = 20
        rect = QRectF(0, margin, self.width() - margin, 30)
        p.drawText(rect, Qt.AlignRight | Qt.AlignTop, toast)

    def _draw_region(self, p, region, index):
        """Draw a region overlay with color fill, border, and name+command label."""
        color = REGION_COLORS[index % len(REGION_COLORS)]
        is_selected = region is self.app.selected_region

        border = QColor(color)
        border.setAlpha(220)
        pen = QPen(QColor(255, 255, 255), 3) if is_selected else QPen(border, 2)
        p.setBrush(QBrush(color))
        p.setPen(pen)

        if "rect" in region:
            disp = self.app.image_rect_to_display(region["rect"])
            p.drawRect(disp)
            text_rect = disp
        else:
            disp_poly = self.app.image_polygon_to_display(region["polygon"])
            p.drawPolygon(disp_poly)
            text_rect = disp_poly.boundingRect()

        p.setPen(QColor(255, 255, 255))
        label = f"{region['name']}\n{region['command']}"
        p.drawText(QRectF(text_rect).adjusted(4, 2, -4, -2),
                   Qt.AlignTop | Qt.AlignLeft, label)

    def _draw_poly_creation(self, p):
        """Draw the in-progress polygon: edges, cursor line, vertices, and close indicator."""
        pts = self.app.poly_points
        p.setBrush(QBrush(QColor(255, 255, 255, 40)))
        p.setPen(QPen(QColor(255, 255, 255), 2, Qt.DashLine))

        # Draw lines between points
        for i in range(len(pts) - 1):
            p.drawLine(pts[i], pts[i + 1])
        # Line to cursor
        if self.app.poly_cursor:
            p.drawLine(pts[-1], self.app.poly_cursor)

        # Draw vertices
        p.setBrush(QBrush(QColor(255, 255, 255)))
        p.setPen(QPen(QColor(0, 0, 0), 1))
        for pt in pts:
            p.drawEllipse(pt, 5, 5)

        # Highlight first vertex if cursor is close (close zone)
        if self.app.poly_cursor and len(pts) >= 3:
            dist = _point_dist(pts[0], self.app.poly_cursor)
            if dist < CLOSE_TOLERANCE:
                p.setBrush(QBrush(QColor(0, 255, 0, 150)))
                p.setPen(QPen(QColor(0, 255, 0), 2))
                p.drawEllipse(pts[0], 8, 8)

    def _draw_handles(self, p, region):
        """Draw resize handles (rect corners/edges) or vertex handles (polygon)."""
        p.setBrush(QBrush(QColor(255, 255, 255)))
        p.setPen(QPen(QColor(0, 0, 0), 1))

        if "rect" in region:
            disp = self.app.image_rect_to_display(region["rect"])
            for hr in _rect_handle_rects(disp):
                p.drawRect(hr)
        else:
            # Vertex handles for polygon
            for img_pt in region["polygon"]:
                dpt = self.app.map_to_display(img_pt)
                hs = HANDLE_SIZE
                p.drawRect(QRect(dpt.x() - hs // 2, dpt.y() - hs // 2,
                                 hs, hs))


def _rect_handle_rects(rect):
    """Return 8 QRects for a rectangle's resize handles (4 corners + 4 edge midpoints)."""
    hs = HANDLE_SIZE
    cx, cy = rect.center().x(), rect.center().y()
    x1, y1, x2, y2 = rect.left(), rect.top(), rect.right(), rect.bottom()
    return [
        QRect(x1 - hs // 2, y1 - hs // 2, hs, hs),
        QRect(x2 - hs // 2, y1 - hs // 2, hs, hs),
        QRect(x1 - hs // 2, y2 - hs // 2, hs, hs),
        QRect(x2 - hs // 2, y2 - hs // 2, hs, hs),
        QRect(cx - hs // 2, y1 - hs // 2, hs, hs),
        QRect(cx - hs // 2, y2 - hs // 2, hs, hs),
        QRect(x1 - hs // 2, cy - hs // 2, hs, hs),
        QRect(x2 - hs // 2, cy - hs // 2, hs, hs),
    ]


def _point_dist(a: QPoint, b: QPoint) -> float:
    return math.hypot(a.x() - b.x(), a.y() - b.y())


# ── Main window ──────────────────────────────────────────────────────

class ImageDesktop(QMainWindow):

    def __init__(self, image_path: str, desktop_mode: bool = False,
                 maximized_mode: bool = False, shutdown_mode: bool = False):
        """Initialize the launcher: load config, set up editor state, build UI."""
        super().__init__()
        self.image_path = os.path.abspath(image_path)
        self.config_path = os.path.splitext(self.image_path)[0] + ".json"
        self.desktop_mode = desktop_mode
        self.maximized_mode = maximized_mode
        self.shutdown_mode = shutdown_mode

        # Editor state
        self.editor_mode = False
        self.editor_tool = "r"         # "r" = rect, "p" = polygon
        self.selected_region = None
        self.drag_action = None
        self.drag_start_img = None
        self.drag_start_rect = None
        self.drag_start_poly = None
        self.drag_vertex_idx = None
        self.creating_rect = None
        self.create_start = None
        self.poly_points = []          # display coords, in-progress polygon
        self.poly_cursor = None
        self._dirty = False            # unsaved editor changes
        self._swap_source = None       # region waiting for swap target
        self._toast_text = ""
        self._toast_alpha = 0
        self._toast_timer = None

        self.load_config()
        self.init_ui()

    # ── Config ───────────────────────────────────────────────────────

    @staticmethod
    def _detect_platform():
        if sys.platform.startswith("win"):
            return "windows"
        if sys.platform == "darwin":
            return "macos"
        return "linux"

    def load_config(self):
        """Load JSON config and merge regions with platform-specific commands."""
        self.photo = QPixmap(self.image_path)
        if self.photo.isNull():
            sys.exit(f"Error: could not load image '{self.image_path}'")

        with open(self.config_path, "r", encoding="utf-8") as f:
            self.config = json.load(f)

        self.img_w = self.photo.width()
        self.img_h = self.photo.height()
        self.toast_color = tuple(self.config.get("toast_color", [200, 50, 50]))
        self.show_tooltip = self.config.get("show_tooltip", True)

        # Merge geometry (regions) with platform-specific commands
        platform = self._detect_platform()
        cmd_map = self.config.get("commands", {}).get(platform, {})

        self.regions = []
        for r in self.config.get("regions", []):
            name = r["name"]
            cmds = cmd_map.get(name, {})
            region = {
                "name": name,
                "command": cmds.get("command", ""),
                "tooltip": cmds.get("tooltip", ""),
            }
            if "polygon" in r:
                region["polygon"] = [QPoint(x, y) for x, y in r["polygon"]]
            else:
                x1, y1, x2, y2 = r["rect"]
                region["rect"] = QRect(x1, y1, x2 - x1, y2 - y1)
            self.regions.append(region)

    def save_config(self):
        """Split regions into geometry + platform commands and write to JSON."""
        platform = self._detect_platform()

        out_regions = []
        cmd_map = {}
        for r in self.regions:
            entry = {"name": r["name"]}
            if "polygon" in r:
                entry["polygon"] = [[p.x(), p.y()] for p in r["polygon"]]
            else:
                rect = r["rect"]
                entry["rect"] = [rect.x(), rect.y(),
                                 rect.x() + rect.width(),
                                 rect.y() + rect.height()]
            out_regions.append(entry)
            cmd_map[r["name"]] = {
                "command": r["command"],
                "tooltip": r.get("tooltip", ""),
            }

        self.config["regions"] = out_regions
        self.config.pop("image", None)
        if "commands" not in self.config:
            self.config["commands"] = {}
        self.config["commands"][platform] = cmd_map
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=4)
        self._dirty = False
        print(f"Saved: {self.config_path}")

    # ── UI ───────────────────────────────────────────────────────────

    def init_ui(self):
        """Set up window mode (desktop/maximized/windowed), scale the pixmap, create canvas."""
        title = self.config.get("title", "Image Desktop")
        self.setWindowTitle(title)

        screen = QApplication.primaryScreen().availableGeometry()

        if self.desktop_mode:
            self.setWindowFlags(
                Qt.FramelessWindowHint | Qt.WindowStaysOnBottomHint)
            try:
                from PyQt5.QtX11Extras import QX11Info  # noqa: F401
            except ImportError:
                pass
            self.setAttribute(Qt.WA_X11NetWmWindowTypeDesktop, True)
            full = QApplication.primaryScreen().geometry()
            self.setGeometry(full)
            self.display_pixmap = self.photo.scaled(
                full.width(), full.height(),
                Qt.KeepAspectRatio, Qt.SmoothTransformation)
        elif self.maximized_mode:
            self.display_pixmap = self.photo.scaled(
                screen.width(), screen.height(),
                Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.resize(screen.width(), screen.height())
        else:
            if self.img_w > screen.width() or self.img_h > screen.height():
                self.display_pixmap = self.photo.scaled(
                    screen.width(), screen.height(),
                    Qt.KeepAspectRatio, Qt.SmoothTransformation)
            else:
                self.display_pixmap = self.photo

        self.canvas = CanvasWidget(self)
        if not self.desktop_mode and not self.maximized_mode:
            self.resize(self.display_pixmap.width(),
                        self.display_pixmap.height())
        self.setCentralWidget(self.canvas)
        self.setMouseTracking(True)

        self.setStyleSheet(
            "QMainWindow { background-color: black; }"
            "QToolTip { background-color: #ffffcc; color: black; "
            "border: 1px solid #666; padding: 4px; }")

    # ── Coordinate mapping ───────────────────────────────────────────
    # All region coordinates are stored in original image space.
    # These methods convert between image coords and display (widget) coords,
    # accounting for both the scale factor and the centering offset.

    def pixmap_offset(self):
        """Offset to center the pixmap within the canvas."""
        cw = self.canvas.width()
        ch = self.canvas.height()
        pw = self.display_pixmap.width()
        ph = self.display_pixmap.height()
        return (cw - pw) // 2, (ch - ph) // 2

    def _display_scale(self):
        pm = self.display_pixmap
        return pm.width() / self.img_w, pm.height() / self.img_h

    def map_to_image(self, pos: QPoint):
        """Widget coords → image coords."""
        ox, oy = self.pixmap_offset()
        sx, sy = self._display_scale()
        rx = int((pos.x() - ox) / sx)
        ry = int((pos.y() - oy) / sy)
        if 0 <= rx < self.img_w and 0 <= ry < self.img_h:
            return QPoint(rx, ry)
        return None

    def map_to_display(self, img_point: QPoint):
        """Image coords → widget coords."""
        ox, oy = self.pixmap_offset()
        sx, sy = self._display_scale()
        return QPoint(int(img_point.x() * sx) + ox,
                      int(img_point.y() * sy) + oy)

    def image_rect_to_display(self, img_rect: QRect):
        """Convert an image-space QRect to display (widget) coordinates."""
        ox, oy = self.pixmap_offset()
        sx, sy = self._display_scale()
        return QRect(int(img_rect.x() * sx) + ox,
                     int(img_rect.y() * sy) + oy,
                     int(img_rect.width() * sx),
                     int(img_rect.height() * sy))

    def display_rect_to_image(self, disp_rect: QRect):
        """Convert a display-space QRect back to image coordinates."""
        ox, oy = self.pixmap_offset()
        sx, sy = self._display_scale()
        return QRect(int((disp_rect.x() - ox) / sx),
                     int((disp_rect.y() - oy) / sy),
                     int(disp_rect.width() / sx),
                     int(disp_rect.height() / sy))

    def image_polygon_to_display(self, img_poly):
        """Convert image-space polygon points to a display-space QPolygon."""
        ox, oy = self.pixmap_offset()
        sx, sy = self._display_scale()
        return QPolygon([QPoint(int(p.x() * sx) + ox,
                                int(p.y() * sy) + oy)
                         for p in img_poly])

    def get_action_at(self, pos: QPoint):
        """Return the topmost region under the given widget position, or None."""
        pt = self.map_to_image(pos)
        if pt is None:
            return None
        for region in self.regions:
            if region_contains(region, pt):
                return region
        return None

    def _region_tooltip(self, region):
        """Return display text for a region: tooltip only for quit, else tooltip or name."""
        if region.get("command") == "quit":
            return region.get("tooltip", "")
        return region.get("tooltip", "") or region["name"]

    # ── Editor: hit testing ──────────────────────────────────────────

    def _hit_rect_handle(self, pos, region):
        """Hit-test the 8 resize handles of a rect; return direction string or None."""
        disp = self.image_rect_to_display(region["rect"])
        hs = HANDLE_SIZE
        cx, cy = disp.center().x(), disp.center().y()
        x1, y1, x2, y2 = disp.left(), disp.top(), disp.right(), disp.bottom()
        handles = [
            (QRect(x1 - hs, y1 - hs, hs * 2, hs * 2), "TL"),
            (QRect(x2 - hs, y1 - hs, hs * 2, hs * 2), "TR"),
            (QRect(x1 - hs, y2 - hs, hs * 2, hs * 2), "BL"),
            (QRect(x2 - hs, y2 - hs, hs * 2, hs * 2), "BR"),
            (QRect(cx - hs, y1 - hs, hs * 2, hs * 2), "T"),
            (QRect(cx - hs, y2 - hs, hs * 2, hs * 2), "B"),
            (QRect(x1 - hs, cy - hs, hs * 2, hs * 2), "L"),
            (QRect(x2 - hs, cy - hs, hs * 2, hs * 2), "R"),
        ]
        for hrect, direction in handles:
            if hrect.contains(pos):
                return direction
        return None

    def _hit_poly_vertex(self, pos, region):
        """Return vertex index if pos is near a polygon vertex, else None."""
        for i, img_pt in enumerate(region["polygon"]):
            dpt = self.map_to_display(img_pt)
            if _point_dist(pos, dpt) < HANDLE_SIZE + 4:
                return i
        return None

    def _resize_cursor(self, direction):
        return {
            "TL": Qt.SizeFDiagCursor, "BR": Qt.SizeFDiagCursor,
            "TR": Qt.SizeBDiagCursor, "BL": Qt.SizeBDiagCursor,
            "T": Qt.SizeVerCursor, "B": Qt.SizeVerCursor,
            "L": Qt.SizeHorCursor, "R": Qt.SizeHorCursor,
        }.get(direction, Qt.ArrowCursor)

    # ── Events ───────────────────────────────────────────────────────

    def mouseMoveEvent(self, event):
        """Show tooltips and update cursor in normal mode; delegate in editor mode."""
        pos = event.pos()
        if self.editor_mode:
            self._editor_mouse_move(pos, event)
        else:
            action = self.get_action_at(pos)
            if action:
                self.setCursor(QCursor(Qt.PointingHandCursor))
                if self.show_tooltip:
                    tip = self._region_tooltip(action)
                    if tip:
                        QToolTip.showText(event.globalPos(), tip, self)
                    else:
                        QToolTip.hideText()
            else:
                self.setCursor(QCursor(Qt.ArrowCursor))
                QToolTip.hideText()

    def _editor_mouse_move(self, pos, event):
        """Handle editor mouse movement: drag regions/handles, track polygon, update hover."""
        # Dragging rect (move or resize)?
        if self.drag_action and event.buttons() & Qt.LeftButton:
            img_pt = self.map_to_image(pos)
            if img_pt is None:
                return
            dx = img_pt.x() - self.drag_start_img.x()
            dy = img_pt.y() - self.drag_start_img.y()

            if self.drag_action == "move":
                if "rect" in self.selected_region:
                    r = QRect(self.drag_start_rect)
                    nx = max(-r.width() + MIN_VISIBLE,
                             min(r.x() + dx, self.img_w - MIN_VISIBLE))
                    ny = max(-r.height() + MIN_VISIBLE,
                             min(r.y() + dy, self.img_h - MIN_VISIBLE))
                    r.moveTopLeft(QPoint(nx, ny))
                    self.selected_region["rect"] = r
                else:
                    bb = QPolygon(self.drag_start_poly).boundingRect()
                    cdx = max(MIN_VISIBLE - bb.x() - bb.width(),
                              min(dx, self.img_w - MIN_VISIBLE - bb.x()))
                    cdy = max(MIN_VISIBLE - bb.y() - bb.height(),
                              min(dy, self.img_h - MIN_VISIBLE - bb.y()))
                    new_poly = [QPoint(p.x() + cdx, p.y() + cdy)
                                for p in self.drag_start_poly]
                    self.selected_region["polygon"] = new_poly
            elif self.drag_action == "vertex":
                self.selected_region["polygon"][self.drag_vertex_idx] = img_pt
            else:
                # Rect resize
                r = QRect(self.drag_start_rect)
                d = self.drag_action
                if "L" in d:
                    r.setLeft(self.drag_start_rect.left() + dx)
                if "R" in d:
                    r.setRight(self.drag_start_rect.right() + dx)
                if "T" in d:
                    r.setTop(self.drag_start_rect.top() + dy)
                if "B" in d:
                    r.setBottom(self.drag_start_rect.bottom() + dy)
                self.selected_region["rect"] = r.normalized()

            self.canvas.update()
            return

        # Creating rect?
        if self.create_start and event.buttons() & Qt.LeftButton:
            self.creating_rect = QRect(self.create_start, pos).normalized()
            self.canvas.update()
            return

        # Polygon cursor tracking
        if self.poly_points:
            self.poly_cursor = pos
            self.canvas.update()
            return

        # Hover cursors
        if self.selected_region:
            if "rect" in self.selected_region:
                handle = self._hit_rect_handle(pos, self.selected_region)
                if handle:
                    self.setCursor(QCursor(self._resize_cursor(handle)))
                    return
            else:
                vi = self._hit_poly_vertex(pos, self.selected_region)
                if vi is not None:
                    self.setCursor(QCursor(Qt.SizeAllCursor))
                    return

        action = self.get_action_at(pos)
        if action:
            self.setCursor(QCursor(Qt.OpenHandCursor))
            if self.show_tooltip:
                tip = self._region_tooltip(action)
                if tip:
                    QToolTip.showText(event.globalPos(), tip, self)
        else:
            self.setCursor(QCursor(Qt.CrossCursor))
            QToolTip.hideText()

    def mousePressEvent(self, event):
        """Dispatch clicks: right-click menu, editor actions, or command launch."""
        pos = event.pos()

        if event.button() == Qt.RightButton:
            if self._swap_source:
                self._cancel_swap()
            elif self.poly_points:
                # Cancel polygon creation
                self.poly_points = []
                self.poly_cursor = None
                self.canvas.update()
            else:
                self.show_context_menu(event.globalPos())
            return

        if event.button() != Qt.LeftButton:
            return

        if self.editor_mode:
            self._editor_mouse_press(pos)
        else:
            action = self.get_action_at(pos)
            if action:
                cmd = action["command"]
                if not cmd:
                    self._show_toast(f"'{action['name']}' — not assigned (press F2)")
                    return
                print(f"▶ {action['name']}: {cmd}")
                if cmd == "quit":
                    self.confirm_quit()
                    return
                # Validate executable before launching (shell=True hides errors)
                first_token = cmd.split()[0]
                if not shutil.which(first_token) and not os.path.isfile(first_token):
                    self._show_toast(f"Command not found: {first_token}")
                    return
                try:
                    subprocess.Popen(cmd, shell=True,
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                except Exception as e:
                    self._show_toast(f"Error: {e}")

    def _editor_mouse_press(self, pos):
        """Handle left-click in editor: swap, polygon, handle drag, select, or create."""
        # Priority: swap mode > polygon creation > handle drag > region select > new shape
        if self._swap_source:
            target = self.get_action_at(pos)
            if target and target is not self._swap_source:
                src = self._swap_source
                src["command"], target["command"] = target["command"], src["command"]
                src["tooltip"], target["tooltip"] = target["tooltip"], src["tooltip"]
                self._dirty = True
            self._cancel_swap()
            self.canvas.update()
            return

        # If building a polygon, add point or close
        if self.poly_points:
            if len(self.poly_points) >= 3:
                if _point_dist(self.poly_points[0], pos) < CLOSE_TOLERANCE:
                    self._finish_polygon()
                    return
            self.poly_points.append(pos)
            self.canvas.update()
            return

        # Check handles on selected region
        if self.selected_region:
            if "rect" in self.selected_region:
                handle = self._hit_rect_handle(pos, self.selected_region)
                if handle:
                    self.drag_action = handle
                    self.drag_start_img = self.map_to_image(pos)
                    self.drag_start_rect = QRect(self.selected_region["rect"])
                    return
            else:
                vi = self._hit_poly_vertex(pos, self.selected_region)
                if vi is not None:
                    self.drag_action = "vertex"
                    self.drag_vertex_idx = vi
                    self.drag_start_img = self.map_to_image(pos)
                    return

        # Click on a region → select + start move
        action = self.get_action_at(pos)
        if action:
            self.selected_region = action
            self.drag_action = "move"
            self.drag_start_img = self.map_to_image(pos)
            if "rect" in action:
                self.drag_start_rect = QRect(action["rect"])
                self.drag_start_poly = None
            else:
                self.drag_start_rect = None
                self.drag_start_poly = [QPoint(p) for p in action["polygon"]]
            self.setCursor(QCursor(Qt.ClosedHandCursor))
            self.canvas.update()
            return

        # Empty space → start creating
        self.selected_region = None
        if self.editor_tool == "p":
            self.poly_points = [pos]
            self.poly_cursor = pos
        else:
            self.create_start = pos
            self.creating_rect = None
        self.canvas.update()

    def mouseReleaseEvent(self, event):
        """Complete drag operations or finalize rectangle creation on release."""
        if event.button() != Qt.LeftButton:
            return

        if self.drag_action:
            self._dirty = True
            self.drag_action = None
            self.drag_start_img = None
            self.drag_start_rect = None
            self.drag_start_poly = None
            self.drag_vertex_idx = None
            self.canvas.update()
            return

        if self.create_start and self.creating_rect:
            img_rect = self.display_rect_to_image(self.creating_rect)
            if img_rect.width() > 10 and img_rect.height() > 10:
                self._prompt_new_region(rect=img_rect)
            self.creating_rect = None
            self.create_start = None
            self.canvas.update()
            return

        self.create_start = None

    def _finish_polygon(self):
        """Close the polygon being drawn and create the region."""
        img_points = []
        for dp in self.poly_points:
            ip = self.map_to_image(dp)
            if ip:
                img_points.append(ip)
        self.poly_points = []
        self.poly_cursor = None

        if len(img_points) >= 3:
            self._prompt_new_region(polygon=img_points)
        self.canvas.update()

    def _ask_command(self, title="Command", current=""):
        """Show a dialog with a text field and a Browse button for commands."""
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        layout = QVBoxLayout(dlg)

        layout.addWidget(QLabel("Command to execute:"))
        row = QHBoxLayout()
        line = QLineEdit(current)
        line.setMinimumWidth(300)
        row.addWidget(line)
        browse = QPushButton("Browse...")
        row.addWidget(browse)
        layout.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)

        def on_browse():
            path, _ = QFileDialog.getOpenFileName(
                dlg, "Select executable",
                "C:/Program Files" if sys.platform.startswith("win")
                else "/Applications" if sys.platform == "darwin"
                else "/usr/bin")
            if path:
                line.setText(path)

        browse.clicked.connect(on_browse)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)

        if dlg.exec_() == QDialog.Accepted:
            return line.text(), True
        return "", False

    def _prompt_new_region(self, rect=None, polygon=None):
        """Show dialogs for name, command, and tooltip, then create the new region."""
        name, ok = QInputDialog.getText(self, "New region", "Name:")
        if not ok or not name.strip():
            return
        command, ok = self._ask_command("New region")
        if not ok:
            return
        tooltip, _ = QInputDialog.getText(self, "New region",
                                          "Tooltip (optional):")
        region = {
            "name": name.strip(),
            "command": command.strip(),
            "tooltip": tooltip.strip(),
        }
        if polygon:
            region["polygon"] = polygon
        else:
            region["rect"] = rect
        self.regions.append(region)
        self.selected_region = region
        self._dirty = True
        self.canvas.update()

    # ── Toast notifications ───────────────────────────────────────────

    def _show_toast(self, text):
        self._toast_text = text
        self._toast_alpha = 255
        if not self._toast_timer:
            self._toast_timer = QTimer(self)
            self._toast_timer.timeout.connect(self._fade_toast)
        self._toast_timer.start(50)  # ~1.6s total fade (255/8 steps * 50ms)
        self.canvas.update()

    def _fade_toast(self):
        self._toast_alpha -= 8
        if self._toast_alpha <= 0:
            self._toast_alpha = 0
            self._toast_text = ""
            self._toast_timer.stop()
            self._toast_timer = None
        self.canvas.update()

    # ── Swap command ─────────────────────────────────────────────────

    def _start_swap(self, region):
        self._swap_source = region
        self.setCursor(QCursor(Qt.CrossCursor))
        title = self.config.get("title", "Image Desktop")
        self.setWindowTitle(f"{title} [Click on the region to swap with...]")

    def _cancel_swap(self):
        self._swap_source = None
        self.setCursor(QCursor(Qt.ArrowCursor))
        title = self.config.get("title", "Image Desktop")
        if self.editor_mode:
            title += " [EDITOR - F2 exit | Ctrl+S save]"
        self.setWindowTitle(title)

    # ── Context menu ─────────────────────────────────────────────────

    def show_context_menu(self, global_pos):
        """Build and display context menu with editor actions, reload, and quit."""
        pos = self.mapFromGlobal(global_pos)
        menu = QMenu(self)
        action_info = self.get_action_at(pos)

        if self.editor_mode:
            if action_info:
                header = menu.addAction(f"▪ {action_info['name']}")
                header.setEnabled(False)
                menu.addSeparator()

                edit_act = menu.addAction("Edit name/command...")
                edit_act.triggered.connect(
                    lambda: self._edit_region(action_info))
                del_act = menu.addAction("Delete region")
                del_act.triggered.connect(
                    lambda: self._delete_region(action_info))
                swap_act = menu.addAction("Swap command with...")
                swap_act.triggered.connect(
                    lambda: self._start_swap(action_info))
                clear_act = menu.addAction("Clear command")
                clear_act.setEnabled(bool(action_info["command"]))
                clear_act.triggered.connect(
                    lambda: self._clear_command(action_info))

                menu.addSeparator()

                idx = self.regions.index(action_info)
                front_act = menu.addAction("Bring to front")
                front_act.setEnabled(idx > 0)
                front_act.triggered.connect(
                    lambda: self._move_region(action_info, 0))
                fwd_act = menu.addAction("Move forward")
                fwd_act.setEnabled(idx > 0)
                fwd_act.triggered.connect(
                    lambda: self._move_region(action_info, idx - 1))
                bwd_act = menu.addAction("Move backward")
                bwd_act.setEnabled(idx < len(self.regions) - 1)
                bwd_act.triggered.connect(
                    lambda: self._move_region(action_info, idx + 1))
                back_act = menu.addAction("Send to back")
                back_act.setEnabled(idx < len(self.regions) - 1)
                back_act.triggered.connect(
                    lambda: self._move_region(
                        action_info, len(self.regions) - 1))

                menu.addSeparator()

            save_act = menu.addAction("Save (Ctrl+S)")
            save_act.triggered.connect(self.save_config)
        else:
            if action_info:
                header = menu.addAction(f"▪ {action_info['name']}")
                header.setEnabled(False)
                menu.addSeparator()
            reload_act = menu.addAction("Reload config")
            reload_act.triggered.connect(self.reload_config)

        menu.addSeparator()
        editor_label = ("Exit editor (F2)" if self.editor_mode
                        else "Region editor (F2)")
        menu.addAction(editor_label).triggered.connect(self.toggle_editor)
        menu.addSeparator()
        menu.addAction("Quit").triggered.connect(self.confirm_quit)
        menu.exec_(global_pos)

    def _move_region(self, region, new_index):
        self.regions.remove(region)
        self.regions.insert(new_index, region)
        self._dirty = True
        self.canvas.update()

    def _edit_region(self, region):
        """Show dialogs to edit a region's name, command, and tooltip."""
        name, ok = QInputDialog.getText(
            self, "Edit region", "Name:", text=region["name"])
        if ok and name.strip():
            region["name"] = name.strip()
        command, ok = self._ask_command("Edit region", region["command"])
        if ok:
            region["command"] = command.strip()
        tooltip, ok = QInputDialog.getText(
            self, "Edit region", "Tooltip:",
            text=region.get("tooltip", ""))
        if ok:
            region["tooltip"] = tooltip.strip()
        self._dirty = True
        self.canvas.update()

    def _clear_command(self, region):
        region["command"] = ""
        region["tooltip"] = ""
        self._dirty = True
        self.canvas.update()

    def _delete_region(self, region):
        """Confirm and delete a region, deselecting it if currently selected."""
        reply = QMessageBox.question(
            self, "Delete", f"Delete '{region['name']}'?",
            QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            if self.selected_region is region:
                self.selected_region = None
            self.regions.remove(region)
            self._dirty = True
            self.canvas.update()

    def toggle_editor(self):
        """Enter or leave editor mode, prompting to save unsaved changes on exit."""
        if self.editor_mode and self._dirty:
            reply = QMessageBox.question(
                self, "Unsaved changes",
                "There are unsaved changes. Save before leaving the editor?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if reply == QMessageBox.Cancel:
                return
            if reply == QMessageBox.Yes:
                self.save_config()
            else:
                # Discard: reload regions from disk
                self.load_config()

        self.editor_mode = not self.editor_mode
        if self.editor_mode:
            # Snapshot for potential discard
            self._regions_backup = copy.deepcopy(self.regions)
        else:
            self._regions_backup = None
            self.selected_region = None
            self.drag_action = None
            self.creating_rect = None
            self.poly_points = []
            self.poly_cursor = None
            self._swap_source = None
            self._dirty = False
        title = self.config.get("title", "Image Desktop")
        if self.editor_mode:
            title += " [EDITOR - F2 exit | Ctrl+S save]"
        self.setWindowTitle(title)
        self.canvas.update()

    def _toggle_maximized(self):
        """Toggle between maximized and windowed mode. Ignored in desktop mode."""
        if self.desktop_mode:
            return
        screen = QApplication.primaryScreen().availableGeometry()
        if self.isMaximized():
            self.showNormal()
            if self.img_w > screen.width() or self.img_h > screen.height():
                self.display_pixmap = self.photo.scaled(
                    screen.width(), screen.height(),
                    Qt.KeepAspectRatio, Qt.SmoothTransformation)
            else:
                self.display_pixmap = self.photo
            self.resize(self.display_pixmap.width(),
                        self.display_pixmap.height())
        else:
            self.display_pixmap = self.photo.scaled(
                screen.width(), screen.height(),
                Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.showMaximized()
        self.canvas.update()

    def keyPressEvent(self, event):
        """Dispatch keyboard shortcuts: F2, F11, R/P tools, Ctrl+S, Delete, Ctrl+Q, Escape."""
        if event.key() == Qt.Key_F2:
            self.toggle_editor()
        elif event.key() == Qt.Key_F11:
            self._toggle_maximized()
        elif event.key() == Qt.Key_R and self.editor_mode:
            self.editor_tool = "r"
            self.canvas.update()
        elif event.key() == Qt.Key_P and self.editor_mode:
            self.editor_tool = "p"
            self.canvas.update()
        elif (event.key() == Qt.Key_S
              and event.modifiers() & Qt.ControlModifier):
            if self.editor_mode:
                self.save_config()
        elif event.key() == Qt.Key_Delete and self.editor_mode:
            if self.selected_region:
                self._delete_region(self.selected_region)
        elif (event.key() == Qt.Key_Q
              and event.modifiers() & Qt.ControlModifier):
            self.confirm_quit()
        elif event.key() == Qt.Key_Escape:
            if self._swap_source:
                self._cancel_swap()
            elif self.poly_points:
                self.poly_points = []
                self.poly_cursor = None
                self.canvas.update()
            elif self.editor_mode:
                self.toggle_editor()
            elif not self.desktop_mode:
                self.confirm_quit()

    def confirm_quit(self):
        if self.shutdown_mode:
            reply = QMessageBox.question(
                self, "Shutdown", "Shut down the computer?",
                QMessageBox.Yes | QMessageBox.No)
            if reply == QMessageBox.Yes:
                self._do_shutdown()
                QApplication.quit()
            return
        reply = QMessageBox.question(
            self, "Quit", "Quit Image Desktop?",
            QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            QApplication.quit()

    def _do_shutdown(self):
        """Execute a system shutdown."""
        platform = self._detect_platform()
        if platform == "windows":
            subprocess.Popen(["shutdown", "/s", "/t", "0"])
        elif platform == "macos":
            subprocess.Popen(["osascript", "-e",
                              'tell app "System Events" to shut down'])
        else:
            subprocess.Popen(["systemctl", "poweroff"])

    def reload_config(self):
        """Reload the JSON config file and rebuild the UI from scratch."""
        try:
            self.load_config()
            self.init_ui()
            print("Config reloaded.")
        except Exception as e:
            QMessageBox.warning(self, "Error",
                                f"Error reloading config:\n{e}")


# ── Main ─────────────────────────────────────────────────────────────

def _ensure_config(image_path):
    """Ensure a companion JSON config exists for the image. Create if missing."""
    json_path = os.path.splitext(image_path)[0] + ".json"
    if os.path.exists(json_path):
        return False
    config = {
        "title": os.path.splitext(os.path.basename(image_path))[0],
        "regions": [],
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)
    print(f"Config created: {json_path}")
    print("Entering editor mode (F2) to define regions.")
    return True


def main():
    """Parse command-line arguments, create the application window, and run the event loop."""
    flags = {"--desktop", "--maximized", "--shutdown"}
    desktop_mode = "--desktop" in sys.argv
    maximized_mode = "--maximized" in sys.argv
    shutdown_mode = "--shutdown" in sys.argv
    args = [a for a in sys.argv[1:] if a not in flags]

    if not args:
        # Search for a default image in img/
        img_dir = os.path.normpath(
            os.path.join(os.path.dirname(__file__), "img"))
        base = os.path.join(
            img_dir,
            "f-5-residence-studio-ar-d-architects-"
            "img~4581de9504654932_14-3550-1-f524bb8")
        image_path = None
        for ext in IMAGE_EXTENSIONS:
            candidate = base + ext
            if os.path.exists(candidate):
                image_path = candidate
                break
        if not image_path:
            print("Usage: python3 image_desktop.py [--desktop] <image>")
            sys.exit(1)
        auto_editor = False
    else:
        image_path = args[0]
        ext = os.path.splitext(image_path)[1].lower()
        if ext not in IMAGE_EXTENSIONS:
            print(f"Error: unrecognized image format '{ext}'")
            sys.exit(1)
        auto_editor = _ensure_config(image_path)

    if desktop_mode:
        print("DESKTOP MODE active. Ctrl+Q or right click → Quit.")

    app = QApplication(sys.argv)
    window = ImageDesktop(image_path, desktop_mode, maximized_mode,
                          shutdown_mode)
    if auto_editor:
        window.toggle_editor()
    if maximized_mode:
        window.showMaximized()
    else:
        window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
