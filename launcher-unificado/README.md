# Control Launcher (protótipo)

Launcher de jogos unificado com gerenciamento de conquistas, construído em
**Tauri v2 + Rust + Bun/TypeScript-free (frontend em HTML/CSS/JS)** e inspirado no
tema **Mythos** do Playnite, com a paleta roxo/rosa do Control.

> Estado atual: protótipo de interface + shell Tauri. As integrações de conta,
> launch e conquistas reais estão nas próximas fases descritas em
> [`docs/PLANO-INTEGRACAO.md`](docs/PLANO-INTEGRACAO.md).

## Estrutura

```
launcher-unificado/
├── web/                 # interface (HTML/CSS/JS puro)
├── src-tauri/           # shell Tauri (Rust): janela, diálogos, abrir pastas
├── scripts/             # varredura da biblioteca local
├── docs/                # plano de integração e revisão de bugs
├── package.json         # scripts do Tauri CLI
└── bun.lock
```

## Rodar o protótipo (só interface)

```bash
cd web
python3 -m http.server 8080
# abra http://localhost:8080
```

Também dá para abrir `web/index.html` direto no navegador.

## Gerar a biblioteca local

```bash
python3 scripts/scan-library.py
```

O script detecta nesta máquina:

- **Steam**: `libraryfolders.vdf` + `appmanifest_*.acf` (metadados via Steam Store API, com cache);
- **PS2**: ISOs do PCSX2 (padrão `/mnt/sda1/home/Games/PCSX2`, ajustável com `CONTROL_PS2_DIR`);
- **PS4**: shadPS4 (troféus, cheats, patches e tempo de jogo);
- capas/arte locais em `web/art/` quando existirem.

O resultado vai para `web/library-data.js`, que é **gerado e ignorado pelo git**
(contém a sua biblioteca). Sem ele, a interface usa a biblioteca de demonstração
embutida no próprio `index.html`.

## Build do AppImage

Requisitos: Bun, Rust (stable), dependências do Tauri v2 para Linux
(WebKitGTK 4.1, GTK 3), `linuxdeploy` baixado automaticamente pelo Tauri.

```bash
bun install
bun run build          # tauri build --bundles appimage
```

O bundle sai em `src-tauri/target/release/bundle/appimage/`.

## Privacidade

- Nada é enviado para servidores do Control: a varredura é local.
- `web/library-data.js` e `web/art/` são dados da sua máquina e estão no `.gitignore`.
- Contas são conectadas manualmente na tela de Configurações; nada é vinculado
  automaticamente.
- Os metadados públicos de jogos da Steam vêm da Steam Store API / CDN da Steam.

## Créditos

- Ícones de plataforma derivados do tema **Mythos** para Playnite (bansakai) e logos
  dos respectivos fabricantes/lojas (Steam, Epic, GOG, Sony, Nintendo, Microsoft).
- Capas de jogos da Steam via CDN oficial da Valve.
- Dados locais extraídos do Playnite e do shadPS4 quando presentes na máquina.

## Licença

Sem licença definida neste repositório; os direitos das marcas e artes citadas
pertencem aos seus respectivos donos.
