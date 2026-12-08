# Launcher Unificado — plano de integração

**Objetivo:** um único app desktop que una a base de achievements do Project HAM ao
"espírito" do Control (detecção, organização, launch com Proton, cheat tables e
catálogo FearLess), com a interface do tema Mythos do Playnite e paleta roxo/rosa
do Control.

Este documento é o plano técnico. O protótipo navegável está em
[`prototipo-mythos/index.html`](prototipo-mythos/index.html) — abra direto no navegador.

---

## 1. Decisões fixadas

| Tema | Decisão |
|---|---|
| Base tecnológica | **Tauri v2 + Rust + Bun/React/TypeScript** (base do HAM) |
| Funcionalidades do Control | **Manter tudo**, incluindo Cheat Engine e catálogo FearLess/Obscura |
| shadPS4 | **Troféus + cheats/patches** (ambos) |
| Resultado desta rodada | Plano + protótipo visual navegável |
| Visual | Layout/métricas do Mythos; fundo preto/escuro; acento e contraste em roxo/rosa do Control |
| Identidade do jogos | `source://id` canônico (ex.: `steam://1091500`, `shadps4://CUSA03173`, `ra://...`) |

### Base de código recomendada

Usar como ponto de partida o working copy local
`hydra-achievement-manager-1.0.8-xbox-scheduler`.
Ele já contém **as duas linhas que precisamos convergir**:

- do upstream `Nekomates/hydra-achievement-manager`: `connections/`, `SettingsView`,
  `DitherBackground`, 13 temas, `SettingsModal`;
- do seu fork `Levynsk/hydra-achievement-manager`: `PendingSteamUnlocks.tsx` e
  `docs/steam-delayed-unlocks.md`.

O `Nekomates` é mais novo em estrutura de settings; o fork é mais novo em
funcionalidade de unlock agendado. A cópia 1.0.8 já tem ambos. Criar um repo novo
(`launcher-unificado`) a partir dela, sem apagar nada do que existe hoje.

> Ambiente: `bun 1.4.5` e `python3 3.12` disponíveis. **Rust/Cargo não estão
> instalados** — instalar `rustup` antes de rodar `cargo check`.

---

## 2. Arquitetura alvo

```
┌──────────────────────────── React (src/) ────────────────────────────┐
│ AppShell (Mythos)                                                     │
│  TopBar · Rail · GameList · Detail/Grid · MetaPanel                   │
│  Views: Biblioteca | Conquistas | Ferramentas | Configurações         │
│  Providers: Theme(Mythos-Control) · I18n · Library · Monitored        │
│  Ponte única: src/tauri-api.ts (invoke + listen)                      │
└───────────────────────────────┬───────────────────────────────────────┘
                                │ IPC (comandos + eventos)
┌───────────────────────────────▼───────────────────────────────────────┐
│ Rust (src-tauri/src/)                                                 │
│  integrations/  steam · hydra · retro_achievements · xbox             │
│                 epic · gog · retroarch · shadps4 · fearless           │
│  launcher/      scan · proton · process · shortcuts                   │
│  tools/         cheat_engine · attachments · obscura                  │
│  monitor/ parser/ unlocker/  ( já existentes )                        │
│  models/        UnifiedGame · Platform · Attachment · Achievement     │
│  store/         settings.json · keyring · cache · migration           │
└───────────────────────────────┬───────────────────────────────────────┘
                                │ FS / processos / APIs
   Steam · Hydra · Epic · GOG · RetroAchievements · shadPS4 · Cheat Engine
```

Regra de ouro: **nenhum `invoke` espalhado pelos componentes**. Tudo passa por
`src/tauri-api.ts` (já é o padrão do HAM), com dedupe de requests em voo e
eventos `library-updated`, `game-launched`, `achievements-update`.

---

## 3. Modelo de dados unificado

Adicionar em `src-tauri/src/models/mod.rs` e espelhar em `src/types.ts`:

