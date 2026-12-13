#!/usr/bin/env bash
# Baixa os sidecars GPL usados pelo Control Launcher.
# Requer: gh (GitHub CLI), rustc (para o target triple) ou arquitetura x86_64.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
dest="$here/src-tauri/binaries"
mkdir -p "$dest"

triple="x86_64-unknown-linux-gnu"
if command -v rustc >/dev/null 2>&1; then
  triple="$(rustc -vV | sed -n 's/^host: //p')"
fi

echo "Baixando Legendary..."
gh release download 0.21.1 -R legendary-gl/legendary \
  -p legendary_linux_x64 -O "$dest/legendary-$triple" --clobber

echo "Baixando gogdl..."
gh release download v1.4.1 -R Heroic-Games-Launcher/heroic-gogdl \
  -p gogdl_linux_x86_64 -O "$dest/gogdl-$triple" --clobber

chmod +x "$dest/legendary-$triple" "$dest/gogdl-$triple"
echo "Pronto: $dest"
