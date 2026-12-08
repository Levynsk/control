#!/usr/bin/env bash
# Gera Control.AppImage reaproveitando o runtime Python/Tkinter/PIL do CS2 Control.
set -euo pipefail

HERE="$(dirname "$(readlink -f "$0")")"
BUILD="${BUILD_DIR:-/tmp/opencode/control-build}"
BASE="$BUILD/squashfs-root"
APPDIR="$BUILD/AppDir"
TOOL="$BUILD/appimagetool.AppImage"
CS2="/home/levynsk/Documentos/Cheat Tables/Games/Counter-Strike Global Offensive/Hack/CS2-Control.AppImage"
OUT="${OUTPUT:-/home/levynsk/Documentos/Cheat Tables/Control.AppImage}"

if [ ! -d "$BASE/usr" ]; then
	mkdir -p "$BUILD"
	(cd "$BUILD" && "$CS2" --appimage-extract >/dev/null)
fi
if [ ! -x "$TOOL" ]; then
	curl -sSL -o "$TOOL" \
		'https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage'
	chmod +x "$TOOL"
fi

rm -rf "$APPDIR"
cp -a "$BASE" "$APPDIR"
rm -rf "$APPDIR/usr/share/cs2h" \
	"$APPDIR/usr/share/applications/cs2h.desktop" \
	"$APPDIR/usr/share/icons/hicolor/256x256/apps/cs2h.png"

# O runtime do CS2 não incluía o ImageTk (necessário para mostrar capas)
PIL_DIR="$APPDIR/usr/lib/python3/dist-packages/PIL"
cp /usr/lib/python3/dist-packages/PIL/ImageTk.py "$PIL_DIR/" 2>/dev/null || true
cp /usr/lib/python3/dist-packages/PIL/_imagingtk*.so "$PIL_DIR/" 2>/dev/null || true

mkdir -p "$APPDIR/usr/share/control"
cp "$HERE/control.py" "$APPDIR/usr/share/control/"
cp -a "$HERE/control_app" "$APPDIR/usr/share/control/"
cp "$HERE/control.png" "$APPDIR/usr/share/control/"
if [ -d "$HERE/icons" ]; then
	cp -a "$HERE/icons" "$APPDIR/usr/share/control/"
fi
cp "$HERE/control.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/control.png"
cp "$HERE/control.desktop" "$APPDIR/usr/share/applications/"

cat >"$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export APPDIR="$HERE"
export PATH="$HERE/usr/bin:$PATH"
export PYTHONHOME="$HERE/usr"
export PYTHONPATH="$HERE/usr/lib/python3/dist-packages:$HERE/usr/lib/python3.12/site-packages:$HERE/usr/lib/python3.12"
export LD_LIBRARY_PATH="$HERE/usr/lib/x86_64-linux-gnu:$HERE/lib/x86_64-linux-gnu:$HERE/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TCL_LIBRARY="$HERE/usr/share/tcltk/tcl8.6"
export TK_LIBRARY="$HERE/usr/lib/tcltk/x86_64-linux-gnu/tk8.6"
export TKPATH="$TK_LIBRARY"
export GSETTINGS_SCHEMA_DIR="$HERE/usr/share/glib-2.0/schemas"
export GI_TYPELIB_PATH="$HERE/usr/lib/x86_64-linux-gnu/girepository-1.0"
export XDG_DATA_DIRS="$HERE/usr/share:${XDG_DATA_DIRS}"
export GDK_PIXBUF_MODULE_FILE="$HERE/usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders.cache"
export GDK_PIXBUF_MODULEDIR="$HERE/usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders"
export GTK_EXE_PREFIX="$HERE/usr"
export GTK_DATA_PREFIX="$HERE/usr"
exec "$HERE/usr/bin/python3" "$HERE/usr/share/control/control.py" "$@"
EOF
chmod +x "$APPDIR/AppRun"
ln -sf usr/share/icons/hicolor/256x256/apps/control.png "$APPDIR/.DirIcon"

rm -f "$OUT"
APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" "$APPDIR" "$OUT"
chmod +x "$OUT"
printf 'AppImage pronto: %s\n' "$OUT"