```rust
pub struct UnifiedGame {
    pub id: String,              // "steam://1091500"
    pub source: ApiSource,       // steam | hydra | retro | xbox | epic | gog | shadps4 | local
    pub platform: Platform,      // Pc, Ps4, Ps2, Nes, Snes, ...
    pub name: String,
    pub install_path: Option<PathBuf>,
    pub executable: Option<PathBuf>,
    pub launch: LaunchConfig,    // proton, prefixo, args, windowed, no_eac
    pub achievements: AchievementRef, // provider + chave externa (CUSA/NPWR/AppID)
    pub artwork: Artwork,        // cover, hero, icon (locais ou CDN)
    pub stats: GameStats,        // tamanho, tempo jogado, última sessão
    pub attachments: Vec<Attachment>, // .CT, patch.xml, cheats.json, save
    pub flags: GameFlags,        // favorite, hidden, installed
    pub metadata: GameMetadata,  // gêneros, características, desenvolvedor, descrição
}
```

`Attachment` é a peça que conecta Control e shadPS4:

```rust
pub enum AttachmentKind { CheatTable, ShadCheat, ShadPatch, Save, Mod }
pub struct Attachment {
    pub kind: AttachmentKind,
    pub path: PathBuf,
    pub enabled: bool,
    pub label: String,
}
```

Isto substitui, sem perder informação, os campos `folders/selected/exes/protons/launch/art`
do `~/.config/control/control.json` e os JSON de cheats/patch do shadPS4.

---

## 4. Mapa de integrações

### Já existe no HAM (manter)

| Source | Onde | Observação |
|---|---|---|
| Hydra | `src-tauri/src/integrations/hydra/` | LevelDB lido direto (`!games!`), token no keyring |
| Steam | `integrations/steam/steam_library.rs`, `commands/steam.rs` | `.acf`, `libraryfolders.vdf`, Steamworks + Web API |
| RetroAchievements | `integrations/retro_achievements/` | API + runtime login2/patch/award |
| Xbox | `integrations/xbox/` | OAuth/SISU, biblioteca e unlock |
| Cracks/piratas | `models::Cracker`, `hydra_launcher_paths.rs`, `parser/`, `unlocker/` | 16 crackers + monitor de arquivos em Wine/Proton |

### Novo (portar do Control ou implementar)

| Source / recurso | Origem da lógica | Arquivos alvo |
|---|---|---|
| Epic Games | novo; `~/.config/Epic/EpicGamesLauncher/Data/Manifests/*.item` + `launcher-installed.names` | `integrations/epic/mod.rs`, `commands/epic.rs` |
| GOG | novo; `~/.config/gog/galaxy/gog.db` (SQLite) + `Installed Games` no registry/`goggame-*.info` | `integrations/gog/mod.rs`, `commands/gog.rs` |
| Launch de jogos | `control.py:728-903, 1908-1971` | `src-tauri/src/launcher/{mod,proton,process}.rs`, `commands/launch.rs` |
| Detecção de EXE | `control.py:792-833` (scoring) | `launcher/scan.rs` |
| Sidebar/lista/cards/filtros | `control.py:906-1675, 2395-2429` | `src/components/GameList.tsx`, `GameCard.tsx`, `TitleBarFilterMenu.tsx` |
| Config por jogo | `control.py:1975-2266` | `src/components/GameSettingsModal.tsx` |
| Jogos ocultos/custom | `control.py:1627-1651, 2323` + `control_app/games.py` | `store/migration.rs`, `pages/Settings` |
| Capas/hero/info + cache | `control.py:383-477` | `lib/steam-assets.ts` (já existe) + `cache_system.rs` |
| Cheat Engine | `control.py:882-896` (`find_ce`), `open_ce()` | `tools/cheat_engine.rs`, `commands/tools.rs` |
| FearLess + Obscura | `control_app/{engine,forum}.py`, `ui/catalog.py` | `integrations/fearless/{mod,scraper,downloader}.rs`, `commands/fearless.rs` |
| RetroArch/NES/SNES/PS2 | novo; playlists `~/.config/retroarch/playlists/*.lpl` + cores + ROM dirs | `integrations/retroarch/mod.rs` |
| shadPS4 | novo (detalhes abaixo) | `integrations/shadps4/mod.rs`, `commands/shadps4.rs` |

