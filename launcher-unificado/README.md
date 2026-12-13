# Control Launcher (alpha)

Launcher de jogos unificado com gerenciamento de conquistas, construído em
**Tauri v2 + Rust** com frontend em **HTML/CSS/JS puro**. A interface é inspirada
no tema **Mythos** do Playnite, com a paleta roxo/rosa do Control.

> **Status: alpha (v0.1.0).** O shell, a biblioteca, as contas e a leitura de
> conquistas funcionam; download/instalação, launch e edição de conquistas em
> todas as plataformas ainda estão no roadmap abaixo.

## O que já funciona

- Biblioteca unificada com detecção local em runtime: Steam, Epic (`.egstore`),
  GOG (`goggame-*.info`), PS2 (ISOs do PCSX2) e shadPS4.
- Importação de contas: Steam (API key + SteamID), Epic (Legendary), GOG (gogdl).
- Contas começam **desconectadas**; conexão e importação são manuais.
- Página de conquistas com filtros, busca, ordenação por raridade e datas.
- Conquistas da Steam via Steam Web API (com % global de jogadores).
- Troféus do shadPS4, incluindo edição local com backup (desativada por padrão).
- 14 temas, keyring universal do sistema, AppImage Linux x86_64.

## Planos / Roadmap

| Fase | Escopo | Estado |
|---|---|---|
| **F0** | Shell Tauri, layout Mythos, temas, keyring | ✅ |
| **F1** | Contas e importação de biblioteca (Steam, Epic, GOG) | ✅ |
| **F2** | Detecção local em runtime (Steam/Epic/GOG/PS2/shadPS4) | ✅ |
| **F3** | Conquistas: leitura Steam + shadPS4, filtros e resumo | 🚧 |
| **F4** | Edição de conquistas em todas as plataformas + scheduler Steam | 🚧 |
| **F5** | Download/instalação/atualização/desinstalação pela launcher | ⏳ |
| **F6** | Abrir/jogar, tracking de processo, tempo de jogo, Cheat Engine | ⏳ |
| **F7** | Exportar, backup/restore, saves na nuvem | ⏳ |
| **F8** | Polimento, testes, empacotamento estável | ⏳ |

Próximos passos detalhados:

- **Downloads**: fila com progresso, cancelar/retomar; Epic via Legendary
  (`install/update/repair/uninstall`), GOG via gogdl (`download/update/repair`),
  Steam via cliente (`steam://install/<appid>`).
- **Abrir/jogar**: Steam via cliente, Epic via Legendary, GOG via gogdl, jogos
  locais com Proton, PS2 via PCSX2 e PS4 via shadPS4; tracking de processo,
  pausar/parar e tempo de jogo.
- **Conquistas**: portar os provedores do HAM (Steam, RetroAchievements, Xbox,
  Hydra), exportar `.ham`-style e backup/restore. A edição da Steam usa um
  scheduler (a Steam não aceita data retroativa).
- **Mais contas**: RetroAchievements, shadnet, Xbox, Amazon Games.

O plano técnico completo está em [`docs/PLANO-INTEGRACAO.md`](docs/PLANO-INTEGRACAO.md)
e os bugs/pendências em [`docs/BUGS-REVIEW.md`](docs/BUGS-REVIEW.md).

## Estrutura

```text
launcher-unificado/
├── web/                 # interface (HTML/CSS/JS)
├── src-tauri/           # backend Rust (keyring, sidecars, conquistas)
├── scripts/             # scan-library.py e fetch-sidecars.sh
├── docs/                # plano e revisão de bugs
├── package.json
└── bun.lock
```

## Rodar a interface

```bash
cd web && python3 -m http.server 8080
# abra http://localhost:8080
```

## Gerar a biblioteca local

```bash
python3 scripts/scan-library.py
```

Detecta Steam, PS2 (PCSX2), shadPS4 e arte local, gravando `web/library-data.js`
(gerado e ignorado pelo git, pois contém a sua biblioteca).

## Build do AppImage

Requisitos: Bun, Rust stable, WebKitGTK 4.1, GTK 3 e os sidecars.

```bash
scripts/fetch-sidecars.sh     # baixa Legendary e gogdl para src-tauri/binaries/
bun install
bun run build                # tauri build --bundles appimage
```

O bundle sai em `src-tauri/target/release/bundle/appimage/`.

## Contas e privacidade

- Nada é conectado automaticamente: cada conta precisa do clique em "Conectar".
- Segredos (API keys, tokens) ficam no **keyring do sistema** (`com.levynsk.control`),
  exposto também para outras áreas do app via `window.controlSecrets`.
- Steam: API key + SteamID (OpenID/vanity/ID32 também aceitos).
- Epic: Legendary; GOG: gogdl; os arquivos de sessão dos sidecars ficam com
  permissão restrita.
- As bibliotecas importadas são gravadas localmente; nada é enviado ao Control.

## Conquistas

- Steam: nomes, descrições, ícones, status e raridade global via Steam Web API.
- shadPS4: troféus locais (`NPWR`), idioma preferido português, edição opcional
  com backup do XML (o shadPS4 precisa estar fechado).
- RetroAchievements, Xbox e Hydra estão planejados.

## Licença

GPL-3.0-or-later. Os sidecars Legendary e gogdl também são GPL-3.0 e mantêm
seus próprios créditos aos autores originais.

## Créditos

- Tema **Mythos** para Playnite (bansakai) como referência visual.
- Steam CDN, Playnite e shadPS4 como fontes de imagens/dados locais.
- Logos e marcas pertencem aos seus respectivos donos.
