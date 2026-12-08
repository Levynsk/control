#!/usr/bin/env python3
"""Gera library-data.js para o protótipo do Control a partir das bibliotecas reais.

Fontes:
  - Steam: libraryfolders.vdf + appmanifest_*.acf (metadados via Steam Store API, com cache)
  - PS2: ISOs do PCSX2 (padrão /mnt/sda1/home/Games/PCSX2)
  - PS4: shadPS4 (troféus, cheats, tempo de jogo)
  - Arte local: art/ extraído da biblioteca do Playnite

Uso: python3 scripts/scan-library.py [--out prototipo-mythos/library-data.js]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
APP = Path(__file__).resolve().parent.parent
OUT_DEFAULT = APP / "web" / "library-data.js"
CACHE = APP / "scripts" / ".cache"

STEAM_BASES = [
    HOME / ".steam" / "steam",
    HOME / ".steam" / "debian-installation",
    HOME / ".local" / "share" / "Steam",
    HOME / "SteamLibrary",
]
TOOL_WORDS = re.compile(
    r"(proton|runtime|redistributable|steamworks|sdk|easyanticheat|battleye|"
    r"steam linux runtime|steamvr|wallpaper engine)", re.I
)
PS2_DIR = Path(os.environ.get("CONTROL_PS2_DIR", "/mnt/sda1/home/Games/PCSX2"))
PS4_DIRS = [
    Path(os.environ.get("CONTROL_PS4_DIR", "/mnt/sda1/home/Games/shadPS4")),
    HOME / "Games" / "shadPS4",
]
SHADPS4_DATA = HOME / ".local" / "share" / "shadPS4"

ART = APP / "web" / "art"
ART_MAP = {
    "onimusha i: warlords": "onimusha-1",
    "onimusha ii: samurai's destiny": "onimusha-2",
    "onimusha iii: demon siege": "onimusha-3",
    "onimusha iv: dawn of dreams": "onimusha-4",
    "bloodborne": "bloodborne",
    "shadow of the colossus": "shadow-colossus",
}
KNOWN_META = {
    "bloodborne": {
        "desc": "Enfrente seus pesadelos enquanto busca respostas na antiga cidade de Yharnam, amaldiçoada por uma doença epidêmica que se espalha pelas ruas como fogo.",
        "genres": ["Aventura", "RPG", "Ação"], "dev": "FromSoftware",
        "pub": "Sony Computer Entertainment", "year": "2015",
    },
    "onimusha i warlords": {
        "desc": "Um samurai precisa deter o exército de demônios que assola o Japão feudal.",
        "genres": ["Aventura", "Ação"], "dev": "Capcom", "pub": "Capcom", "year": "2001",
    },
    "onimusha ii samurai s destiny": {
        "desc": "A continuação da saga Onimusha, com novos poderes e cenários do Japão feudal.",
        "genres": ["Aventura", "Ação"], "dev": "Capcom", "pub": "Capcom", "year": "2002",
    },
    "onimusha iii demon siege": {
        "desc": "A terceira parte da saga, com combate aprimorado e novos personagens.",
        "genres": ["Aventura", "Ação"], "dev": "Capcom", "pub": "Capcom", "year": "2004",
    },
    "onimusha iv dawn of dreams": {
        "desc": "A conclusão da saga Onimusha, ambientada anos depois dos eventos anteriores.",
        "genres": ["Aventura", "Ação"], "dev": "Capcom", "pub": "Capcom", "year": "2006",
    },
    "shadow of the colossus": {
        "desc": "Um jovem percorre terras proibidas para derrotar dezesseis colossos e trazer de volta a pessoa amada.",
        "genres": ["Aventura", "Ação"], "dev": "Team Ico", "pub": "Sony Computer Entertainment", "year": "2005",
    },
}


def known_meta(name: str) -> dict:
    return KNOWN_META.get(normalize(name), {})


# ---------------------------------------------------------------- utilidades
def normalize(text: str) -> str:
    text = text.lower().replace("–", "-").replace("—", "-")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def human_size(num: int | float) -> str:
    if not num:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            value = num if unit == "B" else num
            return (f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}".replace(".", ","))
        num /= 1024
    return "—"


def human_time(seconds: int) -> str:
    if not seconds:
        return "—"
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    if h:
        return f"{h}h {m:02d}m"
    return f"{m} min" if m else f"{seconds} s"


def dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def art_for(name: str) -> dict:
    key = normalize(name)
    slug = next((v for k, v in ART_MAP.items() if normalize(k) == key), None)
    if not slug:
        return {}
    out = {}
    for kind in ("cover", "hero", "icon"):
        for ext in (".png", ".jpg", ".jpeg", ".ico"):
            f = ART / f"{slug}-{kind}{ext}"
            if f.exists():
                out[kind] = f"art/{f.name}"
                break
    return out


def colors_from(path: Path) -> tuple[str, str]:
    try:
        from PIL import Image
        im = Image.open(path).convert("RGB").resize((1, 1))
        r, g, b = im.getpixel((0, 0))
    except Exception:
        r, g, b = 60, 30, 70
    c1 = f"#{r:02x}{g:02x}{b:02x}"
    c2 = f"#{int(r*.35):02x}{int(g*.35):02x}{int(b*.35):02x}"
    return c1, c2


# -------------------------------------------------------------------- Steam
def steam_libraries() -> list[Path]:
    libs: list[Path] = []
    for base in STEAM_BASES:
        vdf = base / "steamapps" / "libraryfolders.vdf"
        if base.exists() and base not in libs:
            libs.append(base)
        if not vdf.exists():
            continue
        for path in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(errors="ignore")):
            p = Path(path)
            if p.exists() and p not in libs:
                libs.append(p)
    return libs


def acf_fields(text: str) -> dict:
    return dict(re.findall(r'"([^"]+)"\s+"([^"]*)"', text))


META_VERSION = 3
PUBLISHER_FIX = {"NC": "NCSOFT"}


def steam_meta(appid: str) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE / f"steam-{appid}.json"
    if cache_file.exists() and time.time() - cache_file.stat().st_mtime < 7 * 86400:
        try:
            cached = json.loads(cache_file.read_text())
            if cached.get("__v") == META_VERSION:
                return cached
        except Exception:
            pass
    url = f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=br&l=portuguese"
    try:
        with urllib.request.urlopen(url, timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        data = payload.get(appid, {}).get("data") or {}
        fix = lambda names: ", ".join(PUBLISHER_FIX.get(n, n) for n in (names or []))
        meta = {
            "desc": re.sub(r"<[^>]+>", "", data.get("short_description") or "").strip(),
            "genres": [g.get("description") for g in data.get("genres", []) if g.get("description")],
            "dev": fix(data.get("developers")),
            "pub": fix(data.get("publishers")),
            "year": (data.get("release_date") or {}).get("date", "")[-4:],
            "header_image": data.get("header_image") or "",
            "background": data.get("background_raw") or data.get("background") or "",
            "capsule": data.get("capsule_image") or "",
            "__v": META_VERSION,
        }
        cache_file.write_text(json.dumps(meta, ensure_ascii=False))
        return meta
    except Exception as exc:
        print(f"  aviso: Steam API falhou para {appid}: {exc}", file=sys.stderr)
        return {}


def url_exists(url: str) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=8) as resp:
            return 200 <= getattr(resp, "status", 200) < 400
    except Exception:
        return False


def steam_local_assets(appid: str) -> dict:
    files: dict = {}
    for base in STEAM_BASES:
        folder = base / "appcache" / "librarycache" / appid
        if folder.is_dir():
            for f in folder.iterdir():
                if f.is_file():
                    files.setdefault(f.name, f)
    return files


def download(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, dest.open("wb") as out:
            shutil.copyfileobj(resp, out)
        return dest.stat().st_size > 0
    except Exception:
        return False


def make_steam_cover(appid: str, background: Path, header: Path | None, title: str) -> str:
    from PIL import Image, ImageDraw, ImageFont
    image = Image.open(background).convert("RGBA")
    w, h = image.size
    scale = max(600 / w, 900 / h)
    image = image.resize((int(w * scale) + 1, int(h * scale) + 1), Image.LANCZOS)
    left, top = (image.width - 600) // 2, (image.height - 900) // 2
    image = image.crop((left, top, left + 600, top + 900))
    image = Image.alpha_composite(image, Image.new("RGBA", (600, 900), (8, 6, 12, 190)))
    draw = ImageDraw.Draw(image)
    if header and header.exists():
        mark = Image.open(header).convert("RGBA")
        mark.thumbnail((520, 240), Image.LANCZOS)
        image.alpha_composite(mark, ((600 - mark.width) // 2, 360))
    font_path = next((p for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    ) if Path(p).exists()), None)
    font = ImageFont.truetype(font_path, 42) if font_path else ImageFont.load_default()
    lines, word = [], ""
    for part in title.split():
        if draw.textlength((word + " " + part).strip(), font=font) > 520 and word:
            lines.append(word); word = part
        else:
            word = (word + " " + part).strip()
    lines.append(word)
    y = 640
    for line in lines[:2]:
        tw = draw.textlength(line, font=font)
        draw.text(((600 - tw) / 2, y), line, font=font, fill=(240, 232, 246, 255))
        y += 52
    dest = ART / f"steam-{appid}-cover.jpg"
    image.convert("RGB").save(dest, quality=88)
    return f"art/{dest.name}"


def steam_games(ham_cache: dict) -> list[dict]:
    games, seen = [], set()
    for lib in steam_libraries():
        for acf in sorted((lib / "steamapps").glob("appmanifest_*.acf")):
            appid = re.search(r"(\d+)", acf.name).group(1)
            if appid in seen:
                continue
            fields = acf_fields(acf.read_text(errors="ignore"))
            name = fields.get("name", "").replace("™", "").replace("®", "").strip()
            if not name or TOOL_WORDS.search(name):
                continue
            seen.add(appid)
            counts = ham_cache.get(appid, {})
            meta = steam_meta(appid)
            cdn = lambda kind: f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{kind}"
            art = {
                "cover": cdn("library_600x900.jpg"),
                "hero": meta.get("background") or cdn("library_hero.jpg"),
                "header": meta.get("header_image") or cdn("header.jpg"),
                "icon": cdn("logo.png"),
            }
            if not url_exists(art["cover"]):
                CACHE.mkdir(parents=True, exist_ok=True)
                bg, hd = CACHE / f"cover-bg-{appid}", CACHE / f"cover-header-{appid}"
                if download(art["hero"], bg):
                    has_header = download(art["header"], hd)
                    art["cover"] = make_steam_cover(appid, bg, hd if has_header else None, name)
            c1, c2 = "#2a2038", "#0d0812"
            games.append({
                "id": f"steam://{appid}", "appid": appid, "name": name,
                "source": "steam", "platform": "PC", "label": "Steam",
                "size": human_size(int(fields.get("SizeOnDisk") or 0)),
                "played": "—",
                "current": int(counts.get("achievements_current") or 0),
                "total": int(counts.get("achievements_total") or 0),
                "desc": meta.get("desc") or "",
                "genres": meta.get("genres") or [],
                "features": ["Single Player"],
                "dev": meta.get("dev") or "—", "pub": meta.get("pub") or "—",
                "year": meta.get("year") or "—",
                "installed": True, "attachments": [],
                "c1": c1, "c2": c2, **art,
            })
    return games


# ---------------------------------------------------------------------- PS2
def ps2_serial(iso: Path) -> str | None:
    try:
        with iso.open("rb") as fh:
            head = fh.read(4 * 1024 * 1024)
        m = re.search(rb"\b([A-Z]{4})[_-](\d{3})\.(\d{2})\b", head)
        if m:
            return f"{m.group(1).decode()}-{m.group(2).decode()}{m.group(3).decode()}"
    except OSError:
        pass
    return None


def ps2_playtimes() -> dict[str, int]:
    ini = HOME / ".var/app/net.pcsx2.PCSX2/config/PCSX2/inis/playtime.dat"
    out = {}
    if ini.exists():
        for line in ini.read_text(errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                out[parts[0].upper()] = int(parts[1])
    return out


PS2_NAMES = {
    "onimusha warlords": "Onimusha I: Warlords",
    "onimusha 2 samurai s destiny": "Onimusha II: Samurai's Destiny",
    "onimusha 3 demon siege": "Onimusha III: Demon Siege",
    "onimusha dawn of dreams": "Onimusha IV: Dawn of Dreams",
    "shadow of the colossus": "Shadow of the Colossus",
}


def ps2_games() -> list[dict]:
    if not PS2_DIR.exists():
        return []
    playtime = ps2_playtimes()
    games: dict[str, dict] = {}
    for iso in sorted(PS2_DIR.glob("*.iso")):
        base = re.sub(r"\((USA|Europe|Japan|Disc \d)[^)]*\)", "", iso.stem).strip(" -")
        key = normalize(base)
        disc = re.search(r"Disc (\d)", iso.stem)
        if key in games:
            games[key]["discs"] = games[key].get("discs", 1) + 1
            continue
        name = PS2_NAMES.get(key) or base.replace(" - ", ": ")
        serial = ps2_serial(iso)
        art = art_for(name)
        km = known_meta(name)
        c1, c2 = colors_from(ART / art["cover"]) if art.get("cover") else ("#3a2a12", "#120d05")
        games[key] = {
            "id": f"pcsx2://{serial or key.replace(' ', '-')}",
            "name": name, "source": "local", "platform": "PS2", "label": "PCSX2",
            "size": human_size(iso.stat().st_size),
            "played": human_time(playtime.get(serial or "", 0)),
            "current": 0, "total": 0,
            "desc": km.get("desc") or f"Jogo de PlayStation 2 detectado em {iso.parent}.",
            "genres": km.get("genres") or [], "features": ["Emulado no PCSX2"],
            "dev": km.get("dev") or "—", "pub": km.get("pub") or "—", "year": km.get("year") or "—",
            "installed": True, "attachments": [], "discs": 1 if not disc else 1,
            "c1": c1, "c2": c2, **art,
        }
    return list(games.values())


# ---------------------------------------------------------------------- PS4
def ps4_progress() -> tuple[str, dict[str, dict]]:
    """Retorna (uid, {trophy_id: {unlocked, ts}})."""
    best_uid, best = "1000", {}
    for xml in sorted((SHADPS4_DATA / "home").glob("*/trophy/*.xml")):
        try:
            text = xml.read_text(errors="replace")
        except OSError:
            continue
        entries = {}
        for m in re.finditer(r'<trophy[^>]*\bid="(\d+)"[^>]*?/?>', text):
            tag = m.group(0)
            if 'unlockstate="true"' in tag:
                ts = re.search(r'timestamp="(\d+)"', tag)
                entries[m.group(1)] = {"unlocked": True, "ts": int(ts.group(1)) if ts else 0}
        if len(entries) > len(best):
            best, best_uid = entries, xml.parent.parent.name
    return best_uid, best


def ps4_trophies(file: Path, progress: dict) -> tuple[str, list[dict]]:
    text = re.sub(r"<!--.*?-->", "", file.read_text(errors="replace"), flags=re.S)
    title = re.search(r"<title-name>(.*?)</title-name>", text)
    return (title.group(1) if title else file.stem), text


def ps4_games() -> list[dict]:
    trophy_root = SHADPS4_DATA / "trophy"
    if not trophy_root.exists():
        return []
    _uid, progress = ps4_progress()
    playtimes = {}
    pt = SHADPS4_DATA / "play_time.txt"
    if pt.exists():
        for line in pt.read_text(errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and ":" in parts[1]:
                h, m, s = (int(x) for x in parts[1].split(":"))
                playtimes[parts[0]] = h * 3600 + m * 60 + s
    cheats = {}
    for cheat in (SHADPS4_DATA / "cheats").glob("*.json"):
        try:
            data = json.loads(cheat.read_text(errors="replace"))
        except Exception:
            continue
        cheats[normalize(data.get("name", ""))] = data
    games = []
    for trophy_dir in sorted(trophy_root.glob("NPWR*")):
        xmls = sorted((trophy_dir / "Xml").glob("TROP_*.XML"))
        if not xmls:
            continue
        name, _text = ps4_trophies(xmls[0], progress)
        ids = []
        for xml in xmls:
            ids += re.findall(r'<trophy id="(\d+)"[^>]*ttype="([PSGB])"', xml.read_text(errors="replace"))
        ids = list(dict.fromkeys(ids))
        unlocked = sum(1 for tid, _t in ids if progress.get(tid, {}).get("unlocked"))
        cheat = cheats.get(normalize(name))
        cusa = (cheat or {}).get("id") or trophy_dir.name
        played = playtimes.get(cusa, 0)
        attachments = []
        if cheat:
            attachments.append({
                "kind": "CHEAT",
                "name": f"shadPS4 — cheats ({cheat.get('version', '')})".strip(),
                "sub": f"{len(cheat.get('mods', []))} mods · {cusa}",
            })
        patch_index = SHADPS4_DATA / "patches" / "shadPS4" / "files.json"
        if patch_index.exists():
            try:
                for file_name, cusa_ids in json.loads(patch_index.read_text()).items():
                    if cusa in cusa_ids:
                        attachments.append({"kind": "PATCH", "name": Path(file_name).stem, "sub": f"patches/shadPS4/{file_name}"})
            except Exception:
                pass
        for xml in (SHADPS4_DATA / "patches").glob("*/*.xml"):
            if xml.parent.name == "shadPS4":
                continue
            try:
                if cusa in xml.read_text(errors="ignore"):
                    attachments.append({"kind": "PATCH", "name": xml.stem, "sub": str(xml.parent.relative_to(SHADPS4_DATA))})
            except OSError:
                pass
        seen_att = set()
        attachments = [a for a in attachments if not (a["name"] in seen_att or seen_att.add(a["name"]))]
        install = next((d for root in PS4_DIRS if root.exists() for d in root.rglob(cusa) if d.is_dir()), None)
        art = art_for(name)
        km = known_meta(name)
        c1, c2 = colors_from(ART / art["cover"]) if art.get("cover") else ("#3a0d26", "#120711")
        games.append({
            "id": f"shadps4://{cusa}", "name": name, "source": "shadps4", "platform": "PS4", "label": "shadPS4",
            "size": human_size(dir_size(install)) if install else "—",
            "played": human_time(played),
            "current": unlocked, "total": len(ids),
            "desc": km.get("desc") or "", "genres": km.get("genres") or [], "features": ["Emulado no shadPS4"],
            "dev": km.get("dev") or "—", "pub": km.get("pub") or "—", "year": km.get("year") or "—",
            "installed": True, "attachments": attachments,
            "trophySet": trophy_dir.name, "c1": c1, "c2": c2, **art,
        })
    return games


# --------------------------------------------------------------------- saída
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    args = ap.parse_args()

    ham_cache = {}
    ham_cache_file = HOME / ".local/share/com.project.ham/cache.json"
    if ham_cache_file.exists():
        try:
            ham_cache = json.loads(ham_cache_file.read_text()).get("games", {})
        except Exception:
            pass

    games = []
    games += steam_games(ham_cache)
    games += ps2_games()
    games += ps4_games()
    games.sort(key=lambda g: (g["platform"] != "PC", normalize(g["name"])))

    payload = (
        "// Gerado por scripts/scan-library.py — não editar à mão.\n"
        "// Fontes: Steam, PCSX2 e shadPS4 desta máquina.\n"
        f"// Gerado em {time.strftime('%Y-%m-%d %H:%M')}\n"
        "window.CONTROL_LIBRARY = " + json.dumps(games, ensure_ascii=False, indent=2) + ";\n"
    )
    Path(args.out).write_text(payload, encoding="utf-8")
    print(f"{len(games)} jogos gravados em {args.out}")
    for g in games:
        print(f"  {g['platform']:4} {g['name']}  ({g['label']})  {g['current']}/{g['total']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
