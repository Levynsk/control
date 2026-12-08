#!/usr/bin/env python3
"""
Control — gerenciador de cheat tables para jogos Steam (Linux/Proton).

Interface inspirada no CS2 Control: Tkinter, tema escuro, sidebar, cards
arredondados e barra de titulo propria.

- Detecta os jogos instalados lendo libraryfolders.vdf + appmanifest_*.acf
- Busca nome/capa/info na Steam (com cache local, funciona offline depois)
- Associa cada jogo a uma pasta em Cheat Tables/Games/<nome do jogo>
- Lista os .CT, permite adicionar/remover e abrir o jogo com a tabela carregada
"""

import ctypes
import difflib
import glob
import io
import json
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
import tkinter as tk
import urllib.request
from tkinter import filedialog, font as tkfont, messagebox
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageTk

from control_app.forum import save_table
from control_app.games import custom_game, custom_record
from control_app.ui.catalog import Catalog, choose_game

# ------------------------------------------------------------------ tema (igual CS2 Control)

from control_app.ui.theme import (ACCENT, ACCENT_DARK, FONT, GOOD, HOVER_DARK,
                                  PAGE_BG, PINK, PINK_DARK, TEXT, UI_BG,
                                  UI_BORDER, UI_CARD, UI_MUTED, UI_SIDE)

HOME = os.path.expanduser("~")
TABLES_ROOT = os.path.join(HOME, "Documentos", "Cheat Tables", "Games")
CE_SCRIPT = os.path.join(HOME, "Documentos", "Cheat Tables", "Scripts", "ce.sh")
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_DIR = os.path.join(APP_DIR, "icons")

CACHE = Path(os.environ.get("XDG_CACHE_HOME", os.path.join(HOME, ".cache"))) / "control"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", os.path.join(HOME, ".config"))) / "control"
COVER_DIR = CACHE / "covers"
INFO_DIR = CACHE / "info"
CONFIG_FILE = CONFIG_DIR / "control.json"
LOG_FILE = CACHE / "launch.log"
for d in (CACHE, COVER_DIR, INFO_DIR, CONFIG_DIR):
    d.mkdir(parents=True, exist_ok=True)

TOOL_WORDS = (
    "proton", "steam linux runtime", "steamworks common redistributables",
    "legacy steam runtime", "battleye runtime", "easyanticheat runtime",
)

STEAM_BASES = (
    os.path.join(HOME, ".steam", "steam"),
    os.path.join(HOME, ".steam", "debian-installation"),
    os.path.join(HOME, ".local", "share", "Steam"),
    os.path.join(HOME, "SteamLibrary"),
)


def log(*parts):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("[%H:%M:%S] ") + " ".join(str(p) for p in parts) + "\n")
    except OSError:
        pass


def normalize(s):
    return re.sub(r"[^a-z0-9]+", "", s.lower())


# ------------------------------------------------------------------ descoberta Steam

def find_steamapps(root, maxdepth=6):
    stack = [(root, 0)]
    while stack:
        path, depth = stack.pop()
        try:
            entries = list(os.scandir(path))
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            if entry.name == "steamapps":
                yield entry.path
            elif depth < maxdepth:
                stack.append((entry.path, depth + 1))


def discover_libraries():
    found = []
    bases = list(STEAM_BASES)
    if os.name == 'nt':
        import winreg
        for hive, key, value in ((winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam', 'SteamPath'),
                                 (winreg.HKEY_LOCAL_MACHINE, r'Software\WOW6432Node\Valve\Steam', 'InstallPath')):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    bases.append(winreg.QueryValueEx(handle, value)[0])
            except OSError:
                pass
        bases.append(os.path.join(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'), 'Steam'))
    for base in bases:
        if os.path.isdir(os.path.join(base, "steamapps")):
            found.append(os.path.realpath(base))
    for mount in ("/mnt", "/media", "/run/media"):
        if not os.path.isdir(mount):
            continue
        for steamapps in find_steamapps(mount, 5):
            found.append(os.path.realpath(os.path.dirname(steamapps)))
    seen = set()
    ordered = []
    extra = []
    for lib in found:
        if lib in seen:
            continue
        seen.add(lib)
        ordered.append(lib)
        vdf = os.path.join(lib, "steamapps", "libraryfolders.vdf")
        if os.path.isfile(vdf):
            try:
                text = open(vdf, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            for raw in re.findall(r'"path"\s+"([^"]+)"', text):
                p = os.path.realpath(raw.replace("\\", "/"))
                if os.path.isdir(os.path.join(p, "steamapps")) and p not in seen:
                    seen.add(p)
                    extra.append(p)
    return ordered + extra


def acf_field(text, field):
    m = re.search(r'"%s"\s+"([^"]+)"' % re.escape(field), text)
    return m.group(1) if m else ""


class Game:
    def __init__(self, appid, name, installdir, library):
        self.appid = appid
        self.name = name
        self.installdir = installdir
        self.library = library
        self.path = os.path.join(library, "steamapps", "common", installdir)
        self.prefix = os.path.join(library, "steamapps", "compatdata", appid)
        self.table_dir = None
        self.tables = []
        self.cover = None
        self.hero = None
        self.info = {}
        self.source = "steam"

    def short_desc(self, limit=110):
        text = re.sub(r"<[^>]+>", " ", self.info.get("short_description", ""))
        text = " ".join(text.split())
        return text[:limit] + ("…" if len(text) > limit else "")

    def genres(self):
        return ", ".join(g.get("description", "") for g in self.info.get("genres", [])[:2])


def load_games(store=None):
    games = {}
    for lib in discover_libraries():
        pattern = os.path.join(lib, "steamapps", "appmanifest_*.acf")
        for acf in sorted(glob.glob(pattern)):
            appid = os.path.basename(acf)[len("appmanifest_"):-len(".acf")]
            try:
                text = open(acf, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            name = acf_field(text, "name")
            installdir = acf_field(text, "installdir")
            low = name.lower()
            if not name or not installdir or any(w in low for w in TOOL_WORDS):
                continue
            if not os.path.isdir(os.path.join(lib, "steamapps", "common", installdir)):
                continue
            games[appid] = Game(appid, name, installdir, lib)
    if store:
        for appid, record in store.data.get('custom_games', {}).items():
            games[appid] = custom_game(Game, appid, record, CONFIG_DIR)
    return sorted(games.values(), key=lambda g: g.name.lower())


def list_tables(folder):
    if not folder or not os.path.isdir(folder):
        return []
    found = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git", "radar_assets")]
        for filename in filenames:
            if filename.lower().endswith(".ct"):
                found.append(os.path.join(dirpath, filename))
    root = os.path.normpath(folder)
    return sorted(found, key=lambda p: (os.path.dirname(p) != root, os.path.basename(p).lower()))


def all_tables(store, games):
    """Todas as .CT em Cheat Tables/Games, inclusive de jogos não instalados."""
    root = store.root()
    rows = []
    if not os.path.isdir(root):
        return rows
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in ("__pycache__", ".git", "radar_assets")]
        for filename in filenames:
            if not filename.lower().endswith(".ct"):
                continue
            path = os.path.join(dirpath, filename)
            directory = Path(dirpath).absolute()
            game = next((g for g in games if g.table_dir and
                         Path(g.table_dir).absolute() in (directory, *directory.parents)), None)
            label = game.name if game else os.path.relpath(dirpath, root).split(os.sep)[0]
            rows.append((game, label, path))
    return sorted(rows, key=lambda r: (r[1].lower(), r[2].lower()))


class Store:
    def __init__(self):
        self.data = {"tables_root": TABLES_ROOT, "folders": {}, "selected": {},
                     "delay": 20, "protons": {}, "exes": {}, "launch": {},
                     "art": {}, "hidden": [], "sidebar_width": 260}
        if CONFIG_FILE.is_file():
            try:
                self.data.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                pass

    def save(self):
        try:
            CONFIG_FILE.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def root(self):
        return self.data.get("tables_root") or TABLES_ROOT

    def folder(self, appid):
        return self.data.get("folders", {}).get(appid)

    def set_folder(self, appid, path):
        self.data.setdefault("folders", {})[appid] = path
        self.save()

    def selected(self, appid):
        return self.data.get("selected", {}).get(appid)

    def set_selected(self, appid, path):
        self.data.setdefault("selected", {})[appid] = path
        self.save()

    def delay(self):
        try:
            return max(0, int(self.data.get("delay", 20)))
        except (TypeError, ValueError):
            return 20

    def set_delay(self, value):
        self.data["delay"] = int(value)
        self.save()

    def set_root(self, path):
        self.data["tables_root"] = path
        self.save()

    def proton(self, appid):
        return self.data.get("protons", {}).get(appid, "")

    def set_proton(self, appid, path):
        self.data.setdefault("protons", {})[appid] = path
        self.save()

    def exe(self, appid):
        return self.data.get("exes", {}).get(appid, "")

    def set_exe(self, appid, path):
        self.data.setdefault("exes", {})[appid] = path
        self.save()

    def launch_opts(self, appid):
        opts = {"no_eac": True, "args": "", "windowed": False}
        opts.update(self.data.get("launch", {}).get(appid, {}))
        return opts

    def set_launch_opts(self, appid, opts):
        self.data.setdefault("launch", {})[appid] = opts
        self.save()

    def art(self, appid):
        return self.data.get("art", {}).get(appid, {})

    def set_art(self, appid, kind, path):
        self.data.setdefault("art", {}).setdefault(appid, {})[kind] = path
        self.save()

    def clear_art(self, appid):
        self.data.setdefault("art", {}).pop(appid, None)
        self.save()

    def clear_art_kind(self, appid, kind):
        art = self.data.setdefault("art", {}).get(appid, {})
        art.pop(kind, None)
        self.save()

    def hidden(self):
        return list(self.data.get("hidden", []))

    def set_hidden(self, appid, hidden):
        lst = self.data.setdefault("hidden", [])
        if hidden and appid not in lst:
            lst.append(appid)
        elif not hidden and appid in lst:
            lst.remove(appid)
        self.save()

    def sidebar_width(self):
        try:
            return max(180, min(440, int(self.data.get("sidebar_width", 260))))
        except (TypeError, ValueError):
            return 260

    def set_sidebar_width(self, width):
        self.data["sidebar_width"] = int(width)
        self.save()


FOLDER_ALIASES = {
    "730": "Counter-Strike Global Offensive",
    "1245620": "ELDEN RING",
    "1501750": "Lords of the Fallen",
}


def resolve_table_dir(game, store):
    manual = store.folder(game.appid)
    if manual and os.path.isdir(manual):
        return manual
    if game.source == "custom":
        return None
    root = store.root()
    if not os.path.isdir(root):
        return None
    try:
        names = [e.name for e in os.scandir(root) if e.is_dir()]
    except OSError:
        return None
    targets = [normalize(game.name)]
    if game.appid in FOLDER_ALIASES:
        targets.append(normalize(FOLDER_ALIASES[game.appid]))
    for name in names:
        if normalize(name) in targets:
            return os.path.join(root, name)
    # Correspondência aproximada (ex.: "Clair Obscure_ Expedition 33")
    best, score = None, 0.0
    for name in names:
        ratio = difflib.SequenceMatcher(None, targets[0], normalize(name)).ratio()
        if ratio > score:
            best, score = name, ratio
    if best and score >= 0.62:
        return os.path.join(root, best)
    return None


# ------------------------------------------------------------------ downloads

def cache_path(kind, appid, ext="jpg"):
    return CACHE / kind / f"{appid}.{ext}"


def ensure_cover(appid):
    path = cache_path("covers", appid)
    if path.is_file() and path.stat().st_size > 1000:
        return str(path)
    urls = (
        f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg",
        f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg",
    )
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Control/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = resp.read()
            Image.open(io.BytesIO(data)).verify()
            path.write_bytes(data)
            return str(path)
        except Exception:
            continue
    return None


def ensure_hero(appid):
    path = CACHE / "covers" / f"{appid}_hero.jpg"
    if path.is_file() and path.stat().st_size > 1000:
        return str(path)
    url = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_hero.jpg"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Control/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read()
        Image.open(__import__("io").BytesIO(data)).verify()
        path.write_bytes(data)
        return str(path)
    except Exception:
        return None


def ensure_info(appid):
    path = cache_path("info", appid, "json")
    if path.is_file():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if time.time() - cached.get("_ts", 0) < 7 * 86400:
                return cached.get("data", {})
        except (ValueError, OSError):
            pass
    url = ("https://store.steampowered.com/api/appdetails?appids=%s&cc=br&l=portuguese"
           % appid)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Control/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        entry = payload.get(str(appid), {})
        data = entry.get("data", {}) if entry.get("success") else {}
        path.write_text(json.dumps({"_ts": time.time(), "data": data}, ensure_ascii=False),
                        encoding="utf-8")
        return data
    except Exception:
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8")).get("data", {})
            except (ValueError, OSError):
                pass
        return {}


class Fetcher(threading.Thread):
    def __init__(self, games, out):
        super().__init__(daemon=True)
        self.games = games
        self.out = out

    def run(self):
        for game in self.games:
            try:
                cover = ensure_cover(game.appid)
                self.out.put(("cover", game.appid, cover))
                hero = ensure_hero(game.appid)
                self.out.put(("hero", game.appid, hero))
            except Exception as exc:
                log("erro imagem", game.appid, exc)
                self.out.put(("cover", game.appid, None))
        for game in self.games:
            try:
                self.out.put(("info", game.appid, ensure_info(game.appid)))
            except Exception as exc:
                log("erro info", game.appid, exc)
                self.out.put(("info", game.appid, {}))
        self.out.put(("done", None, None))


# ------------------------------------------------------------------ X11 (barra customizada)

_X11_TLS = threading.local()


def x11_conn():
    conn = getattr(_X11_TLS, "conn", None)
    if conn is not None:
        return conn
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XInitThreads()
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XQueryTree.restype = ctypes.c_int
    x11.XQueryTree.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)), ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XFree.argtypes = [ctypes.c_void_p]
    x11.XChangeProperty.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
        ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
    ]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    # Ignora erros X (ex.: BadWindow se o WM recriar a moldura)
    cb_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    x11.XSetErrorHandler.argtypes = [cb_type]
    x11.XSetErrorHandler.restype = cb_type
    handler = cb_type(lambda _dpy, _ev: 0)
    x11.XSetErrorHandler(handler)
    dpy = x11.XOpenDisplay(None)
    conn = (x11, dpy, handler)
    _X11_TLS.conn = conn
    return conn


def strip_decorations(wid):
    if not wid or os.name == 'nt':
        return
    try:
        x11, dpy, _handler = x11_conn()
        target = ctypes.c_ulong(int(wid))
        root = ctypes.c_ulong()
        parent = ctypes.c_ulong()
        children = ctypes.POINTER(ctypes.c_ulong)()
        n = ctypes.c_uint()
        targets = [target]
        if x11.XQueryTree(dpy, target, ctypes.byref(root), ctypes.byref(parent),
                          ctypes.byref(children), ctypes.byref(n)):
            if children:
                x11.XFree(children)
            if parent.value and parent.value != root.value:
                targets.append(parent)
        atom = x11.XInternAtom(dpy, b"_MOTIF_WM_HINTS", 0)
        hints = (ctypes.c_ulong * 5)(2, 0, 0, 0, 0)
        XA_CARDINAL = 6
        for win in targets:
            x11.XChangeProperty(dpy, win, atom, XA_CARDINAL, 32, 0,
                                ctypes.byref(hints), 5)
        x11.XFlush(dpy)
    except Exception:
        pass


# ------------------------------------------------------------------ helpers visuais

def rounded_points(w, h, r, steps=8):
    pts = [(r, 0)]
    for cx, cy, a0, a1 in (
        (w - r, r, -90, 0), (w - r, h - r, 0, 90),
        (r, h - r, 90, 180), (r, r, 180, 270),
    ):
        for i in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * i / steps)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def round_card(parent, width, height, bg=UI_CARD, border=UI_BORDER, radius=12):
    canvas = tk.Canvas(parent, width=width, height=height, bg=PAGE_BG,
                       highlightthickness=0)
    inner = tk.Frame(canvas, bg=bg, width=width - 24)
    win = canvas.create_window(12, 12, window=inner, anchor="nw",
                               width=width - 24, height=height - 24)
    canvas.create_polygon(rounded_points(width, height, radius),
                          fill=bg, outline=border, width=2, tags="card")
    return canvas, inner


