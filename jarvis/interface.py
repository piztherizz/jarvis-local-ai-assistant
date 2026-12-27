# Copyright (c) 2026 piztherizz. All rights reserved. The file LICENSE says what is allowed.

"""
The interface: everything you see
=================================

    1.  Look and feel       colours, fonts and screen scaling
    2.  Building blocks     panel, button, visualizer, conversation, dialog
    3.  Application         the window, and what happens when you use it
    4.  Start

Important rule: background threads never touch the window. They put events in a
queue, and the main thread empties that queue about 30 times per second.
"""

import ctypes
import hashlib
import math
import os
import re
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from collections import deque
from datetime import datetime
from tkinter import font as tkfont
from tkinter import messagebox, ttk

from jarvis import commands, computer, video, voice
from jarvis.assistant import (
    DATA_FOLDER, MAX_INPUT_CHARACTERS, MESSAGES_SHOWN_AT_START, MODEL, SHOW_BOOT_SCREEN,
    Assistant, JarvisError, current_timestamp, estimate_tokens, load_model_early, part_of_day,
    run_in_background, short_time)


# ===== 1. LOOK AND FEEL ======================================================

BACKGROUND = "#03080f"
GRID_LINE = "#08141f"
PANEL_COLOUR = "#06111c"
RAISED_PANEL = "#0a1b2a"
BORDER = "#134058"
CYAN = "#2fe0ff"
BLUE = "#3d9bff"
TEAL = "#35f2c0"
AMBER = "#ffb84d"
RED = "#ff5f6b"
TEXT_COLOUR = "#d6ecf5"
MUTED = "#7fa3b5"
UNLIT = "#0e2536"
WHITE = "#ffffff"
BRIGHT = "#dffaff"

# How the visualizer looks and moves in each state:
#   spin      rotation speed of the rings       pulse     core pulses per second
#   depth     strength of the pulse, 0 to 1     bars      basic height of the bars
#   reaction  how strongly the bars react to typing and to replies
STATES = {
    "STANDBY": dict(colour=CYAN, spin=0.35, pulse=0.22, depth=0.55, bars=0.06, reaction=0.0),
    "RECEIVING INPUT": dict(colour=TEAL, spin=0.8, pulse=0.8, depth=0.6, bars=0.22, reaction=0.6),
    "PROCESSING": dict(colour=AMBER, spin=3.4, pulse=1.7, depth=1.0, bars=0.30, reaction=0.0),
    "RESPONDING": dict(colour=BLUE, spin=1.2, pulse=1.1, depth=0.8, bars=0.35, reaction=0.65),
}

screen = {"scale": 1.0, "fonts": {}}           # filled in by prepare_screen()


def prepare_screen(root):
    """Choose the size of everything, the fonts and the scrollbar style."""
    # Follow Windows display scaling, but shrink on small or zoomed screens.
    screen["scale"] = min(root.winfo_fpixels("1i") / 96,
                          root.winfo_screenwidth() / 1240,
                          root.winfo_screenheight() / 790)
    installed_fonts = set(tkfont.families(root))
    wanted_fonts = {
        "title": ("Bahnschrift", "Segoe UI"),
        "body": ("Segoe UI", "Arial"),
        "code": ("Cascadia Mono", "Consolas", "Courier New"),
    }
    for use, names in wanted_fonts.items():
        available = [name for name in names if name in installed_fonts]
        screen["fonts"][use] = available[0] if available else "TkDefaultFont"

    style = ttk.Style(root)
    style.theme_use("clam")
    style.layout("Jarvis.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
        "sticky": "ns",
        "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    style.configure("Jarvis.Vertical.TScrollbar", troughcolor=PANEL_COLOUR, background=BORDER,
                    bordercolor=PANEL_COLOUR, lightcolor=BORDER, darkcolor=BORDER,
                    width=scaled(8), arrowsize=scaled(8))
    style.map("Jarvis.Vertical.TScrollbar",
              background=[("disabled", PANEL_COLOUR), ("active", CYAN)],
              lightcolor=[("disabled", PANEL_COLOUR)], darkcolor=[("disabled", PANEL_COLOUR)])


# Options shared by all text boxes
FLAT_TEXT = dict(wrap="word", relief="flat", borderwidth=0, highlightthickness=0)


def scaled(size):
    """Convert a design size to pixels on this screen."""
    return round(size * screen["scale"])


def make_font(use, size, *styles):
    """Font for "title", "body" or "code" text. Tk reads negative sizes as pixels."""
    return (screen["fonts"][use], -max(scaled(size), 9), *styles)


def colour_parts(colour):
    """Split "#rrggbb" into three numbers from 0 to 255."""
    return [int(colour[position:position + 2], 16) for position in (1, 3, 5)]


def mix_colours(first, second, amount):
    """Mix two colours. 0 gives the first one and 1 gives the second one."""
    parts = []
    for one, two in zip(colour_parts(first), colour_parts(second)):
        parts.append(round(one + (two - one) * amount))
    return "#%02x%02x%02x" % tuple(parts)


def cut_corner_shape(width, height, cut):
    """Points of a rectangle without its top-left and bottom-right corners."""
    return [cut, 0, width, 0, width, height - cut, width - cut, height, 0, height, 0, cut]


def draw_hexagons(canvas, width, height, side, colour, tags="", clear_circle=(0, 0, 0)):
    """Draw a honeycomb pattern. It stays outside clear_circle (center x, center y, radius)."""
    half_height = side * math.sqrt(3) / 2
    clear_x, clear_y, clear_radius = clear_circle
    for column in range(int(width / (side * 1.5)) + 2):
        for row in range(int(height / (half_height * 2)) + 2):
            x, y = column * side * 1.5, (row * 2 + column % 2) * half_height
            if math.hypot(x - clear_x, y - clear_y) < clear_radius:
                continue
            # Three of the six sides are enough. The neighbours draw the others.
            canvas.create_line(x - side / 2, y - half_height, x + side / 2, y - half_height,
                               x + side, y, x + side / 2, y + half_height, fill=colour, tags=tags)


