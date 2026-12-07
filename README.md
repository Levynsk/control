# Control

Gerenciador de cheat tables para Linux (Tkinter, tema roxo/rosa) — detecta seus
jogos da Steam, organiza as `.CT` por jogo e abre o jogo + Cheat Engine com a
tabela carregada.

## Como usar

- `Control.AppImage` (em `Cheat Tables/`) — app completo, ou `control` no terminal
  (link em `~/.local/bin/control`) ou pelo menu do sistema.
- **Biblioteca**: jogos Steam detectados automaticamente (`libraryfolders.vdf` +
  `appmanifest_*.acf`), em cards largos com capa/banner, nome, AppID e badge da
  loja (Steam/Epic/GOG). A barra de pesquisa do topo filtra ao vivo; o ícone de
  filtro abre um painel para ordenar por nome/AppID e mostrar só jogos com tabela.
- Clique num jogo: vê as `.CT` na pasta `Cheat Tables/Games/<nome do jogo>`, pode
  adicionar/remover tabelas, escolher a ativa e:
  - **Jogar** — abre o jogo (sem EAC quando configurado) e o CE com a tabela;
  - **Adicionar Table** — importa uma `.CT` para a pasta do jogo;
  - **Abrir Cheat Engine** — abre só o CE (com a tabela ativa);
  - **Configurações** — janela com abas **Geral** (pasta de tabelas, Proton,
    executável, opções de inicialização e ocultar jogo) e **Personalização**
    (trocar/restaurar banner, card/ícone com pré-visualização).
- **Barra lateral**: jogos instalados com ícone; clicar no nome abre a página do
  jogo, clicar no ícone lança/pausa. A largura da lateral é arrastável.
  Ocultar jogos: pelo modal do jogo ou botão direito no card; restaura em
  Configurações → Jogos ocultos.
- **Tabelas**: todas as `.CT` encontradas (inclusive de jogos não instalados),
  com pesquisa, ordenação (table/jogo A-Z/Z-A) e botão "Ver pasta".
- **Configurações**: pasta das cheat tables (editável), **Cheat Engine delay**
  (segundos entre abrir o jogo e o CE), log, recarregar biblioteca e jogos ocultos.

## Arquivos

| Arquivo | Função |
|---|---|
| `control.py` | código-fonte do app |
| `control.png` | ícone do app (D-pad roxo→rosa) |
| `icons/` | ícones Lucide e logos de lojas (Steam/Epic/GOG) |
| `control.desktop` | entrada para o menu do sistema |
| `build.sh` | reconstrói o AppImage |

## Como funciona a integração

O launch está **integrado ao próprio Control** (não depende mais de `ce.sh`):
o app detecta bibliotecas da Steam, prefixo (compatdata), Proton (via
`CompatToolMapping`/config) e executável do jogo, sobe o jogo com Proton e,
após o *Cheat Engine delay*, abre o `Cheat Engine.exe` já com a tabela
carregada — o CE 7.7 aceita um `.CT` como argumento (conferido em
`cheatengine.lpr`: `tabletoload`), com o caminho convertido para `Z:\...`.

O script genérico `Scripts/ce.sh` continua disponível no terminal
(`ce <appid>`, `ce table <appid> <arquivo.CT>`) como alternativa.