def photo_from(path, size, radius=10):
    try:
        img = Image.open(path).convert("RGB")
        img = ImageOps.fit(img, size, method=Image.Resampling.LANCZOS)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
        img.putalpha(mask)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def photo_card(path, size, radius=10):
    """Imagem paisagem de card, com degradê escuro embaixo (para o texto)."""
    w, h = size
    try:
        img = Image.open(path).convert("RGBA") if path else None
    except Exception:
        img = None
    if img is None:
        img = Image.new("RGBA", size, (30, 30, 40, 255))
    img = ImageOps.fit(img, size, method=Image.Resampling.LANCZOS)
    shade = Image.new("L", (1, h), 0)
    for y in range(h):
        t = max(0.0, (y - h * 0.42) / (h * 0.58)) if h > 1 else 0.0
        shade.putpixel((0, y), int(200 * (t ** 1.4)))
    shade = shade.resize((w, h))
    dark = Image.new("RGBA", size, (10, 9, 16, 255))
    img = Image.composite(dark, img, shade)
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, w - 1, h - 1), radius=radius, fill=255)
    img.putalpha(mask)
    try:
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def _hexrgb(value):
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))


def tinted_photo(path, size, rgb):
    """PNG carregado no tamanho pedido, com a cor sólida aplicada (mantém o alfa)."""
    try:
        img = Image.open(path).convert("RGBA")
        img = ImageOps.fit(img, size, method=Image.Resampling.LANCZOS)
        if rgb is not None:
            alpha = img.split()[3]
            solid = Image.new("RGBA", img.size, tuple(rgb) + (255,))
            solid.putalpha(alpha)
            img = solid
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def photo_plain(path, size):
    try:
        img = Image.open(path).convert("RGB")
        img = ImageOps.fit(img, size, method=Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def make_icon():
    path = os.path.join(APP_DIR, "control.png")
    if os.path.isfile(path):
        return path
    try:
        size = 256
        img = Image.new("RGBA", (size, size), (13, 13, 18, 255))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((8, 8, size - 9, size - 9), radius=40,
                            fill=(30, 30, 40, 255), outline=(199, 125, 255, 255), width=5)
        font = None
        for candidate in ("/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
                          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
            if os.path.isfile(candidate):
                font = ImageFont.truetype(candidate, 120)
                break
        d.text((size / 2, size / 2 - 10), "C", font=font, fill=(199, 125, 255, 255),
               anchor="mm")
        d.rounded_rectangle((40, 178, 216, 190), radius=6, fill=(199, 125, 255, 255))
        img.save(path)
    except Exception:
        return None
    return path


# ------------------------------------------------------------------ app

# ------------------------------------------------------------------ botões / texto

def truncate_text(text, max_px, font_obj):
    if font_obj.measure(text) <= max_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font_obj.measure(text[:mid] + "…") <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def rounded_button(parent, text, command, width=110, height=32, fg=TEXT,
                   bg=UI_BORDER, active=HOVER_DARK, size=10, bold=False):
    """Botão desenhado em canvas, com bordas arredondadas e hover."""
    canvas = tk.Canvas(parent, width=width, height=height,
                       bg=parent.cget("bg") or PAGE_BG,
                       highlightthickness=0, cursor="hand2")
    state = {"hover": False, "enabled": True}

    def draw(_event=None):
        canvas.delete("all")
        fill = active if state["hover"] and state["enabled"] else bg
        canvas.create_polygon(rounded_points(width, height, 9),
                              fill=fill, outline=UI_BORDER)
        canvas.create_text(width / 2, height / 2, text=text, fill=fg if state["enabled"] else UI_MUTED,
                           font=(FONT, size, "bold" if bold else "normal"))

    canvas.bind("<Enter>", lambda _e: (state.update(hover=True), draw()))
    canvas.bind("<Leave>", lambda _e: (state.update(hover=False), draw()))
    canvas.bind("<Button-1>", lambda _e: command() if state["enabled"] else None)
    def set_enabled(enabled):
        state["enabled"] = bool(enabled)
        canvas.configure(cursor="hand2" if enabled else "")
        draw()

    canvas.set_enabled = set_enabled
    canvas.bind("<Configure>", draw)
    canvas.refresh = draw
    draw()
    return canvas


def custom_art(store, appid, kind):
    path = store.art(appid).get(kind)
    return path if path and os.path.isfile(path) else None


def cover_for(game, store):
    return custom_art(store, game.appid, "cover") or game.cover


def hero_for(game, store):
    return custom_art(store, game.appid, "banner") or game.hero


# ------------------------------------------------------------------ launch integrado

def compat_tool_for_app(appid):
    for lib in discover_libraries():
        cfg = os.path.join(lib, "config", "config.vdf")
        if not os.path.isfile(cfg):
            continue
        try:
            text = open(cfg, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        idx = text.find('"CompatToolMapping"')
        if idx < 0:
            continue
        match = re.search(r'"%s"\s*\{[^}]*?"name"\s*"([^"]+)"' % appid,
                          text[idx:], re.S)
        if match:
            return match.group(1)
    return ""


def resolve_proton(appid, override=""):
    if override and os.path.isfile(override):
        return override
    tool = compat_tool_for_app(appid)
    if tool:
        names = []
        if tool == "proton_experimental":
            names = ["Proton - Experimental"]
        elif tool == "proton_hotfix":
            names = ["Proton Hotfix"]
        elif tool.startswith("proton_") and tool[7:].isdigit():
            names = ["Proton " + tool[7:] + ".0", "Proton " + tool[7:]]
        else:
            names = [tool]
        for lib in discover_libraries():
            for name in names:
                for base in (os.path.join(lib, "compatibilitytools.d", name),
                             os.path.join(lib, "steamapps", "common", name)):
                    binary = os.path.join(base, "proton")
                    if os.path.isfile(binary):
                        return binary
    for lib in discover_libraries():
        for binary in glob.glob(os.path.join(lib, "steamapps", "common",
                                             "Proton - Experimental", "proton")):
            return binary
    for lib in discover_libraries():
        for binary in sorted(glob.glob(os.path.join(lib, "compatibilitytools.d",
                                                    "*", "proton"))):
            return binary
    versions = []
    for lib in discover_libraries():
        versions += glob.glob(os.path.join(lib, "steamapps", "common", "Proton [0-9]*"))
    versions.sort(key=lambda d: [int(x) for x in re.findall(r"\d+", os.path.basename(d))])
    if versions and os.path.isfile(os.path.join(versions[-1], "proton")):
        return os.path.join(versions[-1], "proton")
    return ""


EXE_EXCLUDE = re.compile(
    r"^(start_protected_game|easyanticheat|battleye|be_service|vc_redist|"
    r"dxsetup|dxwebsetup|ue4prereqsetup|ue5prereqsetup|unins|uninstall|"
    r"unitycrashhandler|crashreport|crashhandler|notification_helper|physx|"
    r"oalinst|dotnet|steamerrorreporter|launcher|setup|eac)", re.I)


def detect_game_exe(game, store):
    saved = store.exe(game.appid)
    if saved and os.path.isfile(saved):
        return saved
    if game.source == "custom":
        return None
    root = game.path
    if not os.path.isdir(root):
        return None
    inst = normalize(game.installdir)
    candidates = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = dirpath[len(root):].count(os.sep)
        if depth >= 5:
            dirnames[:] = []
            continue
        for filename in filenames:
            if not filename.lower().endswith(".exe") or EXE_EXCLUDE.match(filename):
                continue
            path = os.path.join(dirpath, filename)
            base = filename.lower()
            slashed = path.replace("\\", "/").lower()
            score = 0
            if depth == 0:
                score += 40
            elif depth == 1:
                score += 10
            if any(p in slashed for p in ("/binaries/win64/", "/binaries/win32/",
                                          "/bin/win64/", "/bin/win32/")):
                score += 120
            if "shipping" in base:
                score += 80
            if inst and inst in normalize(base):
                score += 60
            try:
                if os.path.getsize(path) > 1000000:
                    score += 15
            except OSError:
                pass
            candidates.append((score, path))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1] if candidates else None


def running_game_pids(game, store):
    exe = detect_game_exe(game, store)
    names = {game.installdir.lower() + ".exe"}
    if exe:
        names.add(os.path.basename(exe).lower())
    names = {n[:15] for n in names}
    try:
        out = subprocess.check_output(["ps", "-eo", "pid=,comm="],
                                      text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return []
    pids = []
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].lower()[:15] in names:
            try:
                pids.append(int(parts[0]))
            except ValueError:
                pass
    return pids


def proton_env(appid, game):
    libs = discover_libraries()
    client = ""
    for base in (os.path.join(HOME, ".steam", "steam"),
                 os.path.join(HOME, ".steam", "debian-installation"),
                 os.path.join(HOME, ".local", "share", "Steam")):
        if os.path.isdir(os.path.join(base, "steamapps")):
            client = os.path.realpath(base)
            break
    if not client and libs:
        client = libs[0]
    return {
        "SteamAppId": appid,
        "SteamGameId": appid,
        "STEAM_COMPAT_DATA_PATH": game.prefix,
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": client,
        "STEAM_COMPAT_LIBRARY_PATHS": ":".join(libs),
    }


def wine_path(path):
    return "Z:" + os.path.realpath(path).replace("/", "\\")


def find_ce():
    override = os.environ.get("CE_EXE", "")
    if override and os.path.isfile(override):
        return override
    cached = CONFIG_DIR.parent / "steam-ce" / "ce-path"
    if cached.is_file():
        path = cached.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0]
        if os.path.isfile(path):
            return path
    for base in (os.path.join(HOME, "Documentos", "Cheat Tables"),
                 os.path.join(HOME, "Documents", "Cheat Tables")):
        for match in glob.glob(os.path.join(base, "Cheat Engine", "Portable",
                                            "*", "Cheat Engine.exe")):
            return match
    return ""


def spawn_logged(cmd, env=None):
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), " ".join(cmd)))
        return subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT,
                                start_new_session=True, env=env)