def shorten_text(text, font, width):
    """Fit text on one line of the given pixel width."""
    text = " ".join(text.split())
    if font.measure(text) <= width:
        return text
    while text and font.measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def use_dark_title_bar(window):
    """Ask Windows for a dark title bar. Does nothing where that is not supported."""
    try:
        window.update_idletasks()
        window_handle = ctypes.windll.user32.GetParent(window.winfo_id())
        enabled = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(        # 20 is the dark mode setting
            ctypes.c_void_p(window_handle), 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
    except (AttributeError, OSError):
        pass


# ===== 2. BUILDING BLOCKS ====================================================

HEADER_HEIGHT = 34                     # space for a panel's title


class Panel(tk.Canvas):
    """A dashboard panel with a frame and an optional title.

    `draw_function(panel)` draws what is inside. It runs again after every resize
    and whenever redraw() is called.
    """

    def __init__(self, parent, title="", draw_function=None):
        super().__init__(parent, bg=BACKGROUND, highlightthickness=0, width=1, height=1)
        self.title = title
        self.draw_function = draw_function
        self.panel_width = self.panel_height = 1
        self.bind("<Configure>", self.on_resize)

    def on_resize(self, event):
        """Draw everything again in the new size."""
        self.panel_width, self.panel_height = event.width, event.height
        self.draw_frame()
        self.redraw()

    def redraw(self):
        """Replace the content with an up-to-date version."""
        self.delete("content")
        if self.panel_width > 1:
            self.draw_content()

    def draw_content(self):
        """Draw what is inside the panel."""
        if self.draw_function:
            self.draw_function(self)

    def draw_frame(self):
        """Draw the outline, the bright corners and the title."""
        self.delete("frame")
        cut, right, bottom = scaled(12), self.panel_width - 1, self.panel_height - 1
        self.create_polygon(cut_corner_shape(right, bottom, cut), fill=PANEL_COLOUR,
                            outline=BORDER, tags="frame")
        self.create_line(0, cut + scaled(16), 0, cut, cut, 0, cut + scaled(30), 0,
                         fill=CYAN, width=2, tags="frame")
        self.create_line(right, bottom - cut - scaled(16), right, bottom - cut, right - cut, bottom,
                         right - cut - scaled(30), bottom, fill=CYAN, width=2, tags="frame")
        small, dim = scaled(9), mix_colours(BORDER, CYAN, 0.45)
        self.create_line(right - small, 0, right, 0, right, small, fill=dim, width=2, tags="frame")
        self.create_line(0, bottom - small, 0, bottom, small, bottom, fill=dim, width=2,
                         tags="frame")
        if self.title:
            y = scaled(18)
            self.create_rectangle(scaled(14), y - scaled(5), scaled(17), y + scaled(5),
                                  fill=CYAN, outline="", tags="frame")
            self.write(scaled(24), y, self.title, CYAN, 13, style="bold", tags="frame")
            self.create_line(scaled(14), scaled(31), right - scaled(14), scaled(31),
                             fill=BORDER, tags="frame")
            self.create_line(scaled(14), scaled(31), scaled(74), scaled(31), fill=CYAN,
                             width=2, tags="frame")
            for number, strength in enumerate((1, 0.55, 0.25)):      # three slanted marks
                x = right - scaled(18 + number * 8)
                self.create_line(x - scaled(3), y + scaled(4), x + scaled(3), y - scaled(4),
                                 fill=mix_colours(PANEL_COLOUR, CYAN, strength),
                                 width=scaled(3), tags="frame")
        self.tag_lower("frame")

    def write(self, x, y, text, colour, size, anchor="w", use="title", style="normal",
              tags="content"):
        """Write text. Anchor "w" starts at x, and "e" ends at x."""
        return self.create_text(x, y, text=text, fill=colour, anchor=anchor,
                                font=make_font(use, size, style), tags=tags)

    def write_row(self, y, label, value, colour=TEXT_COLOUR):
        """Write a label on the left and its value on the right."""
        self.write(scaled(14), y, label, MUTED, 12)
        self.write(self.panel_width - scaled(14), y, value, colour, 12, anchor="e")

    def write_rows(self, rows):
        """Write several (label, value, colour) rows below each other."""
        for index, (label, value, colour) in enumerate(rows):
            self.write_row(scaled(HEADER_HEIGHT + 12 + index * 20), label, value, colour)

    def place_inside(self, item, x, y, width, height):
        """Move and resize a widget that was added with create_window."""
        self.coords(item, x, y)
        self.itemconfigure(item, width=max(int(width), 1), height=max(int(height), 1))


class Button(tk.Canvas):
    """Angular button that works with the mouse and the keyboard."""

    def __init__(self, parent, text, command, colour=CYAN, caption="", size=13):
        super().__init__(parent, bg=PANEL_COLOUR, highlightthickness=0, width=1, height=1,
                         takefocus=1, cursor="hand2")
        self.text, self.command, self.colour = text, command, colour
        self.caption, self.size_of_text = caption, size
        self.enabled, self.mouse_over = True, False
        self.bind("<Enter>", lambda event: self.change(mouse_over=True))
        self.bind("<Leave>", lambda event: self.change(mouse_over=False))
        for event_name in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(event_name, lambda event: self.draw())
        for event_name in ("<Return>", "<space>"):
            self.bind(event_name, lambda event: self.press())
        self.bind("<ButtonRelease-1>", self.on_mouse_release)

    def change(self, **changes):
        """Change one or more settings, such as text="STOP" or enabled=False."""
        for name, value in changes.items():
            setattr(self, name, value)
        self.configure(cursor="hand2" if self.enabled else "arrow", takefocus=int(self.enabled))
        self.draw()

    def press(self):
        """Do what the button is for."""
        if self.enabled:
            self.command()

    def on_mouse_release(self, event):
        """A click only counts if the mouse is still on the button."""
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.press()

    def draw(self):
        """Draw the button in its current state."""
        self.delete("all")
        width, height = self.winfo_width() - 1, self.winfo_height() - 1
        highlighted = self.enabled and (self.mouse_over or self.focus_get() is self)
        colour = self.colour if self.enabled else BORDER
        self.create_polygon(
            cut_corner_shape(width, height, scaled(7)),
            fill=mix_colours(PANEL_COLOUR, colour, 0.28 if highlighted else 0.10),
            outline=colour if highlighted else mix_colours(PANEL_COLOUR, colour, 0.55))
        text_y = height / 2 - scaled(7) if self.caption else height / 2
        self.create_text(width / 2, text_y, text=self.text, fill=colour if self.enabled else MUTED,
                         font=make_font("title", self.size_of_text, "bold"))
        if self.caption:
            self.create_text(width / 2, height / 2 + scaled(10), text=self.caption, fill=MUTED,
                             font=make_font("title", 10))


class Visualizer(Panel):
    """The animated JARVIS core.

    The shapes are created once per resize and afterwards only moved, which keeps
    the CPU load low. Tk cannot draw soft glows, so those are calculated once,
    stored as small images and used again.
    """

    BAR_COUNT = 60
    WAVE_POINTS = 36
    PULSE_LEVELS = 12
    # Radius, line width, arc length, number of arcs, speed in degrees per second
    RINGS = ((0.93, 3, 62, 2, 14), (0.84, 6, 34, 3, -22), (0.755, 2, 100, 2, 36),
             (0.475, 3, 48, 3, -48))
    SEGMENTS = 30                              # small blocks in the slow ring
    TRAIL = 9                                  # parts of the light that runs around the core
    GAUGE_BLOCKS = 22                          # blocks in each load gauge beside the core
    GAUGE_RADIUS = 1.17

    def __init__(self, parent):
        super().__init__(parent)
        self.state = "STANDBY"
        self.spin, self.bar_height = STATES[self.state]["spin"], STATES[self.state]["bars"]
        self.energy = 0.0                      # jumps up when something happens, then fades
        self.turn = self.pulse = self.wave_time = 0.0
        self.last_frame_time = time.perf_counter()
        self.radius = 0
        self.background_glow = None
        self.core_images = {}                  # (state, pulse level) -> image
        self.pulse_level = None
        self.arcs, self.bars, self.waves = [], [], []
        self.loads = {"CPU": None, "GPU": None}          # percent, None if unknown
        self.readouts = {"TIME TO FIRST WORD": "-", "SPEED": "-", "SESSION": "00:00:00"}

    def set_state(self, state):
        """Switch to one of the STATES."""
        if state != self.state:
            self.state = state
            self.pulse_level = None            # forces a core image in the new colour
            self.apply_colours()

    def energize(self, amount=1.0):
        """Make the bars jump. Could follow the real sound level once voice exists."""
        self.energy = min(1.0, max(self.energy, amount))

    def set_readout(self, name, value):
        """Change one of the numbers beside the core."""
        self.readouts[name] = value
        self.itemconfigure(f"readout:{name}", text=value)

    def set_loads(self, reading):
        """Show the real CPU and GPU load in the gauges beside the core."""
        self.loads = {"CPU": reading.get("cpu_percent"), "GPU": reading.get("gpu_percent")}
        self.colour_gauges()

    # --- creating the shapes ---

    def draw_content(self):
        """Create all shapes for the current size."""
        center_x, center_y = self.panel_width // 2, self.panel_height // 2
        radius = int(max(min(self.panel_height / 2 - scaled(14), self.panel_width * 0.22), 20))
        self.radius = radius
        self.arcs, self.bars, self.waves = [], [], []
        self.core_images.clear()
        self.pulse_level = None

        glow_size = min(int(radius * 1.12), self.panel_height // 2 - scaled(3))
        draw_hexagons(self, self.panel_width, self.panel_height, scaled(20),
                      mix_colours(PANEL_COLOUR, CYAN, 0.07), "content",
                      (center_x, center_y, radius * 1.6))
        self.background_glow = self.make_glow_image(glow_size)
        self.create_image(center_x, center_y, image=self.background_glow, tags="content")
        self.create_image(center_x, center_y, tags=("content", "core"))

        for number in range(72):               # the scale around the edge
            is_large = number % 6 == 0
            inner = radius * (0.94 if is_large else 0.965)
            across, down = math.cos(math.radians(number * 5)), math.sin(math.radians(number * 5))
            self.create_line(center_x + inner * across, center_y + inner * down,
                             center_x + radius * across, center_y + radius * down,
                             tags=("content", "large_mark" if is_large else "small_mark"))

        for ring_size, line_width, length, count, speed in self.RINGS:
            ring = radius * ring_size
            box = (center_x - ring, center_y - ring, center_x + ring, center_y + ring)
            for number in range(count):
                # A wider, darker arc behind each arc looks like a glow.
                for extra_width, tag in ((3, "arc_glow"), (0, "arc")):
                    item = self.create_arc(*box, style="arc", extent=length,
                                           width=scaled(line_width) + extra_width,
                                           tags=("content", tag))
                    self.arcs.append((item, number * 360 / count, speed))

        def add_arc(size, line_width, length, offset, speed, tag):
            """Add one more arc that move_shapes() turns around the core."""
            ring = radius * size
            item = self.create_arc(center_x - ring, center_y - ring, center_x + ring,
                                   center_y + ring, style="arc", extent=length,
                                   width=scaled(line_width), tags=("content", tag))
            self.arcs.append((item, offset, speed))

        for number in range(self.SEGMENTS):
            add_arc(0.795, 3, 7, number * 360 / self.SEGMENTS, -7, "segment")
        for number in range(self.TRAIL):       # each part is a little brighter
            add_arc(0.885, 3, 8, number * 8, 95, f"trail{number}")
        add_arc(0.93, 5, 16, 95, 14, "accent")
        add_arc(0.93, 5, 16, 275, 14, "accent")
        self.draw_gauges(center_x, center_y)

        for _ in range(self.BAR_COUNT):
            self.bars.append(self.create_line(0, 0, 0, 0, width=scaled(2), tags=("content", "bar")))
        for _ in range(2):
            self.waves.append(self.create_line(0, 0, 0, 0, smooth=True, width=scaled(1.4),
                                               tags=("content", "wave")))
        self.create_text(center_x, center_y, text="J.A.R.V.I.S", fill="#e8fcff", tags="content",
                         font=(screen["fonts"]["title"], -max(int(radius * 0.135), 9), "bold"))
        self.write_readouts(center_x)
        self.apply_colours()
        self.move_shapes()

    def draw_gauges(self, center_x, center_y):
        """Two curved gauges of small blocks: CPU load on the left, GPU load on the right."""
        ring = self.radius * self.GAUGE_RADIUS
        if ring + scaled(60) > center_x:
            return                             # too narrow
        for name, side in (("CPU", -1), ("GPU", 1)):
            for number in range(self.GAUGE_BLOCKS):
                # Angles start at the right and grow upwards. 0% is at the bottom.
                angle = -44 + number * 88 / self.GAUGE_BLOCKS
                start = angle if side == 1 else 180 - angle - 2.8
                self.create_arc(center_x - ring, center_y - ring, center_x + ring,
                                center_y + ring, style="arc", start=start, extent=2.8,
                                width=scaled(7), tags=("content", f"gauge:{name}:{number}"))
            self.write(center_x + side * ring * 0.76, center_y + ring * 0.77, "", MUTED, 11,
                       "w" if side == 1 else "e", tags=("content", f"load:{name}"))
        self.colour_gauges()

    def colour_gauges(self):
        """Light as many blocks as the load needs. High loads turn amber and red."""
        for name, percent in self.loads.items():
            known = percent is not None
            for number in range(self.GAUGE_BLOCKS):
                position = (number + 0.5) / self.GAUGE_BLOCKS * 100
                colour = RED if position > 92 else AMBER if position > 75 else CYAN
                is_lit = known and position <= percent
                self.itemconfigure(f"gauge:{name}:{number}", outline=colour if is_lit else UNLIT)
            self.itemconfigure(f"load:{name}", text=f"{name} {percent:.0f}%" if known else name)

    def write_readouts(self, center_x):
        """Write the state and the numbers in the four corners."""
        left, right = scaled(26), self.panel_width - scaled(26)
        if center_x - self.radius - left < scaled(130):
            return                             # too narrow for text
        top = scaled(30)
        bottom = self.panel_height - top
        self.write(left, top, "ASSISTANT STATE", MUTED, 11)
        self.write(left, top + scaled(20), self.state, CYAN, 18, style="bold",
                   tags=("content", "state"))

        def write_readout(x, y, anchor, label, name):
            """Write a label with its number below it."""
            self.write(x, y, label, MUTED, 11, anchor)
            self.write(x, y + scaled(20), self.readouts[name], TEXT_COLOUR, 17, anchor,
                       tags=("content", f"readout:{name}"))

        write_readout(left, bottom - scaled(20), "w", "SESSION", "SESSION")
        write_readout(right, top, "e", "TIME TO FIRST WORD", "TIME TO FIRST WORD")
        write_readout(right, bottom - scaled(20), "e", "GENERATION SPEED", "SPEED")

        # Thin lines that lead from the numbers to the core.
        center_y, reach = self.panel_height // 2, self.radius * 1.25
        if center_x - reach - left < scaled(150):
            return
        for outside, side in ((left, 1), (right, -1)):
            for y, direction in ((top + scaled(38), 1), (bottom - scaled(38), -1)):
                corner = outside + side * scaled(150)
                end_x, end_y = center_x - side * reach, center_y - direction * scaled(26)
                self.create_line(outside, y, corner, y, end_x, end_y, tags=("content", "callout"))
                self.create_oval(end_x - 3, end_y - 3, end_x + 3, end_y + 3, outline="",
                                 tags=("content", "callout_dot"))

    def make_glow_image(self, half_size, core_colour=None, core_strength=0.0):
        """Calculate a smooth round glow, pixel by pixel.

        Without core_colour this is the large background glow. With it, this is
        the small bright core in the middle.
        """
        radius = self.radius
        panel_parts, cyan_parts = colour_parts(PANEL_COLOUR), colour_parts(CYAN)
        core_parts = colour_parts(core_colour or CYAN)
        edge = 1.12 if core_colour else half_size / radius
        thin_rings = ((1.0, 0.42), (0.885, 0.16), (0.70, 0.30), (0.53, 0.34), (0.42, 0.55))

        # A pixel's colour depends only on its distance to the center. So first
        # calculate one colour for every quarter pixel of distance.
        colours = []
        for step in range(int(half_size * 1.4143 * 4) + 8):
            distance = step / 4
            position = distance / radius       # 0 is the center and 1 is the outer ring
            light = 0.17 * math.exp(-((position - 0.62) / 0.24) ** 2)
            for ring, power in thin_rings:
                light += power * max(0.0, 1 - abs(distance - ring * radius) / 1.3)
            light *= min(1.0, max(0.0, (edge - position) / 0.05))      # fade out at the edge
            core_light = 0.0
            if core_colour and position < 0.45:
                core_light = core_strength * (0.75 * math.exp(-((position - 0.40) / 0.055) ** 2)
                                              + 0.34 * math.exp(-(position / 0.26) ** 2))
                core_light *= min(1.0, (0.45 - position) / 0.03)
            pixel = []
            for panel, cyan, core in zip(panel_parts, cyan_parts, core_parts):
                value = panel + (cyan - panel) * min(light, 1) + core * core_light
                pixel.append(min(255, int(value)))
            colours.append(bytes(pixel))

        # Then look up the pixels of one quarter, and mirror it to get the full circle.
        rows = []
        for y in range(half_size):
            right_half = [colours[int(math.hypot(x + 0.5, y + 0.5) * 4)] for x in range(half_size)]
            rows.append(b"".join(reversed(right_half)) + b"".join(right_half))
        pixels = b"".join(reversed(rows)) + b"".join(rows)
        size = half_size * 2
        return tk.PhotoImage(master=self, data=b"P6 %d %d 255\n" % (size, size) + pixels,
                             format="ppm")

    def apply_colours(self):
        """Colour all shapes for the current state."""
        colour = STATES[self.state]["colour"]
        self.itemconfigure("small_mark", fill=mix_colours(PANEL_COLOUR, colour, 0.35))
        self.itemconfigure("large_mark", fill=colour)
        self.itemconfigure("arc", outline=colour)
        self.itemconfigure("arc_glow", outline=mix_colours(PANEL_COLOUR, colour, 0.35))
        self.itemconfigure("bar", fill=mix_colours(PANEL_COLOUR, colour, 0.85))
        self.itemconfigure("wave", fill=mix_colours(PANEL_COLOUR, colour, 0.7))
        self.itemconfigure("state", text=self.state, fill=colour)
        self.itemconfigure("segment", outline=mix_colours(PANEL_COLOUR, colour, 0.45))
        trail_colour = mix_colours(colour, BRIGHT, 0.4)
        for number in range(self.TRAIL):
            strength = ((number + 1) / self.TRAIL) ** 2
            self.itemconfigure(f"trail{number}",
                               outline=mix_colours(PANEL_COLOUR, trail_colour, strength))
        self.itemconfigure("accent", outline=AMBER)
        self.itemconfigure("callout", fill=mix_colours(PANEL_COLOUR, colour, 0.4))
        self.itemconfigure("callout_dot", fill=colour)

    # --- moving the shapes ---

    def animate(self):
        """Advance one frame. Returns the milliseconds to wait before the next one."""
        now = time.perf_counter()
        seconds = min(now - self.last_frame_time, 0.1)
        self.last_frame_time = now
        style = STATES[self.state]

        # Move a part of the way to the new values, so changes look smooth.
        ease = min(1.0, seconds * 5)
        self.spin += (style["spin"] - self.spin) * ease
        wanted_height = style["bars"] + style["reaction"] * self.energy
        self.bar_height += (wanted_height - self.bar_height) * min(1, ease * 2)
        self.energy *= math.exp(-seconds * 3)
        self.turn += seconds * self.spin
        self.pulse += seconds * style["pulse"]
        self.wave_time += seconds * (1 + self.spin)
        if self.radius:
            self.move_shapes()
        return 50 if self.state == "STANDBY" else 33

    def move_shapes(self):
        """Put every shape in its place for this moment."""
        center_x, center_y, radius = self.panel_width // 2, self.panel_height // 2, self.radius
        moment = self.wave_time

        for item, offset, speed in self.arcs:
            self.itemconfigure(item, start=(offset + self.turn * speed) % 360)

        # The core pulses by switching between a few images of different brightness.
        wave = 0.5 + 0.5 * math.sin(self.pulse * math.tau)
        depth = STATES[self.state]["depth"]
        level = round((1 - depth * (1 - wave)) * (self.PULSE_LEVELS - 1))
        if level != self.pulse_level:
            self.pulse_level = level
            key = (self.state, level)
            if key not in self.core_images:
                strength = 0.15 + 0.85 * level / (self.PULSE_LEVELS - 1)
                self.core_images[key] = self.make_glow_image(
                    int(radius * 0.46), STATES[self.state]["colour"], strength)
            self.itemconfigure("core", image=self.core_images[key])

        # Bars around the core. Adding a few sine waves looks like sound.
        inner = radius * 0.545
        for number, item in enumerate(self.bars):
            angle = number * math.tau / self.BAR_COUNT
            movement = (math.sin(3 * angle + moment * 2.1) + math.sin(5 * angle - moment * 3.3)
                        + math.sin(11 * angle + moment * 4.7)) / 6 + 0.5
            outer = inner + radius * 0.15 * (0.05 + min(1.0, self.bar_height * 1.6) * movement)
            across, down = math.cos(angle), math.sin(angle)
            self.coords(item, center_x + inner * across, center_y + inner * down,
                        center_x + outer * across, center_y + outer * down)

        # One wave line on each side of the core.
        start = radius * 1.32
        length = center_x - start - scaled(24)
        height = radius * 0.42 * self.bar_height
        if length <= 0:
            return
        for side, item in zip((-1, 1), self.waves):
            points = []
            for number in range(self.WAVE_POINTS):
                part = number / (self.WAVE_POINTS - 1)
                swing = (math.sin(part * 19 - moment * 4.2) * 0.6
                         + math.sin(part * 31 - moment * 6.1) * 0.4)
                points.append(center_x + side * (start + part * length))
                points.append(center_y + swing * height * math.sin(part * math.pi))
            self.coords(item, *points)


LINK_PATTERN = re.compile(r"\[([^\]]+)\]\((https://[^\s()]+)\)")       # [text](https://address)


class ConversationPanel(Panel):
    """The scrollable conversation, with streamed text and simple formatting."""

    SENDER_NAMES = {"user": "YOU", "assistant": "J.A.R.V.I.S", "notice": "SYSTEM NOTICE"}

    def __init__(self, parent):
        super().__init__(parent, "CONVERSATION")
        frame = tk.Frame(self, bg=PANEL_COLOUR)
        self.text = tk.Text(
            frame, FLAT_TEXT, bg=PANEL_COLOUR, fg=TEXT_COLOUR, font=make_font("body", 15),
            state="disabled", padx=scaled(8), pady=scaled(4), cursor="arrow", width=1, height=1,
            insertwidth=0, selectbackground=BORDER, selectforeground=WHITE)
        scrollbar = ttk.Scrollbar(frame, style="Jarvis.Vertical.TScrollbar",
                                  command=self.text.yview)
        self.text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.window_item = self.create_window(0, 0, window=frame, anchor="nw")
        self.text.bind("<Button-1>", lambda event: self.text.focus_set())      # allows Ctrl+C
        self.text.bind("<Configure>", lambda event: self.text.after_idle(self.text.see, "end"))
        self.link_count = 0
        self.create_text_styles()
        # The mark "reply" remembers where the current reply starts.
        self.text.mark_set("reply", "end-1c")
        self.text.mark_gravity("reply", "left")

    def create_text_styles(self):
        """Define the look of each kind of text."""
        indent = scaled(14)
        style = self.text.tag_configure
        for role, colour in (("user", BLUE), ("assistant", CYAN), ("notice", AMBER)):
            style(f"{role}_header", foreground=colour, font=make_font("title", 12, "bold"),
                  spacing1=scaled(10), spacing3=scaled(3))
        style("time", foreground=MUTED, font=make_font("title", 11))
        style("body", lmargin1=indent, lmargin2=indent, spacing2=scaled(2), spacing3=scaled(3))
        style("user_body", foreground="#a9cdf5")
        style("notice_body", foreground="#f0d3a2")
        style("bullet", lmargin2=indent + scaled(16))
        style("heading", font=make_font("body", 16, "bold"), foreground=WHITE)
        style("bold", font=make_font("body", 15, "bold"), foreground=WHITE)
        style("inline_code", font=make_font("code", 13), foreground=TEAL)
        style("code", font=make_font("code", 13), foreground=TEAL, background=RAISED_PANEL,
              lmargin1=indent + scaled(8), lmargin2=indent + scaled(8))
        style("thinking", foreground=AMBER, lmargin1=indent, font=make_font("title", 13))
        style("link", foreground=CYAN)
        style("sel", background=BORDER, foreground=WHITE)
        self.text.tag_raise("sel")

    def draw_content(self):
        """Fit the text area inside the panel."""
        self.place_inside(self.window_item, scaled(8), scaled(HEADER_HEIGHT + 2),
                          self.panel_width - scaled(16),
                          self.panel_height - scaled(HEADER_HEIGHT + 14))

    def edit(self, change_function, always_scroll=False):
        """Change the text. Scrolls to the end unless the user has scrolled up."""
        scroll = always_scroll or self.text.yview()[1] >= 0.995
        self.text.configure(state="normal")
        change_function()
        self.text.configure(state="disabled")
        if scroll:
            self.text.see("end")

    def add_message(self, role, content, timestamp="", with_links=False):
        """Add a complete message from the user, the assistant or the system."""
        def change():
            self.insert_header(role, timestamp)
            self.insert_body(role, content, with_links)
        self.edit(change, always_scroll=True)

    # --- the reply that is being generated ---

    def show_thinking(self, step):
        """Show the thinking indicator, or move its dot. Step 0 starts a new reply."""
        def change():
            if step == 0:
                self.insert_header("assistant", current_timestamp())
                self.text.mark_set("reply", "end-1c")
            dots = ["○", "○", "○", "○"]
            dots[step % 4] = "●"
            self.text.delete("reply", "end-1c")
            self.text.insert("end-1c", "Analysing your request   " + "  ".join(dots) + "\n",
                             "thinking")
        self.edit(change, always_scroll=step == 0)

    def remove(self, start):
        """Remove all text from a position to the end."""
        self.edit(lambda: self.text.delete(start, "end-1c"))

    def append_to_reply(self, piece):
        """Add a piece of streamed text."""
        self.edit(lambda: self.text.insert("end-1c", piece, "body"))

    def finish_reply(self, content, with_links=False):
        """Replace the raw streamed text with the formatted version."""
        def change():
            self.text.delete("reply", "end-1c")
            self.insert_body("assistant", content, with_links)
        self.edit(change)

    # --- formatting ---

    def insert_header(self, role, timestamp):
        """Insert the name of the sender and the time."""
        tag = f"{role}_header"
        time_text = f"   {short_time(timestamp)}" if timestamp else ""
        self.text.insert("end-1c", self.SENDER_NAMES[role], tag)
        self.text.insert("end-1c", time_text + "\n", (tag, "time"))

    def insert_body(self, role, content, with_links=False):
        """Insert a message. Only replies from JARVIS contain formatting.

        Links are only clickable in replies of commands, such as /news. The AI model
        can invent web addresses, so its links stay plain text.
        """
        if role != "assistant":
            self.text.insert("end-1c", content + "\n", ("body", f"{role}_body"))
            return
        inside_code = False
        for line in content.split("\n"):
            heading = re.match(r"\s*#{1,6}\s+(.*)", line)             # "## Title"
            bullet = re.match(r"(\s*)[-*•]\s+(.*)", line)             # "- item"
            if line.lstrip().startswith("```"):                       # start or end of code
                inside_code = not inside_code
            elif inside_code:
                self.text.insert("end-1c", line + "\n", ("body", "code"))
            elif heading:
                self.insert_formatted_line(heading[1].replace("**", ""), ("body", "heading"))
            elif with_links and LINK_PATTERN.search(line):
                self.insert_link_line(line)
            elif bullet:
                self.insert_formatted_line(f"{bullet[1]}•  {bullet[2]}", ("body", "bullet"))
            else:
                self.insert_formatted_line(line, ("body",))

    def insert_link_line(self, line):
        """Insert a line such as "- [Headline](https://...)  Dawn, 27 Dec 17:33"."""
        link = LINK_PATTERN.search(line)
        self.text.insert("end-1c", line[:link.start()].replace("- ", "•  "), ("body", "bullet"))
        self.link_count += 1
        link_tag = f"link{self.link_count}"            # each link needs a tag of its own
        self.text.insert("end-1c", link[1], ("body", "bullet", "link", link_tag))
        self.text.tag_bind(link_tag, "<ButtonRelease-1>", lambda event: self.open_link(link[2]))
        self.text.tag_bind(link_tag, "<Enter>", lambda event: self.text.configure(cursor="hand2"))
        self.text.tag_bind(link_tag, "<Leave>", lambda event: self.text.configure(cursor="arrow"))
        self.text.insert("end-1c", line[link.end():] + "\n", ("body", "bullet", "time"))

    def open_link(self, address):
        """Open an article in the browser, unless the user was selecting text."""
        if not self.text.tag_ranges("sel"):
            webbrowser.open(address)

    def insert_formatted_line(self, line, tags):
        """Insert one line, showing **bold** and `code` parts in their own style."""
        position = 0
        for match in re.finditer(r"\*\*(.+?)\*\*|`([^`\n]+)`", line):
            bold_text, code_text = match.groups()
            self.text.insert("end-1c", line[position:match.start()], tags)
            self.text.insert("end-1c", bold_text or code_text,
                             tags + ("bold" if bold_text else "inline_code",))
            position = match.end()
        self.text.insert("end-1c", line[position:] + "\n", tags)


def ask_confirmation(parent, title, message, action):
    """Show a question in the JARVIS style. Returns True if the user confirms."""
    answer = {"confirmed": False}
    dialog = tk.Toplevel(parent, bg=BACKGROUND)
    dialog.withdraw()                          # stay hidden until everything is in place
    dialog.title(title)
    dialog.resizable(False, False)
    dialog.transient(parent)
    width, height = scaled(440), scaled(190)

    def confirm():
        answer["confirmed"] = True
        dialog.destroy()

    Panel(dialog, title.upper()).place(x=scaled(8), y=scaled(8), width=width - scaled(16),
                                       height=height - scaled(16))
    tk.Label(dialog, text=message, bg=PANEL_COLOUR, fg=TEXT_COLOUR, justify="left",
             font=make_font("body", 14), wraplength=width - scaled(60)
             ).place(x=scaled(24), y=scaled(56))
    cancel_button = Button(dialog, "CANCEL", dialog.destroy)
    cancel_button.place(x=width - scaled(264), y=height - scaled(60),
                        width=scaled(110), height=scaled(34))
    Button(dialog, action, confirm, RED).place(x=width - scaled(144), y=height - scaled(60),
                                               width=scaled(116), height=scaled(34))

    dialog.bind("<Escape>", lambda event: dialog.destroy())
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    dialog.geometry(f"{width}x{height}+{x}+{y}")
    use_dark_title_bar(dialog)
    dialog.deiconify()
    dialog.wait_visibility()
    dialog.grab_set()                          # block the main window until answered
    cancel_button.focus_set()
    dialog.wait_window()
    return answer["confirmed"]


# ===== 3. APPLICATION ========================================================

class JarvisApp:
    """Builds the window and connects it to the assistant."""

    PLACEHOLDER = "Ask JARVIS anything, or type / for a command"
    NORMAL_HINT = ("Enter to send    Shift+Enter for a new line    /help for commands    "
                   "F11 for full screen")
    # Commands that end with a space need more text, so they are only prepared.
    QUICK_COMMANDS = (("TIME", "/time"), ("DATE", "/date"), ("NOTES", "/notes"),
                      ("REMEMBER", "/remember "), ("CALCULATE", "/calc "), ("FORGET", "/forget "))

    def __init__(self, root, assistant):
        self.root, self.assistant = root, assistant
        self.start_time = time.monotonic()
        self.timers = {}                       # name -> Tk timer
        self.ollama_status = {"ready": False}  # "online" is added by the first check
        self.hardware = None
        self.load_history = deque(maxlen=60)   # 60 readings, one every 2 seconds
        self.load_source = "GPU"
        self.hint, self.hint_colour = self.NORMAL_HINT, MUTED

        self.busy = False                      # True while a reply is being generated
        self.reply_kind = "chat"               # "command" for the reply of a slow command
        self.received_text = ""                # everything received for this reply
        self.waiting_text = ""                 # received, but not on the screen yet
        self.statistics = None                 # set once the reply is complete
        self.speaker = voice.Speaker()
        self.voice_on = True
        self.speaking = False
        self.listener = voice.Listener(
            lambda name, data, number: self.assistant.events.put((name, (number, data), None)),
            names_to_open=lambda: [*commands.OPENABLE, *computer.easy_names()])
        self.listening = False                 # True while the microphone is used
        self.video_window = None
        self.window_is_hidden = False          # True while a screenshot is taken

        self.set_up_window()
        self.build_panels()
        self.build_input_bar()
        self.show_saved_conversation()
        self.refresh_information()
        self.assistant.start_monitoring()
        self.process_events()
        self.animate()
        self.update_clock()
        if SHOW_BOOT_SCREEN:
            self.show_boot_screen()

    # --- building the window ---

    def set_up_window(self):
        """Set the title, size and shortcut keys."""
        root = self.root
        prepare_screen(root)
        root.title("J.A.R.V.I.S  |  Hybrid Personal AI Assistant")
        root.configure(bg=BACKGROUND)
        screen_width, screen_height = root.winfo_screenwidth(), root.winfo_screenheight()
        width = min(scaled(1480), int(screen_width * 0.96))
        height = min(scaled(900), int(screen_height * 0.89))
        x = (screen_width - width) // 2
        y = max((screen_height - height) // 2 - scaled(28), 0)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(scaled(1120), scaled(690))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = self.report_error
        root.bind("<F11>", lambda event: root.attributes(
            "-fullscreen", not root.attributes("-fullscreen")))
        root.bind("<Escape>", lambda event: root.attributes("-fullscreen", False))
        root.bind("<Configure>", self.on_window_resize)
        use_dark_title_bar(root)

    def build_panels(self):
        """Create all panels. place_panels() gives them their position."""
        root = self.root
        self.backdrop = tk.Canvas(root, bg=BACKGROUND, highlightthickness=0)
        self.backdrop.bind("<Configure>", self.draw_backdrop)
        self.backdrop.place(relwidth=1, relheight=1)

        self.top_bar = Panel(root, "", self.draw_top_bar)
        self.resource_panel = Panel(root, "SYSTEM RESOURCES", self.draw_resources)
        self.model_panel = Panel(root, "AI CORE", self.draw_model)
        self.storage_panel = Panel(root, "MEMORY STATUS", self.draw_storage)
        self.activity_panel = Panel(root, "PROCESSOR ACTIVITY", self.draw_activity)
        self.visualizer = Visualizer(root)
        self.conversation = ConversationPanel(root)
        self.notes_panel = Panel(root, "PERSONAL MEMORY", self.place_notes)
        self.recent_panel = Panel(root, "RECENT CONVERSATION", self.draw_recent)
        self.quick_panel = Panel(root, "QUICK COMMANDS", self.place_quick_commands)
        self.capability_panel = Panel(root, "CAPABILITIES", self.draw_capabilities)

        self.notes_text = tk.Text(
            self.notes_panel, FLAT_TEXT, bg=PANEL_COLOUR, fg=TEXT_COLOUR,
            font=make_font("body", 13), cursor="arrow", state="disabled", spacing3=scaled(5),
            tabs=(scaled(22),), selectbackground=BORDER)
        self.notes_text.tag_configure("number", foreground=CYAN,
                                      font=make_font("title", 13, "bold"))
        self.notes_text.tag_configure("note", lmargin2=scaled(22))
        self.notes_text.tag_configure("empty", foreground=MUTED)
        self.notes_item = self.notes_panel.create_window(0, 0, window=self.notes_text, anchor="nw")

        self.quick_items = []
        for label, command in self.QUICK_COMMANDS:
            # command=command remembers the value of this round of the loop
            button = Button(self.quick_panel, label,
                            lambda command=command: self.on_quick_command(command), size=12)
            self.quick_items.append(
                self.quick_panel.create_window(0, 0, window=button, anchor="nw"))

    def build_input_bar(self):
        """Create the text box and the buttons at the bottom."""
        bar = self.input_bar = Panel(self.root, "", self.draw_input_bar)
        self.entry = tk.Text(
            bar, FLAT_TEXT, height=2, bg=RAISED_PANEL, fg=WHITE, font=make_font("body", 16),
            highlightthickness=1, highlightbackground=BORDER, highlightcolor=CYAN, undo=True,
            insertbackground=CYAN, insertwidth=2, padx=scaled(12), pady=scaled(5),
            selectbackground=BLUE)
        self.placeholder = tk.Label(self.entry, text=self.PLACEHOLDER, bg=RAISED_PANEL, fg=MUTED,
                                    font=make_font("body", 16), cursor="xterm", padx=0, pady=0,
                                    borderwidth=0)
        self.placeholder.bind("<Button-1>", lambda event: self.entry.focus_set())
        self.microphone_button = Button(bar, "MIC", self.on_microphone)
        self.update_microphone_button()
        self.voice_button = Button(bar, "VOICE", self.on_voice_button, caption="on")
        self.send_button = Button(bar, "SEND", self.on_send_button, size=15)
        self.clear_button = Button(bar, "CLEAR", self.on_clear, RED, caption="conversation")
        self.input_items = []
        for widget in (self.microphone_button, self.voice_button, self.entry, self.send_button,
                       self.clear_button):
            self.input_items.append(bar.create_window(0, 0, window=widget, anchor="nw"))

        self.entry.bind("<Return>", self.on_enter_key)
        self.entry.bind("<KP_Enter>", self.on_enter_key)
        self.entry.bind("<Tab>", self.on_tab_key)
        self.entry.bind("<<Modified>>", self.on_entry_change)
        self.update_placeholder()
        self.entry.focus_set()

    def on_window_resize(self, event):
        """Arrange the panels again, but only once for a series of size changes."""
        if event.widget is self.root:
            self.start_timer("layout", 15, self.place_panels)

    def place_panels(self):
        """Give every panel its position and size."""
        width, height = self.root.winfo_width(), self.root.winfo_height()
        gap, side_width, input_height = scaled(10), scaled(272), scaled(100)
        top = 2 * gap + scaled(64)
        body_height = height - top - input_height - 2 * gap

        self.top_bar.place(x=gap, y=gap, width=width - 2 * gap, height=scaled(64))
        self.input_bar.place(x=gap, y=height - gap - input_height, width=width - 2 * gap,
                             height=input_height)

        # A height of None means: use all the space that is left. The last panel
        # is hidden if that space would become smaller than the given minimum.
        self.place_column(gap, top, body_height, scaled(96), [
            (self.resource_panel, scaled(212)), (self.model_panel, scaled(122)),
            (self.storage_panel, scaled(102)), (self.activity_panel, None)])
        self.place_column(width - gap - side_width, top, body_height, scaled(110), [
            (self.notes_panel, None), (self.recent_panel, scaled(112)),
            (self.quick_panel, scaled(148)), (self.capability_panel, scaled(144))])

        center_x, center_width = side_width + 2 * gap, width - 2 * side_width - 4 * gap
        visualizer_height = min(max(int(body_height * 0.42), scaled(210)), scaled(400))
        self.visualizer.place(x=center_x, y=top, width=center_width, height=visualizer_height)
        self.conversation.place(x=center_x, y=top + visualizer_height + gap, width=center_width,
                                height=body_height - visualizer_height - gap)

    def place_column(self, x, y, column_height, minimum, panels):
        """Stack panels from top to bottom."""
        gap = scaled(10)

        def space_left():
            fixed_heights = sum(height for _, height in panels if height)
            return column_height - fixed_heights - gap * (len(panels) - 1)

        if space_left() < minimum:
            hidden_panel, _ = panels.pop()
            hidden_panel.place_forget()
        remaining = max(space_left(), 1)
        for panel, height in panels:
            height = height or remaining
            panel.place(x=x, y=y, width=scaled(272), height=height)
            y += height + gap

    # --- drawing the panels ---

    def draw_backdrop(self, event):
        """Draw the faint honeycomb behind the panels."""
        self.backdrop.delete("all")
        draw_hexagons(self.backdrop, event.width, event.height, scaled(20), GRID_LINE)

    def draw_top_bar(self, panel):
        """Title, system indicators, clock and date."""
        middle, left, right = panel.panel_height / 2, scaled(24), panel.panel_width - scaled(22)
        for offset in (2, 1):                  # copies around the title look like a glow
            glow_colour = mix_colours(PANEL_COLOUR, CYAN, 0.32 / offset)
            for move_x, move_y in ((-offset, 0), (offset, 0), (0, -offset), (0, offset)):
                panel.write(left + move_x, middle + move_y, "J.A.R.V.I.S", glow_colour, 30,
                            style="bold")
        title = panel.write(left, middle, "J.A.R.V.I.S", BRIGHT, 30, style="bold")
        title_end = panel.bbox(title)[2] + scaled(18)
        for x in (title_end, panel.panel_width - scaled(218)):
            panel.create_line(x, middle - scaled(15), x, middle + scaled(15), fill=BORDER,
                              tags="content")
        panel.write(title_end + scaled(16), middle - scaled(8), "HYBRID PERSONAL AI ASSISTANT",
                    TEXT_COLOUR, 12)
        panel.write(title_end + scaled(16), middle + scaled(9), "AI runs entirely on this computer",
                    MUTED, 11)

        status = self.ollama_status
        ai_text, ai_colour = "CONNECTED", TEAL
        if "online" not in status:
            ai_text, ai_colour = "CONNECTING", AMBER
        elif not status["online"]:
            ai_text, ai_colour = "OFFLINE", RED
        elif not status["ready"]:
            ai_text, ai_colour = "MODEL MISSING", AMBER
        for distance, label, value, colour in ((500, "SYSTEM", "ONLINE", TEAL),
                                               (375, "LOCAL AI", ai_text, ai_colour)):
            x = panel.panel_width - scaled(distance)
            for size, fill in ((scaled(7), mix_colours(PANEL_COLOUR, colour, 0.25)),
                               (scaled(4), colour)):
                panel.create_oval(x - size, middle - size, x + size, middle + size,
                                  fill=fill, outline="", tags="content")
            panel.write(x + scaled(16), middle - scaled(8), label, MUTED, 11)
            panel.write(x + scaled(16), middle + scaled(8), value, colour, 13, style="bold")

        panel.write(right, middle - scaled(8), "", BRIGHT, 22, "e", tags=("content", "clock"))
        panel.write(right, middle + scaled(14), "", MUTED, 11, "e", tags=("content", "date"))
        self.show_clock()

    def show_clock(self):
        """Write the current time and date in the top bar."""
        now = datetime.now()
        self.top_bar.itemconfigure("clock", text=now.strftime("%H:%M:%S"))
        self.top_bar.itemconfigure("date", text=f"{now:%A}, {now.day} {now:%B %Y}".upper())

    def draw_resources(self, panel):
        """CPU, RAM and GPU as round dials, graphics memory and disk as bars."""
        reading = self.hardware or {}
        missing = "…" if self.hardware is None else "N/A"
        panel.write(panel.panel_width - scaled(48), scaled(18), reading.get("gpu_name", ""),
                    MUTED, 11, "e")

        def describe(name, text_pattern):
            """Fill the pattern with the readings, if this part could be read."""
            return text_pattern.format(**reading) if f"{name}_percent" in reading else missing

        temperature = "{gpu_temperature:.0f}°C" if "gpu_temperature" in reading else ""
        dials = (("CPU", "cpu", ""), ("RAM", "ram", "{ram_used_gb:.1f} / {ram_total_gb:.0f} GB"),
                 ("GPU", "gpu", temperature))
        column = (panel.panel_width - scaled(20)) / len(dials)
        for index, (label, name, details) in enumerate(dials):
            x = scaled(10) + column * (index + 0.5)
            self.draw_dial(panel, x, scaled(HEADER_HEIGHT + 40), scaled(32),
                           describe(name, "{%s_percent:.0f}%%" % name),
                           reading.get(f"{name}_percent", 0))
            panel.write(x, scaled(HEADER_HEIGHT + 72), label, TEXT_COLOUR, 12, "center")
            details = describe(name, details) if f"{name}_percent" in reading else ""
            panel.write(x, scaled(HEADER_HEIGHT + 87), details, MUTED, 11, "center")

        for y, label, name, text_pattern in (
                (109, "VRAM", "vram", "{vram_used_gb:.1f} / {vram_total_gb:.0f} GB"),
                (143, "DISK", "disk", "{disk_free_gb:.0f} GB free")):
            y = scaled(HEADER_HEIGHT + y)
            panel.write_row(y, label, describe(name, text_pattern))
            self.draw_bar(panel, y + scaled(13), reading.get(f"{name}_percent", 0))

    def draw_dial(self, panel, x, y, radius, text, percent):
        """Round dial with a gap at the bottom, amber from 75% and red from 92%."""
        colour = RED if percent >= 92 else AMBER if percent >= 75 else CYAN

        def draw_ring(size, start, length, width, ring_colour):
            panel.create_arc(x - size, y - size, x + size, y + size, style="arc", start=start,
                             extent=length, width=width, outline=ring_colour, tags="content")

        full_length = -270                     # negative means clockwise
        lit_length = full_length * min(percent, 100) / 100
        draw_ring(radius, 225, full_length, scaled(5), UNLIT)
        if percent > 0:
            glow_colour = mix_colours(PANEL_COLOUR, colour, 0.3)
            draw_ring(radius, 225, lit_length, scaled(5) + 3, glow_colour)
            draw_ring(radius, 225, lit_length, scaled(5), colour)
        draw_ring(radius - scaled(7), 225, full_length, 1, mix_colours(PANEL_COLOUR, CYAN, 0.35))
        panel.write(x, y, text, BRIGHT, 15, "center", style="bold")

    def draw_bar(self, panel, y, percent):
        """Bar of small blocks, which turns amber at 75% and red at 92%."""
        block_count = 30
        lit_blocks = round(min(percent, 100) / 100 * block_count)
        end_colour = RED if percent >= 92 else AMBER if percent >= 75 else CYAN
        block_width = (panel.panel_width - scaled(28)) / block_count
        for number in range(block_count):
            x = scaled(14) + number * block_width
            colour = UNLIT
            if number < lit_blocks:
                colour = mix_colours(BLUE, end_colour, number / block_count)
            panel.create_rectangle(x, y, x + block_width - 2, y + scaled(5), fill=colour,
                                   outline="", tags="content")

    def draw_model(self, panel):
        """Which model is used, and where it runs."""
        status = self.ollama_status
        engine, running_on = f"Ollama {status.get('version')}", "-"
        if "online" not in status:
            engine, state, colour, running_on = "Checking…", "…", MUTED, "…"
        elif not status["online"]:
            engine, state, colour = "Ollama offline", "UNAVAILABLE", RED
        elif not status["ready"]:
            state, colour = "NOT INSTALLED", RED
        elif not status["loaded"]:
            state, colour = "ON DISK", AMBER
        else:
            state, colour, running_on = "LOADED", TEAL, "CPU"
            if status["gpu_share"] > 0.99:
                running_on = f"GPU  {status['gpu_memory_gb']:.1f} GB"
            elif status["gpu_share"]:
                running_on = f"{status['gpu_share']:.0%} GPU"
        panel.write_rows([("MODEL", MODEL, CYAN), ("ENGINE", engine, TEXT_COLOUR),
                          ("STATUS", state, colour), ("RUNNING ON", running_on, TEXT_COLOUR)])

    def draw_storage(self, panel):
        """How much is stored, and whether saving works."""
        state = self.assistant.storage_state()
        colour = {"READY": TEXT_COLOUR, "SAVED": TEAL, "SAVE FAILED": RED}[state]
        panel.write_rows([("PERSONAL NOTES", len(self.assistant.notes), TEXT_COLOUR),
                          ("CHAT MESSAGES", len(self.assistant.messages), TEXT_COLOUR),
                          ("STORAGE", state, colour)])

    def draw_activity(self, panel):
        """Graph of the GPU load, or of the CPU load without an NVIDIA GPU."""
        left, right = scaled(14), panel.panel_width - scaled(14)
        top, bottom = scaled(HEADER_HEIGHT + 24), panel.panel_height - scaled(16)
        if bottom - top < scaled(16):
            return
        panel.write(left, scaled(HEADER_HEIGHT + 11), f"{self.load_source} load, last 2 minutes",
                    MUTED, 11)
        for number in range(5):
            y = top + (bottom - top) * number / 4
            panel.create_line(left, y, right, y, fill=UNLIT, tags="content")
        if len(self.load_history) < 2:
            return
        step = (right - left) / (self.load_history.maxlen - 1)
        start = right - step * (len(self.load_history) - 1)
        points = []
        for index, percent in enumerate(self.load_history):
            points += [start + index * step, bottom - (bottom - top) * min(percent, 100) / 100]
        panel.create_polygon([start, bottom] + points + [right, bottom], outline="",
                             fill=mix_colours(PANEL_COLOUR, BLUE, 0.25), tags="content")
        panel.create_line(points, fill=CYAN, width=2, tags="content")
        x, y = points[-2:]
        panel.create_oval(x - 3, y - 3, x + 3, y + 3, fill=BRIGHT, outline="", tags="content")

    def draw_recent(self, panel):
        """The last three things the user asked, newest first."""
        questions = [message for message in self.assistant.messages if message["role"] == "user"]
        if not questions:
            panel.write(scaled(14), scaled(HEADER_HEIGHT + 14), "Nothing yet in this conversation.",
                        MUTED, 13, use="body")
        font = tkfont.Font(font=make_font("body", 13))
        for index, message in enumerate(reversed(questions[-3:])):
            y = scaled(HEADER_HEIGHT + 14 + index * 23)
            panel.write(scaled(14), y, short_time(message["timestamp"]), CYAN, 12)
            text = shorten_text(message["content"], font, panel.panel_width - scaled(70))
            panel.write(scaled(56), y, text, TEXT_COLOUR, 13, use="body")

    def draw_capabilities(self, panel):
        """What works now."""
        active, missing, offline = ("ACTIVE", TEAL), ("NOT INSTALLED", MUTED), ("OFFLINE", RED)
        rows = (("Local AI conversation", active if self.ollama_status["ready"] else offline),
                ("Personal memory", active),
                ("Commands and calculator", active),
                ("Voice input", active if voice.is_installed() else missing),
                ("Spoken replies", active if self.voice_on else ("OFF", MUTED)))
        for index, (label, (state, colour)) in enumerate(rows):
            y = scaled(HEADER_HEIGHT + 13 + index * 20)
            panel.write(scaled(14), y, label, TEXT_COLOUR, 13, use="body")
            panel.write(panel.panel_width - scaled(14), y, state, colour, 11, "e")

    def place_notes(self, panel):
        """Fit the list of notes inside its panel."""
        panel.place_inside(self.notes_item, scaled(14), scaled(HEADER_HEIGHT + 6),
                           panel.panel_width - scaled(26),
                           panel.panel_height - scaled(HEADER_HEIGHT + 18))

    def place_quick_commands(self, panel):
        """Put the quick command buttons in two columns."""
        gap = scaled(8)
        width = (panel.panel_width - scaled(28) - gap) / 2
        for index, item in enumerate(self.quick_items):
            row, column = divmod(index, 2)
            panel.place_inside(item, scaled(14) + column * (width + gap),
                               scaled(HEADER_HEIGHT + 6) + row * scaled(34), width, scaled(28))

    def draw_input_bar(self, panel):
        """Place the text box and buttons, and write the hint below them."""
        margin, gap = scaled(16), scaled(10)
        widths = [scaled(92), scaled(92), 0, scaled(112), scaled(112)]
        widths[2] = max(panel.panel_width - 2 * margin - sum(widths) - 4 * gap, scaled(100))
        x = margin
        for item, width in zip(self.input_items, widths):
            panel.place_inside(item, x, scaled(13), width, scaled(54))
            x += width + gap
        panel.write(margin + 2 * (widths[0] + gap), scaled(13) + scaled(54) + scaled(13), self.hint,
                    self.hint_colour, 12)

    # --- updating the window ---

    def refresh_information(self):
        """Update the panels about messages and notes."""
        self.storage_panel.redraw()
        self.recent_panel.redraw()
        notes, notes_text = self.assistant.notes, self.notes_text
        notes_text.configure(state="normal")
        notes_text.delete("1.0", "end")
        if not notes:
            notes_text.insert("end", "No notes yet.\nType /remember followed by something you "
                                     "want me to know.", "empty")
        for number, note in enumerate(notes, start=1):
            line_end = "\n" if number < len(notes) else ""
            notes_text.insert("end", f"{number}\t", ("number", "note"))
            notes_text.insert("end", note["text"] + line_end, "note")
        notes_text.configure(state="disabled")
        notes_text.see("end")

    def show_hint(self, text=NORMAL_HINT, colour=MUTED, seconds=6):
        """Show a message under the text box for a while, then the normal hint again."""
        self.hint, self.hint_colour = text, colour
        self.input_bar.redraw()
        self.stop_timer("hint")
        if text != self.NORMAL_HINT:
            self.start_timer("hint", seconds * 1000, self.show_hint)

    def show_saved_conversation(self):
        """Show the messages from last time, or a greeting."""
        messages = self.assistant.messages
        shown_messages = messages[-MESSAGES_SHOWN_AT_START:]
        for message in shown_messages:
            self.conversation.add_message(message["role"], message["content"], message["timestamp"],
                                          with_links=message.get("kind") == "command")
        if len(shown_messages) < len(messages):
            self.conversation.add_message("notice", f"Showing the latest {len(shown_messages)} of "
                                                    f"{len(messages)} saved messages.")
        if not messages:
            self.greet()
        for file in (self.assistant.message_file, self.assistant.note_file,
                     self.assistant.setting_file, self.assistant.task_file):
            if file.warning:
                self.conversation.add_message("notice", file.warning)

    def greet(self):
        """Say hello. The greeting is not saved."""
        self.conversation.add_message(
            "assistant", f"Good {part_of_day()}, {self.assistant.title()}. I am JARVIS, your "
                         "personal AI assistant. "
                         "Our conversation stays on this computer. Only weather, news, "
                         "Wikipedia and browser requests use the internet.\n"
                         "Ask me a question, or type /help to see my commands.",
            current_timestamp())

    # --- timers ---

    def start_timer(self, name, milliseconds, function):
        """Run a function later. Replaces an earlier timer with the same name."""
        self.stop_timer(name)
        self.timers[name] = self.root.after(milliseconds, function)

    def stop_timer(self, name):
        """Cancel a timer, if it exists."""
        if name in self.timers:
            self.root.after_cancel(self.timers.pop(name))

    def animate(self):
        """Draw the next frame. A minimised window only checks now and then."""
        minimised = self.root.state() == "iconic"
        delay = 400 if minimised else self.visualizer.animate()
        self.start_timer("animate", delay, self.animate)

    def update_clock(self):
        """Update the clock and the session time at the start of every second."""
        self.show_clock()
        minutes, seconds = divmod(int(time.monotonic() - self.start_time), 60)
        hours, minutes = divmod(minutes, 60)
        self.visualizer.set_readout("SESSION", f"{hours:02}:{minutes:02}:{seconds:02}")
        if not self.busy and not self.listening:
            self.announce_timers()
        self.start_timer("clock", 1000 - datetime.now().microsecond // 1000, self.update_clock)

    def announce_timers(self):
        """Show and say which timers have finished."""
        messages = self.assistant.timers.take_finished(self.assistant.title())
        if messages:
            text = "\n".join(messages)
            self.save_message("assistant", text, "command")
            self.root.bell()
            self.start_speaking(text, is_command=True)
            self.visualizer.set_state("RESPONDING")
            self.visualizer.energize()
            self.start_timer("standby", 1200, self.go_to_standby)

    # --- starting up ---

    def show_boot_screen(self):
        """Cover the window with a start-up screen. A click or key skips it."""
        self.boot_screen = tk.Canvas(self.root, bg=BACKGROUND, highlightthickness=0)
        self.boot_screen.place(relwidth=1, relheight=1)
        self.boot_start = time.monotonic()
        for event_name in ("<Button-1>", "<Key>"):
            self.boot_screen.bind(event_name, lambda event: self.finish_boot())
        self.boot_screen.focus_set()
        self.update_boot_screen()

    def update_boot_screen(self):
        """Draw the next frame. Every line shows a real check, not only decoration."""
        seconds = time.monotonic() - self.boot_start
        ai_was_checked = "online" in self.ollama_status
        assistant = self.assistant
        checks = (
            ("PERSONAL MEMORY",
             f"{len(assistant.notes)} NOTES, {len(assistant.messages)} MESSAGES"),
            ("SYSTEM SENSORS", "ONLINE" if self.hardware else ""),
            ("LOCAL AI", "" if not ai_was_checked else
             "CONNECTED" if self.ollama_status["ready"] else "OFFLINE"),
            ("VOICE", "ON" if self.voice_on else "OFF"))
        all_known = all(result for _, result in checks)
        if seconds > (2.6 if all_known else 6):
            self.finish_boot()
            return

        canvas = self.boot_screen
        canvas.delete("all")
        center_x, center_y = canvas.winfo_width() / 2, canvas.winfo_height() * 0.38
        rings = ((150, 3, 80, 90), (132, 7, 50, -140), (112, 2, 120, 200))
        draw_hexagons(canvas, canvas.winfo_width(), canvas.winfo_height(), scaled(40), GRID_LINE)
        growth = min(1, 0.4 + seconds)
        for number in range(60):               # marks around the rings, switched on one by one
            angle = math.radians(number * 6 - 90)
            across, down = math.cos(angle) * growth, math.sin(angle) * growth
            canvas.create_line(center_x + across * scaled(166), center_y + down * scaled(166),
                               center_x + across * scaled(176), center_y + down * scaled(176),
                               width=2, fill=CYAN if number < seconds * 30 else UNLIT)
        for size, width, length, speed in rings:
            radius = scaled(size) * growth
            for arc in range(3):
                canvas.create_arc(center_x - radius, center_y - radius,
                                  center_x + radius, center_y + radius, style="arc",
                                  start=seconds * speed + arc * 120, extent=length,
                                  width=scaled(width), outline=mix_colours(BLUE, CYAN, size / 150))
        canvas.create_text(center_x, center_y, text="J.A.R.V.I.S", fill=BRIGHT,
                           font=make_font("title", 30, "bold"))
        for index, (name, result) in enumerate(checks):
            if seconds < 0.4 + index * 0.35:
                break
            y = center_y + scaled(205 + index * 28)
            canvas.create_text(center_x - scaled(170), y, text=name, fill=MUTED, anchor="w",
                               font=make_font("title", 14))
            colour = RED if result == "OFFLINE" else TEAL if result else AMBER
            canvas.create_text(center_x + scaled(170), y, text=result or "CHECKING", fill=colour,
                               anchor="e", font=make_font("title", 14, "bold"))
        self.start_timer("boot", 33, self.update_boot_screen)

    def finish_boot(self):
        """Remove the start-up screen and say hello."""
        self.stop_timer("boot")
        self.boot_screen.destroy()
        self.entry.focus_set()
        state = "All systems are online." if self.ollama_status["ready"] \
            else "The local AI is not available yet."
        greeting = f"Good {part_of_day()}, {self.assistant.title()}. {state}"
        self.show_hint(greeting, CYAN)
        self.start_speaking(greeting, is_command=False)
        self.go_to_standby()

    # --- the text box ---

    def get_input(self):
        """The text in the text box."""
        return self.entry.get("1.0", "end-1c").strip()

    def set_input(self, text):
        """Replace the text in the text box."""
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", text)
        self.update_placeholder()
        self.entry.focus_set()

    def update_placeholder(self):
        """Show the grey example text only while the box is empty."""
        if self.entry.get("1.0", "end-1c"):
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=2, y=0)

    def on_enter_key(self, event):
        """Enter sends the message, and Shift+Enter starts a new line."""
        shift_pressed = event.state & 1
        if shift_pressed:
            return None                        # let Tkinter add the new line
        self.on_submit()
        return "break"                         # "break" stops Tkinter's own action

    def on_tab_key(self, event):
        """Tab moves to the SEND button instead of typing a tab."""
        self.send_button.focus_set()
        return "break"

    def on_entry_change(self, event):
        """Update the placeholder, and show the listening animation while typing."""
        if not self.entry.edit_modified():
            return
        self.entry.edit_modified(False)        # otherwise the next change is not reported
        self.update_placeholder()
        if self.get_input() and not self.busy and not self.listening:
            self.visualizer.set_state("RECEIVING INPUT")
            self.visualizer.energize(0.8)
            self.start_timer("standby", 1200, self.go_to_standby)

    # --- user actions ---

    def on_submit(self):
        """Check the text in the text box and send it."""
        text = self.get_input()
        if self.busy:
            self.show_hint("Still working on the last request. Press STOP to cancel it.", AMBER)
        elif len(text) > MAX_INPUT_CHARACTERS:
            self.show_hint(f"That message is too long ({len(text)} of {MAX_INPUT_CHARACTERS} "
                           "characters).", AMBER)
        elif not self.assistant.find_command(text) \
                and estimate_tokens(text) > self.assistant.tokens_for_chat(text):
            self.show_hint("That message is too long for the AI model. Please shorten it or "
                           "split it into parts.", AMBER)
        elif text:
            self.set_input("")
            self.submit(text)

    def submit(self, text):
        """Answer one request, whether it was typed, clicked or spoken."""
        self.stop_listening()
        self.stop_timer("standby")
        self.stop_speaking()
        command = self.assistant.find_command(text)
        self.save_message("user", text, "command" if command else "chat")
        if command is None or self.assistant.is_slow(command):
            self.start_reply(text, command)
            return
        reply = self.assistant.run_command(command)
        self.save_message("assistant", reply, "command")
        self.start_speaking(reply, is_command=True)
        self.visualizer.set_state("RESPONDING")
        self.visualizer.energize()
        self.start_timer("standby", 1200, self.go_to_standby)

    def save_message(self, role, content, kind="chat", show=True):
        """Save a message, and normally also show it. If saving fails, the chat continues."""
        try:
            self.assistant.add_message(role, content, kind)
        except JarvisError as error:
            self.show_hint(str(error), RED, 10)
        self.refresh_information()
        if show:
            self.conversation.add_message(role, content, current_timestamp())

    def on_send_button(self):
        """The same button sends a message or stops the reply."""
        if self.busy:
            self.stop_reply()
        else:
            self.on_submit()

    def on_quick_command(self, command):
        """Run a command, or prepare it in the text box if it needs more text."""
        if command.endswith(" "):
            self.set_input(command)
        elif self.busy:
            self.on_submit()                   # shows the "still working" hint
        else:
            self.submit(command)

    def on_microphone(self):
        """Start to listen. A second press ends the sentence straight away."""
        if self.listening:
            self.listener.stop()
        elif self.busy:
            self.show_hint("Still working on the last request. Press STOP to cancel it.", AMBER)
        else:
            self.stop_speaking()               # otherwise JARVIS would hear its own voice
            self.stop_timer("standby")
            self.listening = True
            self.update_microphone_button()
            self.show_hint("Starting the microphone. Please wait a moment.", CYAN, 60)
            self.listener.start()

    def on_clear(self):
        """Delete the conversation after asking for confirmation."""
        if self.busy:
            self.show_hint("Wait for the reply, or press STOP, before clearing.", AMBER)
            return
        if not ask_confirmation(self.root, "Clear conversation", "Delete the saved conversation?\n"
                                "Your personal notes will be kept.", "CLEAR"):
            return
        try:
            self.assistant.clear_messages()
            self.stop_speaking()
        except JarvisError as error:
            self.show_hint(str(error), RED, 10)
            self.storage_panel.redraw()
            return
        self.conversation.remove("1.0")
        self.greet()
        self.refresh_information()
        self.show_hint("Conversation cleared. Personal notes were kept.", TEAL)
        self.entry.focus_set()

    def go_to_standby(self):
        """Return the visualizer to its resting state, or keep it moving during speech."""
        if self.listening:
            return
        if self.speaking:
            self.visualizer.set_state("RESPONDING")
            self.visualizer.energize(0.7)
            self.start_timer("standby", 300, self.go_to_standby)
            return
        self.visualizer.set_state("STANDBY")

    # --- voice input ---

    def update_microphone_button(self):
        """Show what the microphone button does now."""
        if self.listening:
            self.microphone_button.change(text="LISTENING", caption="press to finish", colour=TEAL)
        elif voice.is_installed():
            self.microphone_button.change(text="MIC", caption="press to talk", colour=CYAN)
        else:
            self.microphone_button.change(text="MIC", caption="not installed", colour=MUTED)

    def stop_listening(self):
        """Switch the microphone off, and ignore what it still sends."""
        if self.listening:
            self.listener.cancel()
            self.listening = False
            self.update_microphone_button()
            self.show_hint()

    def on_voice_ready(self):
        """The microphone works, so the user can speak now."""
        self.visualizer.set_state("RECEIVING INPUT")
        self.show_hint("Listening. Please speak now.", TEAL, 60)

    def on_voice_partial(self, words):
        """Show the end of the words heard so far."""
        self.show_hint("Heard so far:  " + words[-90:], TEAL, 60)

    def on_voice_text(self, text):
        """Answer the recognised speech in the same way as typed text."""
        self.stop_listening()
        if text:
            self.submit(text)
        else:
            self.show_hint("I did not hear any words. Press MIC and try again.", AMBER)
            self.go_to_standby()

    def on_voice_error(self, message):
        """Explain why the microphone does not work."""
        self.stop_listening()
        self.show_hint(message, AMBER, 12)
        self.go_to_standby()

    # --- spoken replies ---

    def on_voice_button(self):
        """While JARVIS speaks: silence. Otherwise: turn spoken replies on or off."""
        if self.speaking:
            self.stop_speaking()
            return
        self.voice_on = not self.voice_on
        self.update_voice_button()
        self.capability_panel.redraw()

    def update_voice_button(self):
        """Show what the voice button does now."""
        if self.speaking:
            self.voice_button.change(text="SILENCE", caption="speaking", colour=AMBER)
        elif self.voice_on:
            self.voice_button.change(text="VOICE", caption="on", colour=CYAN)
        else:
            self.voice_button.change(text="VOICE", caption="off", colour=MUTED)

    def start_speaking(self, reply, is_command):
        """Read a complete reply aloud, if the voice is on and nobody is speaking to JARVIS."""
        if self.listening:
            return
        text = voice.text_to_speak(reply, is_command)
        if self.voice_on and text:
            self.speaking = True
            self.update_voice_button()
            self.speaker.speak(text, lambda number, worked: self.assistant.events.put(
                ("speech_done", (number, worked), None)))

    def stop_speaking(self):
        """Be silent now."""
        self.speaker.stop()
        self.speaking = False
        self.update_voice_button()

    def on_speech_done(self, result):
        """The voice has finished, or could not speak."""
        number, worked = result
        if number != self.speaker.number:
            return                             # a newer reply is already being spoken
        self.speaking = False
        self.update_voice_button()
        if not worked:
            self.show_hint("Windows could not speak the reply. Check the speakers, or turn "
                           "VOICE off.", AMBER)

    # --- AI replies ---

    def start_reply(self, question, command=None):
        """Ask the model or run a slow command, and switch the window to its busy state."""
        self.busy = True
        self.reply_kind = "command" if command else "chat"
        self.received_text = self.waiting_text = ""
        self.statistics = None
        self.thinking_step = 0
        self.send_button.change(text="STOP", colour=AMBER)
        self.clear_button.change(enabled=False)
        self.visualizer.set_state("PROCESSING")
        if command and command.lower().startswith("/screenshot"):
            self.window_is_hidden = True       # end_reply() brings the window back
            self.root.iconify()
        self.show_thinking()
        self.assistant.request_reply(question, command)

    def show_thinking(self):
        """Animate the thinking indicator until the first word arrives."""
        self.conversation.show_thinking(self.thinking_step)
        self.thinking_step += 1
        self.start_timer("thinking", 260, self.show_thinking)

    def on_reply_piece(self, piece):
        """A piece of the reply has arrived. It is drawn by show_waiting_text()."""
        if not self.received_text:
            piece = piece.lstrip()
            if not piece:
                return
            self.stop_timer("thinking")
            self.conversation.remove("reply")            # the thinking indicator
            self.visualizer.set_state("RESPONDING")
        self.received_text += piece
        self.waiting_text += piece

    def show_waiting_text(self):
        """Draw received text at a smooth pace, and finish once all is drawn."""
        if self.waiting_text:
            count = max(3, len(self.waiting_text) // 10)
            self.conversation.append_to_reply(self.waiting_text[:count])
            self.waiting_text = self.waiting_text[count:]
            self.visualizer.energize(0.55 + 0.45 * math.sin(time.perf_counter() * 9) ** 2)
        elif self.statistics is not None:      # it is empty for slow commands
            if "first_word_seconds" in self.statistics:
                self.visualizer.set_readout("TIME TO FIRST WORD",
                                            f"{self.statistics['first_word_seconds']:.2f} s")
            if self.statistics.get("tokens_per_second"):
                self.visualizer.set_readout("SPEED",
                                            f"{self.statistics['tokens_per_second']:.0f} tokens/s")
            self.conversation.finish_reply(self.received_text.strip(),
                                           with_links=self.reply_kind == "command")
            if self.statistics.get("cut_short"):
                self.conversation.add_message(
                    "notice", "This answer reached the length limit and is not complete. "
                              "Type 'continue' to ask for the rest.")
            self.end_reply()

    def on_reply_done(self, statistics):
        """The model has finished. Save the reply before the last text is drawn."""
        reply = self.received_text.strip()
        if not reply:
            self.on_reply_error("The model returned an empty answer. Please try rephrasing.")
            return
        self.save_message("assistant", reply, self.reply_kind, show=False)
        self.statistics = statistics
        self.start_speaking(reply, is_command=self.reply_kind == "command")

    def on_reply_error(self, message):
        """Show what went wrong, and make it easy to try again."""
        self.keep_partial_reply()
        self.conversation.add_message("notice", message, current_timestamp())
        if not self.get_input() and not self.received_text:
            questions = [entry for entry in self.assistant.messages if entry["role"] == "user"]
            self.set_input(questions[-1]["content"] if questions else "")
        self.end_reply()
        self.go_to_standby()

    def stop_reply(self):
        """STOP button: cancel the reply but keep the text that already arrived."""
        self.stop_speaking()
        self.assistant.cancel_request()
        self.keep_partial_reply()
        self.show_hint("Stopped.", AMBER, 3)
        self.end_reply()

    def keep_partial_reply(self):
        """Save and format the text received so far, if there is any."""
        self.stop_timer("thinking")
        reply = self.received_text.strip()
        if not reply:
            self.conversation.remove("reply linestart -1 line")      # the reply and its header
            return
        if self.statistics is None:            # a complete reply was already saved
            self.save_message("assistant", reply, self.reply_kind, show=False)
        self.conversation.finish_reply(reply, with_links=self.reply_kind == "command")

    def end_reply(self):
        """Return the window to normal."""
        self.assistant.cancel_request()
        self.busy = False
        self.waiting_text = ""
        self.statistics = None
        if self.window_is_hidden:
            self.window_is_hidden = False
            self.root.deiconify()
        self.send_button.change(text="SEND", colour=CYAN)
        self.clear_button.change(enabled=True)
        self.start_timer("standby", 700, self.go_to_standby)

    # --- results from background threads ---

    def process_events(self):
        """Handle everything in the queue. Runs in the main thread, 30 times per second."""
        self.start_timer("events", 33, self.process_events)
        handlers = {
            "reply_piece": self.on_reply_piece,
            "reply_done": self.on_reply_done,
            "reply_error": self.on_reply_error,
            "hardware": self.on_hardware_reading,
            "ollama": self.on_ollama_status,
            "speech_done": self.on_speech_done,
            "video": self.on_video,
            "video_started": lambda window: window.follow(),
            "video_closed": self.on_video_closed,
        }
        while not self.assistant.events.empty():
            name, data, request_number = self.assistant.events.get_nowait()
            if name.startswith("reply_"):
                is_current = request_number == self.assistant.request_number
                if not self.assistant.cancel_event or not is_current:
                    continue                   # late result of a cancelled request
            if name.startswith("voice_"):
                self.on_voice_event(name, *data)
                continue
            handlers[name](data)
        if self.busy:
            self.show_waiting_text()

    def on_video(self, request):
        """Play a file, or do something with the video window."""
        if request == "stop":
            if self.video_window:
                self.video_window.close()
        elif request in ("fullscreen", "window"):
            if self.video_window:
                self.video_window.set_fullscreen(request == "fullscreen")
        elif self.video_window and self.video_window.is_closing:
            # VLC is still stopping the last video. Try again in a moment.
            self.start_timer("next_video", 100, lambda: self.on_video(request))
        else:
            if not self.video_window:
                self.video_window = VideoWindow(self)
            self.video_window.play(request)

    def show_notice(self, message):
        """Show a notice, but not in the middle of a reply that is still being drawn."""
        if self.busy:
            self.start_timer("notice", 200, lambda: self.show_notice(message))
        else:
            self.conversation.add_message("notice", message, current_timestamp())

    def on_video_closed(self, window):
        """VLC has stopped, so its window can be removed safely."""
        window.destroy()
        if window is self.video_window:
            self.video_window = None

    def on_hardware_reading(self, reading):
        """Show new hardware values."""
        self.hardware = self.assistant.hardware = reading
        self.visualizer.set_loads(reading)
        self.resource_panel.redraw()
        source = "GPU" if "gpu_percent" in reading else "CPU"
        percent = reading.get("gpu_percent", reading.get("cpu_percent"))
        if percent is None:
            return
        if source != self.load_source:         # never mix GPU and CPU in one graph
            self.load_history.clear()
            self.load_source = source
        self.load_history.append(percent)
        self.activity_panel.redraw()

    def on_ollama_status(self, status):
        """Show Ollama's status, and load the model when Ollama becomes available."""
        previous_status, self.ollama_status = self.ollama_status, status
        self.assistant.ai_is_ready = status["ready"]
        if status["ready"] and not previous_status["ready"]:
            run_in_background(load_model_early)
        if status != previous_status:
            for panel in (self.top_bar, self.model_panel, self.capability_panel):
                panel.redraw()

    def on_voice_event(self, name, number, data):
        """Handle a report from the microphone, unless listening was already cancelled."""
        if not self.listening or number != self.listener.number:
            return
        if name == "voice_ready":
            self.on_voice_ready()
        elif name == "voice_level":
            self.visualizer.energize(data)     # the bars follow the real sound
        elif name == "voice_partial":
            self.on_voice_partial(data)
        elif name == "voice_text":
            self.on_voice_text(data)
        elif name == "voice_error":
            self.on_voice_error(data)

    # --- errors and closing ---

    def report_error(self, error_type, error, trace):
        """Tkinter calls this when one of our functions fails unexpectedly."""
        traceback.print_exception(error_type, error, trace)
        self.show_hint(f"Internal error: {error}", RED, 10)

    def close(self):
        """Save a partly generated reply, stop background work and exit."""
        if self.assistant.closing.is_set():
            return
        if self.busy and self.received_text.strip() and self.statistics is None:
            self.save_message("assistant", self.received_text.strip(), self.reply_kind, show=False)
        self.speaker.stop()
        self.listener.cancel()
        self.assistant.cancel_request()
        self.assistant.closing.set()
        for name in list(self.timers):
            self.stop_timer(name)
        if self.video_window:
            self.video_window.finish()
        self.root.destroy()


class VideoWindow(tk.Toplevel):
    """The window with the video. VLC draws the picture inside self.screen."""

    KEYS = "Space: pause    ← →: 10 seconds    ↑ ↓: volume    F: full screen    M: microphone"

    def __init__(self, app):
        super().__init__(app.root, bg="black")
        self.app, self.player = app, app.assistant.player
        self.is_closing = False
        self.has_started = False               # False until the first picture or sound
        self.withdraw()
        width = min(scaled(960), int(self.winfo_screenwidth() * 0.9))
        height = min(scaled(600), int(self.winfo_screenheight() * 0.85))
        self.geometry(f"{width}x{height}+{(self.winfo_screenwidth() - width) // 2}"
                      f"+{(self.winfo_screenheight() - height) // 2}")
        self.minsize(scaled(560), scaled(340))
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.bar = tk.Frame(self, bg=PANEL_COLOUR, height=scaled(46))
        self.bar.pack(side="bottom", fill="x")
        self.bar.pack_propagate(False)
        self.screen = tk.Frame(self, bg="black")
        self.screen.pack(side="top", fill="both", expand=True)
        self.pause_button = self.add_button("PAUSE", self.toggle_pause)
        self.add_button("- 10 S", lambda: self.jump(-10))
        self.add_button("+ 10 S", lambda: self.jump(10))
        self.add_button("FULL SCREEN", self.toggle_fullscreen, 118)
        self.time_label = tk.Label(self.bar, bg=PANEL_COLOUR, fg=CYAN, font=make_font("title", 13))
        self.time_label.pack(side="right", padx=scaled(14))
        self.set_up_keys()
        use_dark_title_bar(self)

    def add_button(self, text, command, width=84):
        """Add a button to the bar below the video."""
        button = Button(self.bar, text, command)
        button.configure(width=scaled(width), height=scaled(28))
        button.unbind("<space>")               # the space bar always pauses here
        button.pack(side="left", padx=(scaled(10), 0), pady=scaled(9))
        return button

    def set_up_keys(self):
        """The same keys as in VLC, and M for the microphone."""
        actions = {
            "<space>": self.toggle_pause, "<Left>": lambda: self.jump(-10),
            "<Right>": lambda: self.jump(10), "<Up>": lambda: self.change_volume(5),
            "<Down>": lambda: self.change_volume(-5), "f": self.toggle_fullscreen,
            "<F11>": self.toggle_fullscreen, "<Escape>": lambda: self.set_fullscreen(False),
            "m": self.app.on_microphone}
        for key, action in actions.items():
            self.bind(key, lambda event, action=action: action())
        self.screen.bind("<Double-Button-1>", lambda event: self.toggle_fullscreen())

    def play(self, path):
        """Play a file in this window."""
        self.player.name = os.path.basename(path)
        self.title(f"J.A.R.V.I.S  |  {self.player.name}")
        self.app.stop_timer("video")           # follow() starts again with the new file
        self.has_started = False
        self.player.is_open = True
        self.deiconify()
        self.lift()
        self.focus_force()
        self.update_idletasks()                # the window must exist before VLC uses it
        self.app.show_hint(self.KEYS, CYAN, 12)
        threading.Thread(target=self.start, args=(path, self.screen.winfo_id()),
                         daemon=True).start()

    def start(self, path, window_id):
        """Background thread: start VLC, and then follow the video."""
        self.player.play(path, window_id)
        self.app.assistant.events.put(("video_started", self, None))

    def follow(self):
        """Update the time, the volume and the button, and notice the end of the video."""
        if self.is_closing:
            return
        state = self.player.state()
        position, length = self.player.times()
        self.has_started = self.has_started or position > 0
        if state in ("ended", "failed"):
            if not self.has_started:
                self.app.show_notice(
                    f"VLC could not play {self.player.name}. The file may be damaged.")
            self.close()
            return
        self.player.set_loudness(quietly=self.app.listening or self.app.speaking)
        button_text = "PLAY" if state == "paused" else "PAUSE"
        if self.pause_button.text != button_text:
            self.pause_button.change(text=button_text)
        length_text = f"  /  {video.describe_time(length)}" if length else ""
        self.time_label.configure(text=video.describe_time(position) + length_text)
        self.app.start_timer("video", 200, self.follow)

    def toggle_pause(self):
        """Pause, or continue."""
        self.player.pause(self.player.state() == "playing")

    def jump(self, seconds):
        """Go forward or back."""
        self.player.jump_to(self.player.times()[0] + seconds)

    def change_volume(self, difference):
        """Make the video louder or quieter. The volume of Windows stays the same."""
        self.player.volume = min(max(self.player.volume + difference, 0), 100)
        self.app.show_hint(f"Video volume {self.player.volume}", CYAN, 3)

    def toggle_fullscreen(self):
        """Switch between full screen and window."""
        self.set_fullscreen(not self.attributes("-fullscreen"))

    def set_fullscreen(self, wanted):
        """In full screen, only the picture is visible."""
        self.attributes("-fullscreen", wanted)
        if wanted:
            self.bar.pack_forget()
        else:
            self.bar.pack(side="bottom", fill="x", before=self.screen)

    def close(self):
        """Stop the video in a thread. on_video_closed() then removes the window."""
        if self.is_closing:
            return
        self.is_closing = True
        self.player.is_open = False
        self.app.stop_timer("video")
        self.withdraw()
        threading.Thread(target=self.stop, daemon=True).start()

    def stop(self):
        """Background thread: wait for VLC."""
        self.player.stop()
        self.app.assistant.events.put(("video_closed", self, None))

    def finish(self):
        """JARVIS closes: stop the video, but wait two seconds at most."""
        self.is_closing = True
        self.withdraw()
        stopping = threading.Thread(target=self.player.stop, daemon=True)
        stopping.start()
        end_time = time.monotonic() + 2
        while stopping.is_alive() and time.monotonic() < end_time:
            self.update()                      # VLC needs a working window to stop
            time.sleep(0.01)


# ===== 4. START ==============================================================

def is_only_copy():
    """Whether no other JARVIS uses this data folder. Two would overwrite each other.

    Uses a named Windows mutex. It belongs to this program until it ends, and
    Windows releases it even after a crash.
    """
    already_exists = 183                       # Windows error code
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError):
        return True                            # not Windows, so this cannot be checked
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    folder = os.path.normcase(str(DATA_FOLDER.resolve()))
    name = "Local\\JARVIS-" + hashlib.sha256(folder.encode("utf-8")).hexdigest()[:32]
    kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() != already_exists


def main():
    """Start JARVIS."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)     # sharp text on scaled displays
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    if not is_only_copy():
        root.withdraw()
        messagebox.showinfo("J.A.R.V.I.S", "JARVIS is already running.\n"
                            "Please use the window that is already open.")
        root.destroy()
        return
    app = JarvisApp(root, Assistant())
    root.mainloop()
    # Python can crash or hang if it ends while the speech recognition still works.
    # Everything is already saved here, so ending at once is safe if that takes too long.
    if not app.listener.has_ended(seconds=3) or app.assistant.player.player:
        os._exit(0)