> Nota sobre Epic/GOG no Control: ele só **desenha** os badges; não detecta essas
> lojas (`source` sempre `steam`/`custom`). A detecção real precisa ser escrita no Rust.
> Vale reaproveitar os assets de badge de `control/icons/{steam,epic,gog}.png` e
> `Mythos/Icons/Platform Source`.

### shadPS4 (dados reais encontrados na sua máquina)

```
~/.local/share/shadPS4/
  cheats/CUSA03173_01.09_shadPS4.json      # {name,id,version,process,master,mods[]}
  patches/files.json                       # arquivo.xml -> [CUSA...]
  patches/<Pkg>/<Pkg>.xml                  # patches em XML (com offsets)
  trophy/NPWR05818_00/Xml/TROP_05.XML      # metadata: title-name, trophy id/ttype/hidden
  trophy/NPWR05818_00/Icons/TROPnnn.PNG    # ícones
  home/<uid>/trophy/NPWR05818_00.xml       # progresso: unlockstate="true" timestamp=...
  game_data/, savedata/, play_time.txt, users.json
```

Mapeamento para o modelo:

| Dado do shadPS4 | Campo no launcher |
|---|---|
| `CUSAxxxxx` + `NPWRxxxxx_00` | `id = shadps4://CUSA03173`, `achievements.key = NPWR05818_00` |
| `<trophy id>` + `ttype` (P/G/S/B) + `hidden` | `Achievement` (com peso: platinum/gold/silver/bronze) |
| `unlockstate` + `timestamp` no XML do usuário | status + data de desbloqueio |
| `cheats/*.json` (`master`, `mods[]`, offsets hex) | `Attachment::ShadCheat`, com checkbox por mod |
| `patches/*.xml` + `files.json` | `Attachment::ShadPatch`, habilitável por jogo |

Parsear com `quick-xml` + `serde_json`; expor comandos `get_shadps4_games`,
`get_shadps4_trophies`, `get_shadps4_attachments`, `set_shadps4_attachment`.
**Não alterar os arquivos do shadPS4 diretamente** enquanto o emulador estiver
rodando: ler sempre, escrever só com o emulador fechado (avisar na UI).

---

## 5. Launcher (o que o HAM não tem hoje)

O HAM tem `wine.rs` com `Umu::detect_proton_versions()` e `resolve_proton_path_for_launch()`,
mas **nenhum comando de launch**. Portar do Control:

1. `scan_installed_games()` — `libraryfolders.vdf` + `appmanifest_*.acf`
   (o HAM já tem equivalente em `steam_library.rs`; estender para Epic/GOG/ROMs).
2. `compat_tool_for_app(appid)` — lê `CompatToolMapping` em `config/config.vdf`.
3. `resolve_proton(appid, override)` — `proton_experimental`, `proton_hotfix`,
   `proton_N`, fallback para `compatibilitytools.d`.
4. `detect_game_exe(path)` — scoring: raiz +40, `binaries/win64` +120,
   `shipping` +80, nome normalizado +60, >1 MB +15; excluir launchers/EAC.
5. `proton_env(appid, prefix)` — `SteamAppId`, `STEAM_COMPAT_DATA_PATH`,
   `STEAM_COMPAT_CLIENT_INSTALL_PATH`, `STEAM_COMPAT_LIBRARY_PATHS`.
6. `launch_game(id, opts)` — `Command::new(proton).args(["run", exe])` com env,
   `start_new_session`, emitting `game-launched` / `game-exited`.
7. `pause_resume_game(pid)` — `SIGSTOP`/`SIGCONT` via `libc` (Linux); no Windows,
   desabilitar ou usar equivalente.

Permissões: adicionar `tauri-plugin-shell` em `Cargo.toml`/`package.json` e
`shell:allow-execute` em `capabilities/default.json`. A CSP atual de
`tauri.conf.json` precisa de novos hosts apenas se FearLess/RA usarem domínios
novos — o plugin-http do frontend já cobre a maioria.

**Correção a fazer durante o port:** a opção `no_eac` do Control é salva mas
nunca lida. No launcher novo ela deve ser real (escolher o exe alternativo sem
launcher protegido) ou removida da UI.