class ControlApp:
    def __init__(self, root):
        self.root = root
        self.store = Store()
        self.games = load_games(self.store)
        for game in self.games:
            game.table_dir = resolve_table_dir(game, self.store)
            game.tables = list_tables(game.table_dir)
        self.by_id = {g.appid: g for g in self.games}
        self.photos = {}
        self.search = tk.StringVar()
        self.table_search = tk.StringVar()
        self.table_sort = tk.StringVar(value="")
        self.library_sort = tk.StringVar(value="")
        self.only_tables = tk.BooleanVar(value=False)
        self.active_page = "library"
        self.pages = {}
        self.side_buttons = {}
        self.side_games = {}
        self.side_icons = {}
        self.paused = set()
        self.hidden = set(self.store.hidden())
        self.queue = queue.Queue()
        self.detail_game = None
        self.detail_from = ""
        self.status_var = tk.StringVar(value="Pronto.")
        for game in self.games:
            game.exe_path = detect_game_exe(game, self.store)
            game.pids = []

        root.title("Control")
        root.configure(bg=PAGE_BG)
        root.geometry("1120x760+60+60")
        root.minsize(900, 620)
        root.protocol("WM_DELETE_WINDOW", self.close)
        icon = make_icon()
        if icon:
            try:
                self.icon = tk.PhotoImage(file=icon)
                root.iconphoto(True, self.icon)
            except tk.TclError:
                pass
        for delay in (150, 600, 2000):
            root.after(delay, lambda: strip_decorations(root.winfo_id()))

        self.build_chrome()
        self.build_library()
        self.build_tables()
        self.build_settings()
        self.show_page("library")
        self.refresh_grid()

        self.search.trace_add("write", lambda *_: self.refresh_grid())
        self.only_tables.trace_add("write", lambda *_: self.refresh_grid())
        self.table_search.trace_add("write", lambda *_: self.refresh_tables())
        root.bind("<MouseWheel>", self.on_wheel)
        root.bind("<Button-4>", lambda e: self.scroll(-3))
        root.bind("<Button-5>", lambda e: self.scroll(3))

        Fetcher([g for g in self.games if g.source == "steam"], self.queue).start()
        root.after(120, self.poll)
        root.after(300, self.refresh_running)
        log("Control iniciado —", len(self.games), "jogos detectados")

    # ------------------------------------------------------------ chrome

    def build_chrome(self):
        bar = tk.Frame(self.root, bg=PAGE_BG, height=30)
        bar.pack(side=tk.TOP, fill=tk.X)
        self.drag = {"x": 0, "y": 0}
        for widget in (bar,):
            widget.bind("<Button-1>", self.drag_start)
            widget.bind("<B1-Motion>", self.drag_move)
        if getattr(self, "icon", None):
            small = self.icon.subsample(16)
            lbl = tk.Label(bar, image=small, bg=PAGE_BG)
            lbl.image = small
            lbl.pack(side=tk.LEFT, padx=(10, 0))
            lbl.bind("<Button-1>", self.drag_start)
            lbl.bind("<B1-Motion>", self.drag_move)
        name_lbl = tk.Label(bar, text="Control", bg=PAGE_BG, fg=TEXT,
                            font=(FONT, 11, "bold"))
        name_lbl.pack(side=tk.LEFT, padx=(8, 10))
        name_lbl.bind("<Button-1>", self.drag_start)
        name_lbl.bind("<B1-Motion>", self.drag_move)
        for text, cmd in (("  ×  ", self.close), ("  ─  ", self.minimize)):
            b = tk.Label(bar, text=text, bg=PAGE_BG, fg=TEXT,
                         font=(FONT, 12), cursor="hand2")
            b.pack(side=tk.RIGHT)
            b.bind("<Button-1>", lambda _e, c=cmd: c())

        holder = tk.Frame(bar, bg=PAGE_BG)
        holder.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tools = tk.Frame(holder, bg=PAGE_BG)
        tools.pack(anchor="center", pady=2)
        self.search_tools = tools
        for widget in (holder, tools):
            widget.bind("<Button-1>", self.drag_start)
            widget.bind("<B1-Motion>", self.drag_move)
        box = tk.Frame(tools, bg=UI_BORDER)
        box.pack(side=tk.LEFT)
        self.top_search = tk.Entry(box, textvariable=self.search, bg=UI_BORDER,
                                   fg=TEXT, insertbackground=ACCENT,
                                   relief=tk.FLAT, borderwidth=0,
                                   highlightthickness=0, font=(FONT, 10),
                                   width=38)
        self.top_search.pack(ipady=3)
        self.search_ph = tk.Label(box, text="Pesquisar...", bg=UI_BORDER,
                                  fg=UI_MUTED, font=(FONT, 10))
        self.search_ph.place(x=10, rely=0.5, anchor="w")
        self.search_ph.bind("<Button-1>",
                            lambda e: (self.drag_start(e),
                                       self.top_search.focus_set()))
        self.search_ph.bind("<B1-Motion>", self.drag_move)
        self.top_search.bind("<FocusIn>",
                             lambda _e: self.search_ph.place_forget())

        def _entry_press(e):
            self.search_ph.place_forget()
            self._search_press = {"x": e.x_root, "y": e.y_root,
                                  "dragging": False}
            self.drag_start(e)

        def _entry_motion(e):
            press = getattr(self, "_search_press", None)
            if press is None:
                return
            if not press["dragging"]:
                if abs(e.x_root - press["x"]) + abs(e.y_root - press["y"]) <= 6:
                    return
                press["dragging"] = True
            self.drag_move(e)
            return "break"

        self.top_search.bind("<ButtonPress-1>", _entry_press)
        self.top_search.bind("<B1-Motion>", _entry_motion)
        self.top_search.bind("<KeyRelease>",
                             lambda _e: self._placeholder_update())
        self.top_search.bind("<FocusOut>",
                             lambda _e: self._placeholder_update())
        self.filter_btn = tk.Canvas(tools, width=32, height=28, bg=PAGE_BG,
                                    highlightthickness=0, cursor="hand2")
        self.filter_btn.pack(side=tk.LEFT, padx=(8, 0))
        self._filter_hover = False
        self.filter_btn.bind("<Button-1>",
                             lambda _e: self.open_filter_menu())
        self.filter_btn.bind(
            "<Enter>",
            lambda _e: (setattr(self, "_filter_hover", True),
                        self.draw_filter_btn()) or None)
        self.filter_btn.bind(
            "<Leave>",
            lambda _e: (setattr(self, "_filter_hover", False),
                        self.draw_filter_btn()) or None)
        self.filter_btn.bind("<Configure>", lambda _e: self.draw_filter_btn())
        self.draw_filter_btn()

        outer = tk.Frame(self.root, bg=PAGE_BG)
        outer.pack(fill=tk.BOTH, expand=True, padx=1, pady=(0, 1))

        side = tk.Frame(outer, bg=UI_SIDE, width=self.store.sidebar_width())
        side.pack(side=tk.LEFT, fill=tk.Y)
        side.pack_propagate(False)
        tk.Label(side, text="Control", bg=UI_SIDE, fg=ACCENT,
                 font=(FONT, 18, "bold")).pack(pady=(26, 2))
        total_ct = len(all_tables(self.store, self.games))
        tk.Label(side, text=f"{len(self.games)} jogos  •  {total_ct} tabelas",
                 bg=UI_SIDE, fg=UI_MUTED, font=(FONT, 9)).pack(pady=(0, 22))
        for key, label in (("library", "Biblioteca"), ("tables", "Tabelas"),
                           ("settings", "Configurações")):
            self.side_buttons[key] = self.side_button(side, key, label)

        tk.Frame(side, bg=UI_BORDER, height=1).pack(fill=tk.X, padx=14, pady=(18, 8))
        tk.Label(side, text="Instalados", bg=UI_SIDE, fg=UI_MUTED,
                 font=(FONT, 9, "bold")).pack(anchor="w", padx=12, pady=(0, 8))
        self.installed_list = tk.Frame(side, bg=UI_SIDE)
        self.installed_list.pack(fill=tk.X)
        self.build_installed_rows()

        divider = tk.Frame(outer, bg=UI_SIDE, width=6, cursor="sb_h_double_arrow")
        divider.pack(side=tk.LEFT, fill=tk.Y)
        self._side_drag = {"x": 0, "w": side.winfo_width() or 260}

        def _side_press(event):
            self._side_drag = {"x": event.x_root, "w": side.winfo_width()}

        def _side_move(event):
            w = self._side_drag["w"] + (event.x_root - self._side_drag["x"])
            side.config(width=max(180, min(440, w)))

        def _side_release(_event):
            self.store.set_sidebar_width(side.winfo_width())

        divider.bind("<Button-1>", _side_press)
        divider.bind("<B1-Motion>", _side_move)
        divider.bind("<ButtonRelease-1>", _side_release)
        divider.bind("<Enter>", lambda _e: divider.configure(bg=ACCENT_DARK))
        divider.bind("<Leave>", lambda _e: divider.configure(bg=UI_SIDE))

        viewport = tk.Frame(outer, bg=PAGE_BG)
        viewport.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(26, 2), pady=22)

        self.bar = tk.Canvas(viewport, bg=PAGE_BG, width=12, highlightthickness=0,
                             cursor="hand2")
        self.bar.pack(side=tk.RIGHT, fill=tk.Y)
        self.scroll_drag = {"active": False, "offset": 0}
        self.thumb_bounds = (0, 0)
        self.bar.bind("<Button-1>", self.scroll_press)
        self.bar.bind("<B1-Motion>", self.scroll_motion)
        self.bar.bind("<ButtonRelease-1>", self.scroll_release)
        self.canvas = tk.Canvas(viewport, bg=PAGE_BG, highlightthickness=0)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.config(yscrollcommand=lambda a, b: self.draw_scroll(a, b))
        self.content = tk.Frame(self.canvas, bg=PAGE_BG)
        self.win_id = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.content.bind("<Configure>", self.sync_scroll)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(
            self.win_id, width=e.width))

        status = tk.Frame(self.root, bg=UI_SIDE, height=26)
        status.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Label(status, textvariable=self.status_var, bg=UI_SIDE, fg=UI_MUTED,
                 font=(FONT, 9), anchor="w").pack(side=tk.LEFT, fill=tk.X,
                                                   expand=True, padx=12, pady=5)
        tk.Label(status, text="v1.0", bg=UI_SIDE, fg=ACCENT,
                 font=(FONT, 9, "bold")).pack(side=tk.RIGHT, padx=12, pady=5)

    def side_button(self, parent, key, label):
        canvas = tk.Canvas(parent, bg=UI_SIDE, width=240, height=44,
                           highlightthickness=0, cursor="hand2")
        def draw(_e=None):
            detail_lib = (key == "library" and self.active_page == "detail"
                          and getattr(self, "detail_from", "") != "sidebar")
            active = self.active_page == key or detail_lib
            bg = UI_CARD if active else UI_SIDE
            fg = TEXT if active else UI_MUTED
            w, h = canvas.winfo_width() or 240, canvas.winfo_height() or 44
            canvas.delete("all")
            canvas.create_polygon(rounded_points(w, h, 10), fill=bg,
                                  outline=UI_BORDER if active else bg)
            ix, iy = 23, 22
            icon_name = {"library": "library", "tables": "list",
                         "settings": "settings"}[key]
            ph = self._tinted_icon(icon_name, (20, 20), _hexrgb(fg))
            if ph:
                canvas.create_image(ix, iy, image=ph, anchor="center")
            elif key == "library":
                for dx, dy in ((0, 0), (10, 0), (0, 10), (10, 10)):
                    canvas.create_rectangle(ix - 7 + dx, iy - 7 + dy,
                                            ix + 1 + dx, iy + 1 + dy,
                                            outline=fg, width=2)
            elif key == "tables":
                for dy in (-7, 0, 7):
                    canvas.create_line(ix - 9, iy + dy, ix + 9, iy + dy,
                                       fill=fg, width=2, capstyle=tk.ROUND)
                    canvas.create_oval(ix - 10, iy + dy - 1, ix - 8, iy + dy + 1, fill=fg)
            else:
                canvas.create_oval(ix - 8, iy - 8, ix + 8, iy + 8, outline=fg, width=2)
                canvas.create_oval(ix - 3, iy - 3, ix + 3, iy + 3, outline=fg, width=2)
                for a in range(0, 360, 45):
                    r = math.radians(a)
                    canvas.create_line(ix + 10 * math.cos(r), iy + 10 * math.sin(r),
                                       ix + 7 * math.cos(r), iy + 7 * math.sin(r),
                                       fill=fg, width=2)
            canvas.create_text(44, h / 2, text=label, fill=fg,
                               font=(FONT, 12), anchor="w")
        canvas.bind("<Configure>", draw)
        canvas.bind("<Button-1>", lambda _e: self.show_page(key))
        canvas.pack(fill=tk.X, padx=10, pady=3)
        canvas.refresh = draw
        return canvas

    # ------------------------------------------------------------ sidebar jogos

    def build_installed_rows(self):
        for child in list(self.installed_list.winfo_children()):
            child.destroy()
        self.side_games = {}
        self._row_font = tkfont.Font(family=FONT, size=10)
        for game in self.games:
            if game.appid in self.hidden:
                continue
            state = {"hover": False, "paused": False}
            canvas = tk.Canvas(self.installed_list, bg=UI_SIDE, height=46,
                               highlightthickness=0, cursor="hand2")
            canvas.pack(fill=tk.X, padx=10, pady=3)
            art = custom_art(self.store, game.appid, "icon") or game.cover
            ph = photo_from(art, (36, 36), radius=7) if art else None
            if ph:
                self.side_icons[game.appid] = ph
            img = [ph]

            def draw(_e=None, c=canvas, g=game, s=state, holder=img):
                c.delete("all")
                w = c.winfo_width() or 240
                h = 46
                active = (self.active_page == "detail" and self.detail_game is g
                          and getattr(self, "detail_from", "") == "sidebar")
                bgc = UI_CARD if (active or s["hover"]) else UI_SIDE
                c.create_polygon(rounded_points(w, h, 10), fill=bgc,
                                 outline=UI_BORDER if active else bgc)
                if holder[0]:
                    c.create_image(8, 5, image=holder[0], anchor="nw")
                else:
                    points = [(px + 8, py + 5)
                              for px, py in rounded_points(36, 36, 7)]
                    c.create_polygon(points, fill=UI_CARD, outline=UI_BORDER)
                name = truncate_text(g.name, max(60, w - 62), self._row_font)
                fill = UI_MUTED if s["paused"] else TEXT
                c.create_text(52, h / 2, text=name, anchor="w", fill=fill,
                              font=(FONT, 10, "bold" if active else "normal"))

            def on_click(e, g=game):
                if e.x < 48:
                    self.toggle_game(g)
                else:
                    self.open_detail(g, origin="sidebar")

            canvas.bind("<Configure>", draw)
            canvas.bind("<Enter>",
                        lambda _e, s=state, d=draw: (s.update(hover=True), d()))
            canvas.bind("<Leave>",
                        lambda _e, s=state, d=draw: (s.update(hover=False), d()))
            canvas.bind("<Button-1>", on_click)
            draw()
            self.side_games[game.appid] = {"canvas": canvas, "draw": draw,
                                           "state": state, "img": img}

    def refresh_running(self):
        for game in self.games:
            game.pids = running_game_pids(game, self.store)
            row = self.side_games.get(game.appid)
            if not row:
                continue
            row["state"]["paused"] = game.appid in self.paused
            art = custom_art(self.store, game.appid, "icon") or game.cover
            if art and game.appid not in self.side_icons:
                ph = photo_from(art, (36, 36), radius=7)
                if ph:
                    self.side_icons[game.appid] = ph
                    row["img"][0] = ph
            row["draw"]()
        self.root.after(2500, self.refresh_running)

    def toggle_game(self, game):
        if game.pids:
            sig = signal.SIGCONT if game.appid in self.paused else signal.SIGSTOP
            for pid in game.pids:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            if sig == signal.SIGSTOP:
                self.paused.add(game.appid)
                self.status("%s pausado." % game.name)
            else:
                self.paused.discard(game.appid)
                self.status("%s retomado." % game.name)
            self.root.after(300, self.refresh_running_once)
            return
        self.launch(game, with_ce=True, with_table=True)

    def refresh_running_once(self):
        for game in self.games:
            game.pids = running_game_pids(game, self.store)
            row = self.side_games.get(game.appid)
            if row:
                row["state"]["paused"] = game.appid in self.paused
                row["draw"]()

    def drag_start(self, event):
        self.drag["x"] = event.x_root - self.root.winfo_rootx()
        self.drag["y"] = event.y_root - self.root.winfo_rooty()

    def drag_move(self, event):
        self.root.geometry("+%d+%d" % (event.x_root - self.drag["x"],
                                       event.y_root - self.drag["y"]))

    def minimize(self):
        self.root.iconify()

    def close(self):
        self.root.destroy()

    def on_wheel(self, event):
        if self.canvas.winfo_width() < 5:
            return
        self.scroll(-1 if event.delta > 0 else 1)
        return "break"

    def scroll(self, amount):
        first, last = self.canvas.yview()
        if amount < 0 and first <= 0:
            return
        if amount > 0 and last >= 1:
            return
        self.canvas.yview_scroll(amount, "units")

    def scroll_press(self, event):
        h = self.bar.winfo_height() or 100
        top, bottom = self.thumb_bounds
        if top <= event.y <= bottom:
            self.scroll_drag = {"active": True, "offset": event.y - top}
        elif event.y < top:
            self.canvas.yview_scroll(-1, "pages")
        else:
            self.canvas.yview_scroll(1, "pages")

    def scroll_motion(self, event):
        if not self.scroll_drag["active"]:
            return
        h = self.bar.winfo_height() or 100
        top = event.y - self.scroll_drag["offset"]
        self.canvas.yview_moveto(max(0.0, min(1.0, top / h)))

    def scroll_release(self, _event):
        self.scroll_drag["active"] = False

    def draw_scroll(self, first, last):
        self.bar.delete("all")
        h = self.bar.winfo_height() or 100
        if h < 30:
            return
        self.bar.create_polygon(rounded_points(8, h - 4, 4), fill=UI_CARD,
                                outline=UI_BORDER, tags="s")
        thumb_h = max(28, h * (max(0.001, float(last) - float(first))))
        top = max(2.0, min(h - thumb_h - 2, h * float(first)))
        bottom = top + thumb_h
        self.thumb_bounds = (top, bottom)
        self.bar.create_polygon([(x + 2, y + top + 2) for x, y in
                                 rounded_points(4, thumb_h, 3)],
                                fill=ACCENT_DARK if self.scroll_drag["active"] else ACCENT,
                                tags="s")

    def sync_scroll(self, _e=None):
        bbox = self.canvas.bbox("all")
        if bbox:
            self.canvas.configure(scrollregion=bbox)
        first, last = self.canvas.yview()
        if first < 0:
            self.canvas.yview_moveto(0)
        self.draw_scroll(*self.canvas.yview())

    def status(self, text):
        self.status_var.set(text)
        self.root.update_idletasks()

    def show_page(self, name):
        self.active_page = name
        for key, page in self.pages.items():
            if key == name:
                page.pack(fill=tk.BOTH, expand=True)
            else:
                page.pack_forget()
        for canvas in self.side_buttons.values():
            canvas.refresh()
        for row in getattr(self, "side_games", {}).values():
            if "draw" in row:
                row["draw"]()
        if name == "tables":
            self.refresh_tables()
        self._sync_top_search()
        self.canvas.yview_moveto(0)
        self.sync_scroll()
        self.root.after(80, self.sync_scroll)

    # ------------------------------------------------------------ pesquisa/filtro do topo

    def _placeholder_update(self):
        entry = getattr(self, "top_search", None)
        if entry is None:
            return
        try:
            empty = not entry.get()
        except tk.TclError:
            empty = True
        if empty and self.active_page in ("library", "tables"):
            self.search_ph.place(x=10, rely=0.5, anchor="w")
        else:
            self.search_ph.place_forget()

    def _sync_top_search(self):
        entry = getattr(self, "top_search", None)
        if entry is None:
            return
        if self.active_page == "tables":
            var, enabled = self.table_search, True
        elif self.active_page == "library":
            var, enabled = self.search, True
        else:
            var, enabled = self.search, False
        entry.configure(textvariable=var, state="normal", fg=TEXT)
        tools = getattr(self, "search_tools", None)
        if tools is not None:
            if enabled:
                tools.pack(anchor="center", pady=2)
            else:
                tools.pack_forget()
        self._placeholder_update()
        self.draw_filter_btn()

    def _tinted_icon(self, name, size, rgb):
        cache = getattr(self, "_icon_cache", None)
        if cache is None:
            cache = self._icon_cache = {}
        key = (name, size, rgb)
        if key not in cache:
            path = os.path.join(ICON_DIR, name + ".png")
            cache[key] = tinted_photo(path, size, rgb) if os.path.isfile(path) else None
        return cache[key]

    def _arm_outside_close(self, widget):
        self._outside_armed = False

        def cleanup(_e=None):
            self.root.unbind_all("<Button-1>")
            self.root.unbind_all("<Escape>")

        def handler(e):
            if not getattr(self, "_outside_armed", False):
                return
            try:
                if not widget.winfo_exists():
                    cleanup()
                    return
                x, y = widget.winfo_rootx(), widget.winfo_rooty()
                w, h = widget.winfo_width(), widget.winfo_height()
            except tk.TclError:
                cleanup()
                return
            if not (x <= e.x_root < x + w and y <= e.y_root < y + h):
                widget.destroy()

        def on_escape(_e):
            if getattr(self, "_outside_armed", False):
                try:
                    widget.destroy()
                except tk.TclError:
                    pass

        self.root.bind_all("<Button-1>", handler, add="+")
        self.root.bind_all("<Escape>", on_escape, add="+")
        widget.bind("<Destroy>", cleanup, add="+")
        self.root.after(80, lambda: setattr(self, "_outside_armed", True))

    def _close_overlays(self):
        for attr in ("_filter_win", "_game_panel"):
            widget = getattr(self, attr, None)
            if widget is not None:
                try:
                    if widget.winfo_exists():
                        widget.destroy()
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        self.root.unbind_all("<Button-1>")
        self.root.unbind_all("<Escape>")
        self._outside_armed = False

    def filter_is_active(self):
        if self.active_page == "library":
            return bool(self.library_sort.get() or self.only_tables.get())
        if self.active_page == "tables":
            return bool(self.table_sort.get())
        return False

    def draw_filter_btn(self):
        c = getattr(self, "filter_btn", None)
        if c is None:
            return
        c.delete("all")
        active = self.filter_is_active()
        fill = ACCENT_DARK if active else UI_CARD
        if active:
            color = PINK
        elif getattr(self, "_filter_hover", False):
            color = ACCENT
        else:
            color = "#6f5a86"
        c.create_polygon(rounded_points(32, 28, 8), fill=fill, outline=UI_BORDER)
        ph = self._tinted_icon("sliders", (18, 18), _hexrgb(color))
        if ph:
            c.create_image(16, 14, image=ph, anchor="center")
        else:
            c.create_polygon([(9, 8), (23, 8), (17.5, 14.5), (17.5, 20),
                              (14.5, 20), (14.5, 14.5)], fill=color, outline=color)

    def open_filter_menu(self):
        if self.active_page == "library":
            self.library_filter_modal()
        elif self.active_page == "tables":
            self.table_filter_modal()
        else:
            self.status("O filtro vale para a Biblioteca e para Tabelas.")

    def poll(self):
        try:
            while True:
                kind, appid, payload = self.queue.get_nowait()
                if kind == "done":
                    self.status("Biblioteca atualizada.")
                    continue
                game = self.by_id.get(appid)
                if not game:
                    continue
                if kind == "cover" and payload:
                    game.cover = payload
                    self.refresh_grid()
                    if self.detail_game is game and not self.store.art(appid).get("cover"):
                        self.build_detail(game)
                    row = self.side_games.get(appid)
                    if row and appid not in self.side_icons:
                        ph = photo_from(payload, (36, 36), radius=7)
                        if ph:
                            self.side_icons[appid] = ph
                            row["img"][0] = ph
                            row["draw"]()
                elif kind == "hero" and payload:
                    game.hero = payload
                    self.refresh_grid()
                    if self.detail_game is game:
                        self.build_detail(game)
                elif kind == "info":
                    game.info = payload or {}
                    if self.active_page == "detail" and self.detail_game is game:
                        self.build_detail(game)
        except queue.Empty:
            pass
        self.root.after(150, self.poll)

    # ------------------------------------------------------------ Biblioteca

    def build_library(self):
        page = tk.Frame(self.content, bg=PAGE_BG)
        self.pages["library"] = page
        self.grid = tk.Frame(page, bg=PAGE_BG)
        self.grid.pack(fill=tk.BOTH, expand=True)

    def refresh_grid(self):
        if not hasattr(self, "grid"):
            return
        for child in list(self.grid.winfo_children()):
            child.destroy()
        term = normalize(self.search.get())
        games = [g for g in self.games
                 if g.appid not in self.hidden
                 and (not term or term in normalize(g.name) or term in g.appid)
                 and (not self.only_tables.get() or g.tables)]
        sort = self.library_sort.get()
        if sort == "name_az":
            games.sort(key=lambda g: g.name.lower())
        elif sort == "name_za":
            games.sort(key=lambda g: g.name.lower(), reverse=True)
        elif sort == "appid_asc":
            games.sort(key=lambda g: int(g.appid) if g.appid.isdigit() else 0)
        elif sort == "appid_desc":
            games.sort(key=lambda g: int(g.appid) if g.appid.isdigit() else 0,
                       reverse=True)
        if not games:
            tk.Label(self.grid, text="Nenhum jogo encontrado.", bg=PAGE_BG,
                     fg=UI_MUTED, font=(FONT, 11)).pack(pady=30)
            return
        columns = 3
        for index, game in enumerate(games):
            row, col = divmod(index, columns)
            self.game_card(self.grid, game).grid(row=row, column=col,
                                                  padx=(0, 14), pady=(0, 16), sticky="nw")
        for col in range(columns):
            self.grid.columnconfigure(col, weight=1)

    def _store_badge(self, canvas, x, y, source):
        ph = (self._tinted_icon(source, (22, 22), (255, 255, 255))
              if source in ("steam", "epic", "gog") else None)
        if ph:
            if source == "epic":
                points = [(px + x - 12, py + y - 12)
                          for px, py in rounded_points(24, 24, 6)]
                canvas.create_polygon(points, fill="#313131",
                                      outline="#666666", width=1)
            elif source == "gog":
                canvas.create_oval(x - 12, y - 12, x + 12, y + 12,
                                   fill="#86328a", outline="#b06bb5", width=1)
            else:
                canvas.create_oval(x - 12, y - 12, x + 12, y + 12,
                                   fill="#171d29", outline="#3d4b63", width=1)
            canvas.create_image(x, y, image=ph, anchor="center")
            return
        if source == "steam":
            canvas.create_oval(x - 11, y - 11, x + 11, y + 11,
                               fill="#171d29", outline="#3d4b63", width=1)
            canvas.create_oval(x - 8, y - 8, x + 8, y + 8,
                               outline="#ffffff", width=2)
            canvas.create_oval(x + 1, y - 8, x + 7, y - 2,
                               outline="#ffffff", width=2)
            canvas.create_line(x + 4, y - 3, x - 3, y + 4,
                               fill="#ffffff", width=2)
            canvas.create_rectangle(x - 7, y + 3, x - 2, y + 8,
                                    fill="#ffffff", outline="")
        elif source == "epic":
            points = [(px + x - 12, py + y - 12)
                      for px, py in rounded_points(24, 24, 6)]
            canvas.create_polygon(points, fill="#313131", outline="#666666")
            canvas.create_text(x, y, text="EPIC", anchor="center",
                               fill="#ffffff", font=(FONT, 6, "bold"))
        elif source == "gog":
            canvas.create_oval(x - 11, y - 11, x + 11, y + 11,
                               fill="#86328a", outline="#b06bb5", width=1)
            canvas.create_text(x, y, text="GOG", anchor="center",
                               fill="#ffffff", font=(FONT, 6, "bold"))

    def _card_menu(self, event, game):
        menu = tk.Menu(self.root, tearoff=0, bg=UI_CARD, fg=TEXT,
                       activebackground=ACCENT_DARK, activeforeground="#ffffff",
                       relief=tk.FLAT, borderwidth=0)
        menu.add_command(label="Abrir página do jogo",
                         command=lambda: self.open_detail(game))
        if game.appid not in self.hidden:
            menu.add_command(label="Ocultar jogo",
                             command=lambda: self.hide_game(game))
        menu.tk_popup(event.x_root, event.y_root)

    def hide_game(self, game):
        self.store.set_hidden(game.appid, True)
        self.hidden.add(game.appid)
        self.refresh_grid()
        self.build_installed_rows()
        old = self.pages.get("settings")
        if old is not None:
            old.destroy()
        self.build_settings()
        if self.active_page == "detail":
            self.show_page("library")
        self.status("%s ocultado. Restaure em Configurações." % game.name)

    def unhide_game(self, game):
        self.store.set_hidden(game.appid, False)
        self.hidden.discard(game.appid)
        self.refresh_grid()
        self.build_installed_rows()
        old = self.pages.get("settings")
        if old is not None:
            old.destroy()
        self.build_settings()
        if self.active_page == "settings":
            self.show_page("settings")
        self.status("%s restaurado." % game.name)

    def game_card(self, parent, game):
        W, H = 254, 143
        canvas = tk.Canvas(parent, width=W, height=H, bg=PAGE_BG,
                           highlightthickness=0, cursor="hand2")
        src = hero_for(game, self.store) or cover_for(game, self.store)
        ph = photo_card(src, (W, H), radius=10)
        if ph:
            self.photos["card_" + game.appid] = ph
            canvas.create_image(0, 0, image=ph, anchor="nw")
        else:
            canvas.create_polygon(rounded_points(W, H, 10), fill=UI_CARD,
                                  outline=UI_BORDER, width=2)
        measure = tkfont.Font(family=FONT, size=11, weight="bold")
        name = truncate_text(game.name, W - 36, measure)
        for dx, dy, fill in ((1, 1, "#000000"), (0, 0, "#ffffff")):
            canvas.create_text(12 + dx, H - 26 + dy, text=name, anchor="sw",
                               fill=fill, font=(FONT, 11, "bold"))
            canvas.create_text(12 + dx, H - 8 + dy, text=game.appid,
                               anchor="sw", fill=fill, font=(FONT, 9))
        self._store_badge(canvas, W - 22, 22, getattr(game, "source", "steam"))
        canvas.bind("<Button-1>", lambda _e, g=game: self.open_detail(g))
        canvas.bind("<Button-3>", lambda e, g=game: self._card_menu(e, g))
        return canvas

    def open_detail(self, game, origin="card"):
        self.detail_game = game
        self.detail_from = origin
        self.build_detail(game)
        self.show_page("detail")

    # ------------------------------------------------------------ Detalhes

    def build_detail(self, game):
        old = self.pages.get("detail")
        if old is not None:
            old.destroy()
        page = tk.Frame(self.content, bg=PAGE_BG)
        self.pages["detail"] = page

        top = tk.Frame(page, bg=PAGE_BG)
        top.pack(fill=tk.X, pady=(0, 14))
        for text, fg in (("‹ Voltar", ACCENT), ("Biblioteca", UI_MUTED)):
            tk.Label(top, text=text, bg=PAGE_BG, fg=fg,
                     font=(FONT, 11, "bold"), cursor="hand2").pack(
                side=tk.LEFT, padx=(0, 10))

        hero_img = hero_for(game, self.store)
        hero = tk.Canvas(page, width=850, height=110, bg=PAGE_BG,
                         highlightthickness=0)
        hero.pack(anchor="w", pady=(0, 16))
        if hero_img:
            ph = photo_from(hero_img, (850, 110), radius=12)
            if ph:
                self.photos["hero_" + game.appid] = ph
                hero.create_image(0, 0, image=ph, anchor="nw")
        else:
            hero.create_polygon(rounded_points(850, 110, 12),
                                fill=UI_CARD, outline=UI_BORDER, width=2)

        title_row = tk.Frame(page, bg=PAGE_BG)
        title_row.pack(fill=tk.X)
        tk.Label(title_row, text=game.name, bg=PAGE_BG, fg=TEXT,
                 font=(FONT, 20, "bold")).pack(anchor="w")
        meta_bits = [game.appid]
        if game.info.get("developers"):
            meta_bits.append(game.info["developers"][0])
        if game.genres():
            meta_bits.append(game.genres())
        if game.info.get("release_date", {}).get("date"):
            meta_bits.append(game.info["release_date"]["date"])
        tk.Label(title_row, text="  •  ".join(meta_bits), bg=PAGE_BG, fg=UI_MUTED,
                 font=(FONT, 10)).pack(anchor="w", pady=(3, 6))
        tk.Label(title_row, text=game.short_desc(190) or
                 "Informações da Steam serão carregadas em instantes.",
                 bg=PAGE_BG, fg=UI_MUTED, font=(FONT, 10), wraplength=780,
                 justify=tk.LEFT).pack(anchor="w")

        body = tk.Frame(page, bg=PAGE_BG)
        body.pack(fill=tk.BOTH, expand=True, pady=(18, 0))

        left = tk.Frame(body, bg=PAGE_BG)
        left.pack(side=tk.LEFT, fill=tk.Y)
        img = tk.Canvas(left, width=200, height=235, bg=PAGE_BG,
                        highlightthickness=0)
        img.pack()
        cover_img = cover_for(game, self.store)
        if cover_img:
            ph = photo_from(cover_img, (200, 235), radius=9)
            if ph:
                self.photos["detail_" + game.appid] = ph
                img.create_image(0, 0, image=ph, anchor="nw")
        else:
            img.create_polygon(rounded_points(200, 235, 9),
                               fill=UI_CARD, outline=UI_BORDER, width=2)

        actions = tk.Frame(left, bg=PAGE_BG)
        actions.pack(fill=tk.X, pady=(14, 0))
        rounded_button(actions, "Jogar",
                       lambda: self.launch(game, with_ce=True, with_table=True),
                       width=200, height=34, bg=ACCENT_DARK, fg="#ffffff",
                       bold=True).pack(pady=(0, 7))
        rounded_button(actions, "Adicionar Table", self.add_table,
                       width=200, height=34).pack(pady=(0, 7))
        rounded_button(actions, "Abrir Cheat Engine",
                       lambda: self.launch(game, game_too=False, with_table=True),
                       width=200, height=34).pack(pady=(0, 7))
        rounded_button(actions, "Configurações",
                       lambda: self.game_settings_modal(game),
                       width=200, height=34).pack()

        right = tk.Frame(body, bg=PAGE_BG)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(24, 0))
        tk.Label(right, text="Cheat tables", bg=PAGE_BG, fg=TEXT,
                 font=(FONT, 14, "bold")).pack(anchor="w")
        tk.Label(right, text="Selecione a tabela que deve abrir junto com o jogo.",
                 bg=PAGE_BG, fg=UI_MUTED, font=(FONT, 9)).pack(anchor="w", pady=(2, 10))

        rows = tk.Frame(right, bg=PAGE_BG)
        rows.pack(fill=tk.BOTH, expand=True)
        if not game.tables:
            tk.Label(rows, text="Nenhuma tabela nesta pasta. Adicione uma ao lado.",
                     bg=PAGE_BG, fg=UI_MUTED, font=(FONT, 10)).pack(pady=16)
        selected = self.store.selected(game.appid)
        if selected not in game.tables:
            selected = game.tables[0] if game.tables else None
        for table in game.tables:
            card, inner = round_card(rows, 530, 58, bg=UI_CARD, radius=10)
            card.pack(fill=tk.X, pady=(0, 8))
            active = table == selected
            dot = tk.Label(inner, text="●" if active else "○", bg=UI_CARD,
                           fg=ACCENT if active else UI_MUTED, font=(FONT, 15),
                           cursor="hand2")
            dot.pack(side=tk.LEFT, padx=(8, 8))
            name = os.path.basename(table)
            sub = os.path.relpath(os.path.dirname(table), game.table_dir or "")
            label = tk.Label(inner, text=name + ("  •  " + sub if sub != "." else ""),
                             bg=UI_CARD, fg=TEXT if active else UI_MUTED,
                             font=(FONT, 10, "bold" if active else "normal"),
                             cursor="hand2")
            label.pack(side=tk.LEFT, fill=tk.X, expand=True)
            rounded_button(inner, "Remover",
                           lambda p=table: self.remove_table(game, p),
                           width=72, height=26, size=8).pack(side=tk.RIGHT, padx=3)
            rounded_button(inner, "Abrir",
                           lambda p=table: self.open_file(p),
                           width=58, height=26, size=8).pack(side=tk.RIGHT, padx=3)
            for w in (dot, label):
                w.bind("<Button-1>", lambda _e, g=game, p=table: self.select_table(g, p))

        for widget in list(top.winfo_children())[:2]:
            widget.bind("<Button-1>", lambda _e: self.show_page("library"))
        self.root.after(60, self.sync_scroll)

    # ------------------------------------------------------------ ações

    def select_table(self, game, path):
        self.store.set_selected(game.appid, path)
        self.build_detail(game)
        self.status("Tabela selecionada: " + os.path.basename(path))

    def add_table(self):
        game = self.detail_game
        if not game:
            return
        path = filedialog.askopenfilename(
            parent=self.root, title="Adicionar cheat table",
            filetypes=[("Cheat Engine", "*.ct *.CT"), ("Todos", "*.*")])
        if not path:
            return
        folder = game.table_dir
        if not folder:
            folder = os.path.join(self.store.root(), game.installdir)
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, os.path.basename(path))
        if os.path.abspath(target) != os.path.abspath(path):
            if os.path.exists(target):
                if not messagebox.askyesno("Control", "Já existe um arquivo com esse nome. Substituir?"):
                    return
            shutil.copy2(path, target)
        self.store.set_folder(game.appid, folder)
        game.table_dir = folder
        game.tables = list_tables(folder)
        self.store.set_selected(game.appid, target)
        self.build_detail(game)
        self.status("Tabela adicionada: " + os.path.basename(target))
        log("tabela adicionada", game.appid, target)

    def remove_table(self, game, path):
        if not messagebox.askyesno("Control",
                                      "Remover '%s'?" % os.path.basename(path)):
            return
        try:
            if shutil.which("gio"):
                subprocess.run(["gio", "trash", path], check=False,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.remove(path)
        except OSError as exc:
            messagebox.showerror("Control", "Não foi possível remover:\n%s" % exc)
            return
        game.tables = list_tables(game.table_dir)
        if self.store.selected(game.appid) == path:
            self.store.set_selected(game.appid, game.tables[0] if game.tables else "")
        self.build_detail(game)
        self.status("Tabela removida: " + os.path.basename(path))

    def open_folder(self, game=None):
        game = game or self.detail_game
        folder = game.table_dir if game else self.store.root()
        if folder and os.path.isdir(folder):
            self.open_file(folder)

    def choose_folder(self, game=None):
        game = game or self.detail_game
        if not game:
            return
        folder = filedialog.askdirectory(
            parent=self.root, title="Pasta das cheat tables",
            initialdir=game.table_dir or self.store.root())
        if not folder:
            return
        self.store.set_folder(game.appid, folder)
        game.table_dir = folder
        game.tables = list_tables(folder)
        self.build_detail(game)
        self.status("Pasta associada: " + folder)

    def open_file(self, path):
        path = os.path.abspath(path)
        try:
            if not os.path.exists(path):
                raise FileNotFoundError(f"O caminho não existe: {path}")
            if os.name == 'nt':
                os.startfile(os.path.normpath(path))
            else:
                subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except OSError as exc:
            self.status(f"Não foi possível abrir o caminho: {exc}")

    def open_ce(self, game, table, proton, env):
        ce = find_ce()
        if not ce:
            self.status("Cheat Engine.exe não encontrado.")
            return
        cmd = [ce] if os.name == 'nt' else [proton, "run", ce]
        if table and os.path.isfile(table):
            cmd.append(os.path.abspath(table) if os.name == 'nt' else wine_path(table))
        try:
            spawn_logged(cmd, env)
            self.status("Cheat Engine aberto%s." %
                        (" com " + os.path.basename(table) if table else ""))
        except OSError as exc:
            self.status("Falha ao abrir o Cheat Engine: %s" % exc)

    def launch(self, game, with_ce=True, with_table=True, game_too=True):
        table = self.store.selected(game.appid)
        if not table or not os.path.isfile(table):
            table = game.tables[0] if game.tables else None
        if with_table and not table:
            table = None
        if not with_table:
            table = None
        if os.name == 'nt':
            try:
                if game_too:
                    exe = detect_game_exe(game, self.store)
                    if not exe:
                        raise OSError('Defina o executável do jogo nas configurações.')
                    subprocess.Popen([exe], cwd=os.path.dirname(exe))
                if with_ce:
                    self.root.after(self.store.delay() * 1000 if game_too else 0,
                                    lambda: self.open_ce(game, table, None, None))
            except OSError as exc:
                messagebox.showerror('Control', str(exc), parent=self.root)
            return
        proton = resolve_proton(game.appid, self.store.proton(game.appid))
        if not proton or not os.path.isfile(proton):
            messagebox.showerror("Control", "Proton não encontrado.")
            return
        if game.source == "custom":
            try:
                Path(game.prefix).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror('Control', str(exc), parent=self.root)
                return
        elif game_too and not os.path.isdir(game.prefix):
            messagebox.showerror(
                "Control",
                "O prefixo (compatdata) de %s não existe.\n"
                "Abra o jogo uma vez pela Steam com Proton." % game.name)
            return
        opts = self.store.launch_opts(game.appid)
        env = os.environ.copy()
        env.update(proton_env(game.appid, game))
        try:
            if game_too:
                exe = detect_game_exe(game, self.store)
                if not exe or not os.path.isfile(exe):
                    messagebox.showerror(
                        "Control", "Executável do jogo não encontrado.\n"
                        "Defina em Configurações → Executável.")
                    return
                cmd = [proton, "run", exe]
                if opts.get("windowed"):
                    cmd.append("-windowed")
                extra = (opts.get("args") or "").split()
                cmd += extra
                proc = spawn_logged(cmd, env)
                self.status("%s iniciado (pid %d).%s" % (
                    game.name, proc.pid,
                    " CE em %ss" % self.store.delay() if with_ce else ""))
                if with_ce:
                    self.root.after(self.store.delay() * 1000,
                                    lambda: self.open_ce(game, table, proton, env))
            else:
                self.open_ce(game, table if with_table else None, proton, env)
        except OSError as exc:
            messagebox.showerror("Control", "Falha ao iniciar:\n%s" % exc)

    # ------------------------------------------------------------ modal do jogo

    def game_settings_modal(self, game):
        self._close_overlays()
        win = tk.Toplevel(self.root)
        win.title("Configurações — " + game.name)
        win.configure(bg=UI_BG)
        w_geo, h_geo = 680, 760
        x_geo = max(10, (win.winfo_screenwidth() - w_geo) // 2)
        y_geo = max(10, (win.winfo_screenheight() - h_geo) // 2)
        win.geometry("%dx%d+%d+%d" % (w_geo, h_geo, x_geo, y_geo))
        win.transient(self.root)
        win.resizable(False, False)
        for delay in (150, 600, 2000):
            win.after(delay, lambda: strip_decorations(win.winfo_id()))
        self._game_panel = win
        win.bind("<Destroy>",
                 lambda _e: setattr(self, "_game_panel", None), add="+")
        self._arm_outside_close(win)

        tabs = tk.Frame(win, bg=UI_BG)
        tabs.pack(fill=tk.X, padx=18, pady=(14, 10))
        tab_labels = {}
        for key, label in (("geral", "Geral"), ("pers", "Personalização")):
            lbl = tk.Label(tabs, text=label, bg=UI_BG, fg=UI_MUTED,
                           font=(FONT, 11), padx=12, pady=4, cursor="hand2")
            lbl.pack(side=tk.LEFT, padx=(0, 8))
            tab_labels[key] = lbl
        page_geral = tk.Frame(win, bg=UI_BG)
        page_pers = tk.Frame(win, bg=UI_BG)
        pages = {"geral": page_geral, "pers": page_pers}

        footer = tk.Frame(win, bg=UI_BG)
        footer.pack(side=tk.BOTTOM, fill=tk.X, padx=18, pady=(0, 14))
        rounded_button(footer, "Fechar", win.destroy, width=110, height=34,
                       bg=ACCENT_DARK, fg="#ffffff", bold=True).pack(side=tk.RIGHT)

        def show_tab(key):
            for k, lbl in tab_labels.items():
                active = k == key
                lbl.configure(bg=UI_CARD if active else UI_BG,
                              fg=TEXT if active else UI_MUTED,
                              font=(FONT, 11, "bold" if active else "normal"))
            for k, page in pages.items():
                if k == key:
                    page.pack(fill=tk.BOTH, expand=True, padx=18, pady=(0, 8))
                else:
                    page.pack_forget()

        for key, lbl in tab_labels.items():
            lbl.bind("<Button-1>", lambda _e, k=key: show_tab(k))

        measure = tkfont.Font(family=FONT, size=8)

        def card(page, title):
            frame = tk.Frame(page, bg=UI_SIDE, highlightthickness=1,
                             highlightbackground=UI_BORDER,
                             highlightcolor=UI_BORDER)
            frame.pack(fill=tk.X, pady=(0, 10))
            inner = tk.Frame(frame, bg=UI_SIDE)
            inner.pack(fill=tk.BOTH, expand=True, padx=12, pady=(6, 8))
            tk.Label(inner, text=title, bg=UI_SIDE, fg=TEXT,
                     font=(FONT, 10, "bold")).pack(anchor="w")
            tk.Frame(inner, bg=UI_BORDER, height=1).pack(fill=tk.X, pady=(5, 7))
            return inner

        def path_label(parent, text):
            tk.Label(parent, text=truncate_text(text, 560, measure), bg=UI_SIDE,
                     fg=UI_MUTED, font=(FONT, 8), anchor="w").pack(anchor="w")

        def btn_row(parent):
            row = tk.Frame(parent, bg=UI_SIDE)
            row.pack(anchor="w", pady=(5, 0))
            return row

        # ---------------------------------------------------------- aba Geral
        inner = card(page_geral, "Pasta de tabelas")
        path_label(inner, game.table_dir or "(não associada)")
        row = btn_row(inner)
        rounded_button(row, "Abrir pasta", lambda: self.open_folder(game),
                       width=120, height=30).pack(side=tk.LEFT, padx=(0, 6))
        rounded_button(row, "Escolher pasta",
                       lambda: (self.choose_folder(game), win.destroy()),
                       width=140, height=30).pack(side=tk.LEFT)

        inner = card(page_geral, "Proton")
        path_label(inner, self.store.proton(game.appid)
                   or resolve_proton(game.appid) or "(padrão do Steam)")
        row = btn_row(inner)

        def choose_proton():
            path = filedialog.askopenfilename(
                parent=win, title="Escolher binário proton",
                filetypes=[("Proton", "proton"), ("Todos", "*.*")])
            if path:
                self.store.set_proton(game.appid, path)
                win.destroy()
                self.status("Proton alterado: " + path)

        rounded_button(row, "Alterar Proton", choose_proton,
                       width=140, height=30).pack(side=tk.LEFT, padx=(0, 6))
        rounded_button(row, "Usar padrão",
                       lambda: (self.store.set_proton(game.appid, ""), win.destroy()),
                       width=110, height=30).pack(side=tk.LEFT)

        inner = card(page_geral, "Executável")
        path_label(inner, detect_game_exe(game, self.store) or "(não detectado)")
        row = btn_row(inner)

        def choose_exe():
            path = filedialog.askopenfilename(
                parent=win, title="Escolher executável do jogo",
                filetypes=[("Executáveis", "*.exe"), ("Todos", "*.*")])
            if path:
                self.store.set_exe(game.appid, path)
                game.exe_path = path
                win.destroy()
                self.status("Executável alterado: " + path)

        def open_game_folder():
            folder = game.path
            if folder and os.path.isdir(folder):
                self.open_file(folder)

        rounded_button(row, "Alterar exe", choose_exe,
                       width=120, height=30).pack(side=tk.LEFT, padx=(0, 6))
        rounded_button(row, "Detectar de novo",
                       lambda: (self.store.set_exe(game.appid, ""), win.destroy()),
                       width=140, height=30).pack(side=tk.LEFT, padx=(0, 6))
        rounded_button(row, "Abrir pasta do jogo", open_game_folder,
                       width=170, height=30).pack(side=tk.LEFT)

        inner = card(page_geral, "Inicialização")
        opts = self.store.launch_opts(game.appid)
        no_eac = tk.BooleanVar(value=opts.get("no_eac", True))
        windowed = tk.BooleanVar(value=opts.get("windowed", False))
        for text, var in (("Sem EAC / launcher protegido", no_eac),
                          ("Iniciar em janela (-windowed)", windowed)):
            tk.Checkbutton(inner, text=text, variable=var, bg=UI_SIDE, fg=TEXT,
                           selectcolor=UI_CARD, activebackground=UI_SIDE,
                           activeforeground=TEXT, font=(FONT, 9),
                           borderwidth=0, highlightthickness=0).pack(anchor="w")
        tk.Label(inner, text="Argumentos extras", bg=UI_SIDE, fg=UI_MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(5, 2))
        args_var = tk.StringVar(value=opts.get("args", ""))
        tk.Entry(inner, textvariable=args_var, bg=UI_CARD, fg=TEXT,
                 insertbackground=ACCENT, relief=tk.FLAT, borderwidth=0,
                 highlightthickness=0, font=(FONT, 9), width=60).pack(anchor="w")
        rounded_button(inner, "Salvar opções",
                       lambda: (self.store.set_launch_opts(game.appid, {
                           "no_eac": no_eac.get(), "windowed": windowed.get(),
                           "args": args_var.get()}),
                                win.destroy(),
                                self.status("Opções de inicialização salvas.")),
                       width=140, height=30).pack(anchor="w", pady=(7, 0))

        inner = card(page_geral, "Ocultar jogo")
        tk.Label(inner, text="O jogo sai da Biblioteca e da barra lateral. "
                 "Restaure em Configurações → Jogos ocultos.", bg=UI_SIDE,
                 fg=UI_MUTED, font=(FONT, 8)).pack(anchor="w")
        rounded_button(inner, "Ocultar jogo",
                       lambda: (win.destroy(), self.hide_game(game)),
                       width=140, height=30, fg=PINK).pack(anchor="w", pady=(5, 0))

        # ------------------------------------------------- aba Personalização
        def kind_path(kind):
            if kind == "icon":
                return (custom_art(self.store, game.appid, "icon")
                        or cover_for(game, self.store))
            if kind == "cover":
                return cover_for(game, self.store)
            return hero_for(game, self.store)

        def preview_photo(path, box):
            try:
                img = (Image.open(path).convert("RGBA") if path
                       else Image.new("RGBA", box, (30, 30, 40, 255)))
            except Exception:
                img = Image.new("RGBA", box, (30, 30, 40, 255))
            img = ImageOps.contain(img, box, Image.LANCZOS)
            canvas_img = Image.new("RGBA", box, (0, 0, 0, 0))
            canvas_img.alpha_composite(
                img, ((box[0] - img.width) // 2, (box[1] - img.height) // 2))
            return ImageTk.PhotoImage(canvas_img)

        def dims_of(path):
            try:
                with Image.open(path) as im:
                    return "%dx%dpx" % im.size
            except Exception:
                return ""

        def icon_button(parent, icon, command):
            c = tk.Canvas(parent, width=34, height=28, bg=UI_SIDE,
                          highlightthickness=0, cursor="hand2")
            st = {"hover": False}

            def draw(_e=None):
                c.delete("all")
                fill = HOVER_DARK if st["hover"] else UI_CARD
                c.create_polygon(rounded_points(34, 28, 7), fill=fill,
                                 outline=UI_BORDER)
                ph = self._tinted_icon(icon, (16, 16), (255, 255, 255))
                if ph:
                    c.create_image(17, 14, image=ph, anchor="center")

            c.bind("<Enter>", lambda _e: (st.update(hover=True), draw()))
            c.bind("<Leave>", lambda _e: (st.update(hover=False), draw()))
            c.bind("<Button-1>", lambda _e: command())
            draw()
            return c

        previews = {}

        def refresh_preview(kind):
            preview, dims_lbl, box = previews[kind]
            path = kind_path(kind)
            ph = preview_photo(path, box)
            preview.config(image=ph)
            preview.image = ph
            dims_lbl.config(text=dims_of(path))

        def pick_art(kind):
            path = filedialog.askopenfilename(
                parent=win, title="Imagem — " + kind,
                filetypes=[("Imagens", "*.jpg *.jpeg *.png *.webp"),
                           ("Todos", "*.*")])
            if not path:
                return
            ext = os.path.splitext(path)[1].lower() or ".png"
            target = CACHE / "custom" / ("%s_%s%s" % (game.appid, kind, ext))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            self.store.set_art(game.appid, kind, str(target))
            self.photos.pop("hero_" + game.appid, None)
            self.photos.pop("detail_" + game.appid, None)
            self.photos.pop("card_" + game.appid, None)
            self.build_detail(game)
            self.refresh_grid()
            self.build_installed_rows()
            refresh_preview(kind)
            self.status("Imagem de %s alterada." % kind)

        def restore_art(kind):
            self.store.clear_art_kind(game.appid, kind)
            self.photos.pop("hero_" + game.appid, None)
            self.photos.pop("detail_" + game.appid, None)
            self.photos.pop("card_" + game.appid, None)
            self.build_detail(game)
            self.refresh_grid()
            self.build_installed_rows()
            refresh_preview(kind)
            self.status("Imagem padrão restaurada (%s)." % kind)

        def media_card(parent, kind, title, box):
            inner = card(parent, title)
            btns = tk.Frame(inner, bg=UI_SIDE)
            btns.pack(anchor="w")
            icon_button(btns, "plus", lambda k=kind: pick_art(k)).pack(
                side=tk.LEFT, padx=(0, 6))
            icon_button(btns, "trash", lambda k=kind: restore_art(k)).pack(
                side=tk.LEFT)
            dims_lbl = tk.Label(inner, text="", bg=UI_SIDE, fg=PINK,
                                font=(FONT, 8), anchor="w")
            dims_lbl.pack(anchor="w", pady=(6, 0))
            holder = tk.Frame(inner, bg=UI_SIDE)
            holder.pack(fill=tk.X, pady=(6, 2))
            preview = tk.Label(holder, bg=UI_SIDE)
            preview.pack(anchor="center")
            previews[kind] = (preview, dims_lbl, box)
            refresh_preview(kind)

        cols = tk.Frame(page_pers, bg=UI_BG)
        cols.pack(fill=tk.X)
        left_col = tk.Frame(cols, bg=UI_BG)
        left_col.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        right_col = tk.Frame(cols, bg=UI_BG)
        right_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        media_card(left_col, "icon", "Ícone", (180, 90))
        media_card(left_col, "cover", "Imagem de capa", (140, 200))
        media_card(right_col, "banner", "Imagem de fundo", (300, 120))
        rounded_button(page_pers, "Restaurar tudo",
                       lambda: (self.store.clear_art(game.appid),
                                self.photos.pop("hero_" + game.appid, None),
                                self.photos.pop("detail_" + game.appid, None),
                                self.photos.pop("card_" + game.appid, None),
                                self.build_detail(game), self.refresh_grid(),
                                self.build_installed_rows(),
                                refresh_preview("icon"),
                                refresh_preview("cover"),
                                refresh_preview("banner")),
                       width=150, height=30, fg=UI_MUTED).pack(anchor="w", pady=(2, 0))

        show_tab("geral")


    def reload(self):
        self.games = load_games(self.store)
        for game in self.games:
            game.table_dir = resolve_table_dir(game, self.store)
            game.tables = list_tables(game.table_dir)
        self.by_id = {g.appid: g for g in self.games}
        self.detail_game = None
        for game in self.games:
            game.exe_path = detect_game_exe(game, self.store)
            game.pids = []
        self.side_icons = {}
        self.build_installed_rows()
        self.show_page("library")
        self.refresh_grid()
        Fetcher([g for g in self.games if g.source == "steam"], self.queue).start()
        self.status("Biblioteca recarregada: %d jogos." % len(self.games))

    # ------------------------------------------------------------ Tabelas

    def build_tables(self):
        page = tk.Frame(self.content, bg=PAGE_BG)
        self.pages["tables"] = page
        actions = tk.Frame(page, bg=PAGE_BG)
        actions.pack(fill=tk.X, padx=14, pady=8)
        rounded_button(actions, "Pesquisar no FearLess", self.open_catalog,
                       width=168, fg=ACCENT).pack(side=tk.LEFT)
        rounded_button(actions, "Cadastrar jogo / definir executável",
                       lambda: choose_game(self, self.configure_catalog_game, rounded_button),
                       width=240).pack(side=tk.LEFT, padx=8)
        self.table_rows = tk.Frame(page, bg=PAGE_BG)
        self.table_rows.pack(fill=tk.BOTH, expand=True)

    def open_catalog(self):
        if not hasattr(self, "catalog"):
            self.catalog = Catalog(self, self.content, rounded_button)
            self.pages["catalog"] = self.catalog.win
        self.show_page("catalog")
        self.catalog.entry.focus_set()

    def configure_catalog_game(self, game, title, exe):
        return self.attach_catalog_table(game, title, exe)

    def attach_catalog_table(self, game, title, exe, name=None, data=None):
        record = None
        if game is None:
            appid, record = custom_record(title, exe)
            game = custom_game(Game, appid, record, CONFIG_DIR)
        path = None
        if name is not None:
            folder = game.table_dir or str(Path(self.store.root()) / ("Jogo-" + game.appid))
            path = save_table(folder, name, data)
            self.store.data.setdefault("folders", {})[game.appid] = folder
            # Download não altera automaticamente a tabela de lançamento.
        if record is not None:
            self.store.data.setdefault("custom_games", {})[game.appid] = record
        elif game.source == "custom":
            self.store.data["custom_games"][game.appid]["executable"] = exe
        self.store.set_exe(game.appid, exe)
        self.reload()
        self.show_page("tables")
        return path

    # ------------------------------------------------------------ painel de filtro (estilo captura)

    def _filter_panel(self):
        self._close_overlays()
        win = tk.Toplevel(self.root)
        win.configure(bg=UI_SIDE)
        win.resizable(False, False)
        win.transient(self.root)
        for delay in (150, 600, 2000):
            win.after(delay, lambda: strip_decorations(win.winfo_id()))
        self._filter_win = win
        win.bind("<Destroy>",
                 lambda _e: setattr(self, "_filter_win", None), add="+")
        win.bind("<Escape>", lambda _e: win.destroy())
        body = tk.Frame(win, bg=UI_SIDE, highlightthickness=1,
                        highlightbackground=UI_BORDER, highlightcolor=UI_BORDER)
        body.pack(fill=tk.BOTH, expand=True)
        self._arm_outside_close(win)
        return win, body

    def _filter_place(self, win):
        win.update_idletasks()
        btn = self.filter_btn
        w = 284
        h = win.winfo_reqheight()
        x = btn.winfo_rootx() + btn.winfo_width() - w
        y = btn.winfo_rooty() + btn.winfo_height() + 4
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(4, min(x, sw - w - 4))
        y = max(4, min(y, sh - h - 4))
        win.geometry("%dx%d+%d+%d" % (w, h, x, y))

    def _filter_section(self, body, title):
        tk.Label(body, text=title, bg=UI_SIDE, fg=UI_MUTED,
                 font=(FONT, 8, "bold"), anchor="w").pack(
            fill=tk.X, padx=14, pady=(10, 3))

    def _filter_divider(self, body):
        tk.Frame(body, bg=UI_BORDER, height=1).pack(fill=tk.X, padx=14,
                                                    pady=(8, 2))

    def _filter_row(self, body, label, selected, action):
        row = tk.Frame(body, bg=UI_SIDE)
        row.pack(fill=tk.X, padx=6, pady=1)
        txt = tk.Label(row, text=label, bg=UI_SIDE,
                       fg=TEXT if selected else "#cfcfe0", anchor="w",
                       font=(FONT, 10, "bold" if selected else "normal"),
                       cursor="hand2")
        txt.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 0), pady=5)
        chk = tk.Label(row, text="✓" if selected else "", bg=UI_SIDE, fg=PINK,
                       font=(FONT, 11, "bold"), cursor="hand2")
        chk.pack(side=tk.RIGHT, padx=(0, 12))

        def paint(color, _spec=(row, txt, chk)):
            for widget in _spec:
                widget.configure(bg=color)

        widgets = (row, txt, chk)
        for widget in widgets:
            widget.bind("<Enter>", lambda _e: paint(UI_CARD))
            widget.bind("<Leave>", lambda _e: paint(UI_SIDE))
            widget.bind("<Button-1>", lambda _e, a=action: a())
        return row

    def library_filter_modal(self):
        win, body = self._filter_panel()
        self._filter_section(body, "ORDENAR")

        def choose(key):
            self.library_sort.set("" if self.library_sort.get() == key else key)
            self.refresh_grid()
            self.draw_filter_btn()
            win.destroy()

        for key, label in (("name_az", "Nome (A-Z)"), ("name_za", "Nome (Z-A)"),
                           ("appid_asc", "AppID (menor → maior)"),
                           ("appid_desc", "AppID (maior → menor)")):
            self._filter_row(body, label, self.library_sort.get() == key,
                             lambda k=key: choose(k))
        self._filter_divider(body)
        self._filter_section(body, "MOSTRAR")

        def toggle_tables():
            self.only_tables.set(not self.only_tables.get())
            win.destroy()
            self.library_filter_modal()

        self._filter_row(body, "Só com tabela", self.only_tables.get(),
                         toggle_tables)
        self._filter_divider(body)
        self._filter_row(body, "Limpar filtro",
                         bool(self.library_sort.get() or self.only_tables.get()),
                         lambda: (self.library_sort.set(""),
                                  self.only_tables.set(False),
                                  self.refresh_grid(), self.draw_filter_btn(),
                                  win.destroy()))
        self._filter_row(body, "Atualizar biblioteca", False,
                         lambda: (win.destroy(), self.reload()))
        self._filter_place(win)

    def table_filter_modal(self):
        win, body = self._filter_panel()
        self._filter_section(body, "ORDENAR")

        def choose(key):
            self.table_sort.set("" if self.table_sort.get() == key else key)
            self.refresh_tables()
            self.draw_filter_btn()
            win.destroy()

        for key, label in (("table_az", "Table (A-Z)"), ("table_za", "Table (Z-A)"),
                           ("game_az", "Jogo (A-Z)"), ("game_za", "Jogo (Z-A)")):
            self._filter_row(body, label, self.table_sort.get() == key,
                             lambda k=key: choose(k))
        self._filter_divider(body)
        self._filter_row(body, "Limpar filtro", bool(self.table_sort.get()),
                         lambda: (self.table_sort.set(""), self.refresh_tables(),
                                  self.draw_filter_btn(), win.destroy()))
        self._filter_place(win)

    def refresh_tables(self):
        if not hasattr(self, "table_rows"):
            return
        for child in list(self.table_rows.winfo_children()):
            child.destroy()
        rows = all_tables(self.store, self.games)
        term = normalize(self.table_search.get())
        if term:
            rows = [r for r in rows
                    if term in normalize(os.path.basename(r[2])) or
                    term in normalize(r[1])]
        sort = self.table_sort.get()
        if sort == "table_az":
            rows.sort(key=lambda r: os.path.basename(r[2]).lower())
        elif sort == "table_za":
            rows.sort(key=lambda r: os.path.basename(r[2]).lower(), reverse=True)
        elif sort == "game_az":
            rows.sort(key=lambda r: r[1].lower())
        elif sort == "game_za":
            rows.sort(key=lambda r: r[1].lower(), reverse=True)
        measure = tkfont.Font(family=FONT, size=8)
        for game, label, table in rows:
            card, inner = round_card(self.table_rows, 700, 66, radius=10)
            card.pack(fill=tk.X, pady=(0, 7))
            if game:
                cmd = lambda g=game, p=table: (
                    self.store.set_selected(g.appid, p),
                    self.open_detail(g),
                    self.launch(g, True, True))
                text, action_bg = "Abrir jogo", ACCENT_DARK
            else:
                cmd = lambda p=table: self.open_file(os.path.dirname(p))
                text, action_bg = "Ver pasta", UI_BORDER
            rounded_button(inner, text, cmd, width=100, height=30,
                           bg=action_bg, fg="#ffffff" if game else TEXT,
                           bold=bool(game)).pack(side=tk.RIGHT, padx=10)
            status = "Instalado" if game else "Não Instalado"
            detail = truncate_text("%s  •  %s  •  %s" % (label, status, table),
                                   530, measure)
            tk.Label(inner, text=os.path.basename(table), bg=UI_CARD, fg=TEXT,
                     font=(FONT, 10, "bold"), cursor="hand2").pack(
                anchor="w", padx=(10, 0))
            tk.Label(inner, text=detail, bg=UI_CARD, fg=UI_MUTED,
                     font=(FONT, 8), cursor="hand2").pack(anchor="w", padx=(10, 0))
        if not rows:
            tk.Label(self.table_rows, text="Nenhuma cheat table encontrada.",
                     bg=PAGE_BG, fg=UI_MUTED, font=(FONT, 11)).pack(pady=24)
        self.root.after(40, self.sync_scroll)

    # ------------------------------------------------------------ Configurações

    def build_settings(self):
        page = tk.Frame(self.content, bg=PAGE_BG)
        self.pages["settings"] = page
        tk.Label(page, text="Configurações", bg=PAGE_BG, fg=TEXT,
                 font=(FONT, 18, "bold")).pack(anchor="w", pady=(0, 16))
        card, inner = round_card(page, 640, 340)
        card.pack(anchor="w")
        measure = tkfont.Font(family=FONT, size=9)
        tk.Label(inner, text="Caminhos", bg=UI_CARD, fg=ACCENT,
                 font=(FONT, 12, "bold")).pack(anchor="w", pady=(6, 12))
        tk.Label(inner, text="Pasta das cheat tables", bg=UI_CARD, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        self.root_var = tk.StringVar(value=self.store.root())
        tk.Entry(inner, textvariable=self.root_var, bg=UI_BORDER, fg=TEXT,
                 insertbackground=ACCENT, relief=tk.FLAT, borderwidth=0,
                 highlightthickness=0, font=(FONT, 9), width=66).pack(
            anchor="w", pady=(3, 4))
        root_btns = tk.Frame(inner, bg=UI_CARD)
        root_btns.pack(anchor="w")

        def choose_root():
            path = filedialog.askdirectory(parent=self.root,
                                           title="Pasta das cheat tables",
                                           initialdir=self.store.root())
            if path:
                self.root_var.set(path)
                self.store.set_root(path)
                self.reload()
                self.status("Pasta das cheat tables: " + path)

        rounded_button(root_btns, "Alterar pasta", choose_root,
                       width=120, height=30).pack(side=tk.LEFT, padx=(0, 6))
        rounded_button(root_btns, "Abrir pasta",
                       lambda: self.open_file(self.store.root()),
                       width=110, height=30).pack(side=tk.LEFT)
        tk.Label(inner, text="Launch: integrado ao Control (Python + Proton) — "
                 "não depende mais de ce.sh", bg=UI_CARD, fg=UI_MUTED,
                 font=(FONT, 8)).pack(anchor="w", pady=(6, 0))
        for label, value in (("Cache", str(CACHE)), ("Config", str(CONFIG_FILE))):
            tk.Label(inner, text=truncate_text(value, 580, measure), bg=UI_CARD,
                     fg=UI_MUTED, font=(FONT, 8)).pack(anchor="w")
        tk.Frame(inner, bg=UI_BORDER, height=1).pack(fill=tk.X, pady=10)
        delay_row = tk.Frame(inner, bg=UI_CARD)
        delay_row.pack(anchor="w")
        tk.Label(delay_row, text="Cheat Engine delay", bg=UI_CARD, fg=TEXT,
                 font=(FONT, 10)).pack(side=tk.LEFT)
        self.delay_var = tk.StringVar(value=str(self.store.delay()))
        tk.Spinbox(delay_row, from_=0, to=120, width=5, textvariable=self.delay_var,
                   bg=UI_BORDER, fg=TEXT, buttonbackground=UI_CARD,
                   relief=tk.FLAT, borderwidth=0, highlightthickness=0,
                   font=(FONT, 10),
                   command=lambda: self.store.set_delay(self.delay_var.get())).pack(
            side=tk.LEFT, padx=6)
        tk.Label(delay_row, text="s", bg=UI_CARD, fg=UI_MUTED,
                 font=(FONT, 10)).pack(side=tk.LEFT)
        self.delay_var.trace_add("write",
                                 lambda *_: self.store.set_delay(self.delay_var.get()))

        actions = tk.Frame(page, bg=PAGE_BG)
        actions.pack(anchor="w", pady=(14, 0))
        for text, cmd in (("Abrir log", lambda: self.open_file(str(LOG_FILE))),
                          ("Recarregar biblioteca", self.reload)):
            rounded_button(actions, text, cmd, width=160, height=34).pack(anchor="w", pady=(0, 8))

        tk.Label(page, text="Jogos ocultos", bg=PAGE_BG, fg=TEXT,
                 font=(FONT, 14, "bold")).pack(anchor="w", pady=(20, 8))
        hidden_games = [g for g in self.games if g.appid in self.hidden]
        if not hidden_games:
            tk.Label(page, text="Nenhum jogo oculto.", bg=PAGE_BG,
                     fg=UI_MUTED, font=(FONT, 10)).pack(anchor="w")
        for game in hidden_games:
            row = tk.Frame(page, bg=PAGE_BG)
            row.pack(fill=tk.X, pady=(0, 6))
            tk.Label(row, text=game.name, bg=PAGE_BG, fg=TEXT,
                     font=(FONT, 10)).pack(side=tk.LEFT)
            rounded_button(row, "Mostrar",
                           lambda g=game: self.unhide_game(g),
                           width=90, height=28).pack(side=tk.RIGHT)


def main():
    root = tk.Tk()
    root.withdraw()
    ControlApp(root)
    strip_decorations(root.winfo_id())
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