---

## 6. Cheat tables e FearLess (manter tudo)

| Peça do Control | Destino no Tauri |
|---|---|
| `list_tables()`, `all_tables()`, `resolve_table_dir()` (`difflib 0.62`) | `tools/attachments.rs` com normalização + aliases (`CSGO`, `ELDEN RING`, ...) configuráveis |
| Seleção de tabela ativa (`selected`) | `attachment.enabled` + evento `attachment-changed` |
| `open_ce()` + `find_ce()` | `tools/cheat_engine.rs`; caminho `Z:\...` via helper `wine_path()` |
| Delay CE | `tokio::time::sleep` no Rust (não `setTimeout` no front) |
| `control_app/engine.py` (download Obscura, SHA-256) | `integrations/fearless/downloader.rs` com `reqwest` + `sha2`, cache em `$CACHE/obscura/` |
| `control_app/forum.py` (scraping, anti-bot, UTF-16/32) | `integrations/fearless/scraper.rs` (HTML parse + decodificação) |
| `control_app/ui/catalog.py` (3 etapas: busca → anexo → destino) | `src/components/tools/FearlessCatalog.tsx` mantendo as 3 etapas |
| `~/.config/control/control.json` | migrado para `settings.json` do HAM sob chave `control.*` |

Riscos conhecidos do FearLess: Cloudflare/verificação, mudança de layout do HTML,
e o SHA-256 fixo do binário (v0.2.8) — manter como **fallback**, com erro amigável
e opção "Importar .CT local", que já existe no Control.

---

## 7. Interface: Mythos × Control

### Estrutura (do Mythos)

| Região | Métrica Mythos | Ajuste no launcher |
|---|---|---|
| TopBar | 60px, pílula de busca 185×35 raio 23, ilhas de ícones 35×35 | igual; acento trocado para roxo/rosa |
| Rail | flutuante, 50px de conteúdo, itens 45×40, raio 10→12 | igual; ícones de Biblioteca/Conquistas/Ferramentas/Config |
| Lista de jogos | painel `DetailsListWitdh`, linha 14px, hover +2px, barra esquerda 5px | igual; mostra badge de plataforma e progresso |
| Detalhes | hero 16:9 raio 18; colunas `*` + 300px; chips Gêneros/Características; Descrição | igual; painel direito com Iniciar/Gerenciar/Configurações |
| Metadados | linhas 11px padding, divisor 1px `#1AFFFFFF`, rótulo `#888991` | igual + linhas "Conquistas" e "Anexos" |
| Botão Iniciar | 50px, gradiente `#04A5FF→#0379FF` | gradiente `#c77dff→#8b5fa8`, hover `#ff70a6` |
| Sidebar/Chips | overlay `#0379FF` 20%, chips azuis | overlay roxo 20%, chips `#c77dff`/`#ff70a6` |

### Paleta (tokens do Control)

```css
--bg:#0d0d12;        --side:#15151d;      --card:#1e1e28;
--border:#2b2b38;    --muted:#9a9aa8;     --text:#e8d9ef;
--purple:#c77dff;    --purple-dark:#8b5fa8; --pink:#ff70a6;
--pink-dark:#d14d84; --hover:#5a4478;
```

Estratégia de tema: adicionar `mythos-control` à união em
`src/contexts/ThemeContext.tsx`, bloco em `src/index.css` (lembrar: `.dark` não
existe, herda `:root`), paletas em `AppearanceSettings.tsx`/`InitialWizard.tsx` e
chaves nos 10 `src/locales/*.json`. Manter os tokens semânticos do HAM
(`bg-chrome`, `bg-panel`, `bg-card`, `text-muted-foreground-1`); só os valores
mudam. Não usar `uppercase`; contadores com `tabular-nums`.

---

## 8. Persistência e migração

- HAM: `settings.json` (`merge_settings`), keyring `com.project.ham`, `cache.json`,
  `pending-steam-unlocks.json`.
- Control: `~/.config/control/control.json`, `~/.cache/control/{covers,info,custom,launch.log}`.
- Migration one-shot em `store/migration.rs`: ler `control.json` se existir e
  converter `folders/selected/protons/exes/launch/art/hidden/custom_games` para
  `UnifiedGame`/`Attachment`; copiar imagens de cache; marcar `controlMigrated: true`.
- Nada de sobrescrever config do HAM sem merge parcial (já é o comportamento de
  `save_settings`).

---

## 9. Roadmap

| Fase | Escopo | Critério de aceite |
|---|---|---|
| **F0 — Base** | Novo repo a partir da 1.0.8; tema `mythos-control`; AppShell (TopBar/Rail/Lista/Detalhe/Meta); 14º tema | `bun run build` e `cargo check` passam; protótipo = UI final |
| **F1 — Launcher** | `launcher/*`, Proton, EXE scoring, processos, jogos ocultos, migration do Control | Iniciar CS2 pela Steam com Proton; pausar/retomar; config por jogo persiste |
| **F2 — Fontes PC** | Epic + GOG + badges + capas/hero/cache | Jogos Epic/GOG aparecem na lista com plataforma correta |
| **F3 — Retro/PS4** | RetroArch (NES/SNES/PS2), shadPS4 troféus + cheats/patches | Bloodborne CUSA03173 com troféus NPWR05818_00 e mods do JSON visíveis |
| **F4 — Ferramentas** | CT por jogo, CE, FearLess/Obscura, anexos | Busca no FearLess → salvar `.CT` → vincular jogo → abrir CE com tabela |
| **F5 — Polimento** | i18n pt-BR, atalhos, logs, feedback, testes | wizard migra config antiga; build `.deb`/AppImage; checklist manual |

Ordem recomendada: F0 → F1 → F3 → F2 → F4 → F5. F3 vem antes de F2 porque
shadPS4 tem dados reais na máquina para validar cedo.

---

## 10. Riscos

1. **Steamworks AppID**: o `switch_app_id` funciona, mas unlocks agendados do fork
   dependem de sessão temporária — testar com o jogo fechado.
2. **Anti-cheat**: jogos com EAC/BE não devem ser lançados com CE; manter o
   bloqueio explícito e aviso.
3. **FearLess**: site pode bloquear scraping; manter import local e degrade graceful.
4. **shadPS4**: escrever troféus/cheats com emulador aberto pode corromper estado;
   só leitura por padrão.
5. **CSP do Tauri**: novos domínios exigem atualização em `tauri.conf.json` +
   `capabilities/default.json`.
6. **Rust ausente na máquina**: instalar toolchain antes de validar F0.
7. **Convergência de forks**: resolver conflitos entre `connections/` (upstream)
   e `PendingSteamUnlocks` (fork) com testes de unlock antes de qualquer release.

---

## 11. Validação

```bash
cd launcher-unificado
bun install
bun run build
cargo check --manifest-path src-tauri/Cargo.toml
bun run tauri:dev
```

Checklist manual na sua máquina:

- [ ] Steam: 12 manifests encontrados; CS2 abre com Proton e aparece como "rodando".
- [ ] Hydra: token detectado, biblioteca mesclada sem duplicatas.
- [ ] shadPS4: Bloodborne (CUSA03173) com 40+ troféus e 2 mods de `cheats/*.json`.
- [ ] RetroAchievements: login e progresso de um jogo recente.
- [ ] Control: `control.json` migrado; `.CT` vinculada; CE abre com tabela.
- [ ] FearLess: busca retorna resultados; download verifica SHA-256.
- [ ] UI: busca filtra em tempo real; filtro, grid/lista, modal por jogo, temas.

---

## 12. Arquivos desta rodada

- `PLANO-INTEGRACAO.md` — este documento.
- `BUGS-REVIEW.md` — revisão de bugs do HAM, do Control e do protótipo, com os que já foram corrigidos.
- `prototipo-mythos/index.html` — protótipo navegável (HTML/CSS/JS puro, sem build), 14 temas.
- `Control_0.1.0_amd64.AppImage` — build de teste do protótipo em Tauri (shell mínimo).
- `appimage/` — projeto Tauri usado para gerar o AppImage.
