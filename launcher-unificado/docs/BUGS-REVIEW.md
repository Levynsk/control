# Revisão de bugs — HAM, Control e protótipo

Revisão focada em bugs reais (não estilo). Caminhos:
`HAM/` = hydra-achievement-manager · `Control/` = control · `Proto/` = prototipo-mythos/index.html

Legenda: **[corrigido no protótipo]** já aplicado · **[fase Fx]** fica para a fase do plano.

---

## Crítico

1. **[F1] Keyring derruba todas as configurações** — `HAM/src-tauri/src/utils/secrets.rs:151-188` + `utils/settings.rs:28`.
   `migrate_plaintext_secrets` propaga `Err` se `set_secret` falhar (keyutils/session keyring ausente em ambientes headless). `load_settings_value` falha e `load_settings_or_default` retorna `{}`: o wizard reaparece em toda inicialização e tema/idioma/API somem.
   **Correção:** isolar falha por campo; logar e preservar os demais settings; nunca converter erro de secret em erro global de load.

## Alto

2. **[F1] Steam API key lida do JSON em claro** — `HAM/src-tauri/src/commands/achievements.rs:38-45`.
   Lê `settings.json` diretamente, mas `save_settings_value` remove `steamApiKey` e guarda no keyring. Resultado: chave sempre vazia → `force_steam_api` falha e o merge via Steam Web API nunca ocorre.
   **Correção:** usar `load_settings(app_handle).await` como os demais comandos.

3. **[F1] Detecção de cracker por path incompleta** — `HAM/src-tauri/src/parser/mod.rs:988-1027` (com `927-958`).
   Não cobre `goldberg_steamemu`, `SKIDROW/Player`, `achievement` (Razor1911) nem `CreamAPI.Achievements.cfg` em diretório custom; cai no fallback CODEX. Conquistas aparecem bloqueadas e a escrita usa o formato errado, podendo corromper o arquivo.
   **Correção:** unificar os dois detectores; decidir primeiro por nome/extensão, depois por trecho do path.

4. **[F1] Dedupe de `achievements-update` superficial** — `HAM/src/contexts/MonitoredAchievementsContext.tsx:172-180`.
   Compara só `gameId`, `directory` e `achievements.length`; mudança apenas em `achieved`/`unlockTime` é descartada e a UI fica stale.
   **Correção:** comparar também `achieved`/`unlockTime` ou aceitar sempre o payload.

5. **[F1] Metadados de chunking obsoletos** — `HAM/src-tauri/src/utils/secrets.rs:76-108`.
   `set_secret` ignora erro de `delete_secret`; o `#chunks` antigo permanece e um secret curto na chave base é lido junto com chunks velhos → token errado silenciosamente.
   **Correção:** propagar erro de delete ou gravar novos chunks antes de apagar e validar contagem.

6. **[F1] Restore de settings burla o keyring** — `HAM/src-tauri/src/commands/backup.rs:726-733,815-833`.
   `write_settings` grava `settings.json` direto: secrets de backup antigo viram texto claro; se o keyring já tem valor, `migrate_plaintext_secrets:164-168` descarta o restaurado sem aviso.
   **Correção:** usar `save_settings_value`/`merge_settings` no restore e tratar secrets do backup explicitamente.

7. **[F1] Candidato duplicado com cracker diferente** — `HAM/src-tauri/src/unlocker/mod.rs:591-601`.
   `Achievements.ini` aparece como CODEX (pos. 2) e OnlineFix (pos. 5, inalcançável). Arquivo OnlineFix na raiz é sempre lido/escrito como CODEX.
   **Correção:** remover a duplicata e detectar formato pelo conteúdo quando o path não disambigua.

8. **[F1] Writer FLT apaga conquistas desbloqueadas** — `HAM/src-tauri/src/unlocker/mod.rs:365-375`.
   A limpeza remove todo arquivo fora do payload com `achieved=true`; desbloquear 1 conquista apaga os arquivos das demais.
   **Correção:** fazer merge com os arquivos existentes; só remover em relock explícito.

9. **[F1] "Sem EAC" não é aplicada** — `Control/control.py:1945-1960` + `2107-2127`.
   `no_eac` é salvo/exibido mas `launch()` nunca o lê; o comportamento vem só do `EXE_EXCLUDE`.
   **Correção:** condicionar os filtros de launcher protegido à opção, com aviso quando só existir `start_protected_game.exe`.

## Médio

10. **[F1] Parser LevelDB frágil** — `HAM/src-tauri/src/integrations/hydra/hydra_level_db.rs:119,237-248`.
    `prev_key[..shared]` pode dar panic; `read_log_file` só aceita record type FULL (fragmentos FIRST/MIDDLE/LAST somem).
    **Correção:** validar `shared` com `.min` e recompor registros fragmentados.

11. **[F1] Race conditions no monitor Steam** — `HAM/src-tauri/src/integrations/steam/monitor.rs:72-80,108-112,152-158`.
    `stop_monitoring` só seta `running=false`; `start` imediato cria segunda thread. `switch_app_id` libera o lock antes da leitura de stats.
    **Correção:** `JoinHandle` + `join` no stop; seção crítica única para switch+read.

12. **[F1] Sync sem dedupe** — `HAM/src-tauri/src/commands/monitored_sync.rs:34-49,142-150`.
    Cada chamada spawna novas tasks sem cancelar as anteriores; eventos chegam fora de ordem.
    **Correção:** `JoinHandle`/`CancellationToken` por hub e descartar resultados de gerações antigas.

13. **[F1] Datas inválidas viram epoch** — `HAM/src-tauri/src/unlocker/mod.rs:35-40`.
    `from_ymd_opt(...).unwrap_or_default()` transforma `31/02` ou `25:70` em `1970-01-01` sem aviso.
    **Correção:** validar campos e retornar erro/toast.

14. **[F1] `STEAM_COMPAT_CLIENT_INSTALL_PATH` errado** — `Control/control.py:858-875`.
    Se nenhum dos 3 paths fixos existe, cai em `libs[0]`, que pode ser uma biblioteca de jogos montada em `/mnt`, não a instalação do Steam.
    **Correção:** detectar o cliente pelo `libraryfolders.vdf` raiz/registro e validar `steamapps` + binário do Steam.

15. **[F1] `reload()` cria Fetchers infinitos** — `Control/control.py:2269-2283`.
    Cada reload inicia nova thread que empurra no mesmo queue; threads antigas continuam e sobrescrevem capas/info com objetos stale.
    **Correção:** guardar a thread atual, sinalizar cancelamento (`Event`) e filtrar resultados por appid + geração.

16. **[F1] Detecção de PID só confiável para `.exe`** — `Control/control.py:836-855`.
    Sob Proton o processo aparece como `wine64-preloader`/`wine`; `pids=[]` e o clique lança segunda instância em vez de pausar.
    **Correção:** ler `/proc/<pid>/cmdline` ou `ps -eo pid=,args=` e casar exe/Wine prefix.

17. **[F1] Persistência não atômica e tipo não validado** — `Control/control.py:237-252`.
    `write_text` direto corrompe `control.json` em crash; JSON com array causa `TypeError` e o app não abre.
    **Correção:** temp + `os.replace`, validar `isinstance(loaded, dict)`.

18. **[corrigido no protótipo] `pct()` divide por zero** — `Proto/index.html`.
    Jogos com `total:0` produziam `NaN%`/`Infinity%`. Agora `g.total > 0 ? ... : 0`.

19. **[corrigido no protótipo] `pickCt` sem handler** — `Proto/index.html`.
    Radios clicáveis mas sem `case`; "Abrir no CE" usava sempre a primeira tabela. Agora há `state.selectedCt`, `pickCt` e `openCe` usa a tabela ativa (validado com 2 tabelas).

20. **[corrigido no protótipo] "Limpar filtro" dessincroniza UI** — `Proto/index.html`.
    Checkboxes/radios estáticos continuavam marcados. Agora `clearFilters` sincroniza `fInstalled/fAch/fFav` e a ordenação.

21. **[corrigido no protótipo] `render()` destrói input do FearLess** — `Proto/index.html`.
    O campo voltava para "Bloodborne" e perdia foco. Agora `state.fearlessQuery` é preservado entre renders.

22. **[corrigido no protótipo] Comando de janela inexistente** — `Proto/index.html`.
    `winAction` agora tenta `toggle_maximize` e cai para `maximize_window` (nome usado no HAM).

## Baixo

23. **[F1] CSP vs endpoints configuráveis** — `HAM/src-tauri/tauri.conf.json:27`.
    `connect-src` fixo; `VITE_STEAM_STORE_API_URL`/`VITE_HYDRA_API_URL` com outro valor são bloqueados.
    **Correção:** limitar os envs aos hosts permitidos ou gerar a CSP no build.

24. **[F4] Parser HTML com slot único** — `Control/control_app/forum.py:48-60`.
    `handle_starttag` sobrescreve `self.anchor`; âncora aninhada faz a anterior ser perdida.
    **Correção:** pilha de âncoras.

25. **[corrigido no protótipo] Fallback enganoso em Conquistas** — `Proto/index.html`.
    Jogo sem conquistas exibia as de Bloodborne. Agora mostra estado vazio.

---

# Segunda leva (AppImage de teste)

Correções aplicadas ao protótipo/AppImage `Control_0.1.0_amd64.AppImage`:

| Relato | Correção |
|---|---|
| Janela não move nem redimensiona | Janela com decoração nativa do sistema (`decorations: true`, opaca) e foco explícito ao abrir |
| "Gerenciar" e "Configurações" abrem o mesmo | Botão "Gerenciar" removido; só "Configurações" |
| Select de Proton/tema branco e ilegível | `select` com `appearance:none`, fundo/cor do tema e `option` estilizado |
| Super Mario detectado sem existir | Entrada removida |
| Tempo/conquistas inventados no Onimusha | Entradas removidas; biblioteca agora usa jogos Steam realmente instalados |
| Bloodborne mostrava 6 de 40 conquistas | 40 troféus reais lidos dos XML do shadPS4 (`NPWR05818_00`), com 10 desbloqueados e datas reais |
| Outros jogos sem conquistas | Estado vazio honesto + contadores reais do cache do HAM quando existem |
| Não dava para digitar na busca do FearLess | Campo não é mais recriado a cada tecla; texto preservado entre renders |
| Busca sempre mostrava Bloodborne | Catálogo filtrável por título (ex.: "hollow knight" retorna Silksong) |
| Botão "Pesquisar no FearLess" no topo era redundante | Removido; busca fica só no painel do catálogo |
| Cheats/patches só faziam sentido no Bloodborne | Painel shadPS4 aparece apenas para jogos shadPS4; mods com nomes reais do JSON |
| `.CT` do CS2 em local inexistente | Anexo fictício removido |
| Contas sem identificar quem está vinculado | Painel mostra a conta Steam local com avatar, além de RA/Hydra/shadPS4 |
| Nenhum "Abrir"/switch funcionava | "Ver pasta" abre a pasta real via comando Rust (`xdg-open`), "Importar .CT" usa seletor de arquivo, switches de janela/EAC/mods/patches alternam |
| Destaque não mudava com o tema | Cada um dos 14 temas tem acento/contraste próprios; destaque, contraste, largura da lista e delay do CE são editáveis e persistidos |
| Migração do Control inútil | Painel removido |

Limitações conhecidas desta build: a detecção de jogos, o launch e os nomes de conquistas da Steam ainda são dados locais de demonstração; a integração real é a fase F1/F2 do plano.

---

# Terceira leva (aparência e detecção)

| Relato | Correção |
|---|---|
| Sem capas/banners/logos | Steam usa CDN oficial (`library_600x900`, `library_hero`, `header`, `logo`); Bloodborne/Onimusha/Shadow of the Colossus usam capa, banner e ícone reais extraídos da biblioteca do Playnite |
| Plataforma escrita embaixo do nome | Trocada por ícone/logo da plataforma (Steam, Epic, GOG, PS4, PS2, NES, SNES, Xbox...) usando os ícones do tema Mythos |
| "X jogos na biblioteca" duplicado | Card removido da visão de grade |
| Ícone no card | Movido para o canto inferior direito da linha de informações do card |
| PS2 não detectado (só 2) | Agora 5 entradas de PS2 (6 ISOs, Dawn of Dreams com 2 discos), lidas de `/mnt/sda1/home/Games/PCSX2` |
| Outros jogos Steam instalados | 7 jogos Steam das duas bibliotecas (CS2, Cyberpunk, Silksong, Dead by Daylight, AION 2, Life is Strange e Before the Storm) |
| "Ler mais/ler menos" sempre visível | O botão só aparece quando a descrição passa da altura recolhida (medido em runtime) |
| Erro entre banner e card | O backdrop não vaza mais por baixo da coluna do card (`.backdrop{right:0}`) |

A biblioteca agora é gerada por `scripts/scan-library.py` a partir das fontes reais da máquina (Steam, PCSX2, shadPS4 + cache de conquistas do HAM). Rode-o novamente e reconstrua o AppImage para atualizar a lista.

---

# Quarta leva (refinamento visual e seletores)

| Relato | Correção |
|---|---|
| Logo PS4/PS2 desalinhada | Todas as logos de plataforma foram recortadas removendo a margem transparente; alinhamento vertical trocado para `middle` na barra lateral, banner e tags |
| Fade da descrição atrapalha | A máscara só é aplicada quando o texto realmente passa da altura recolhida e apenas nos últimos 26px |
| AION 2 sem imagens/dev/distribuidora | Metadados vêm da Steam Store API (NCSOFT); sem assets na CDN, a capa é gerada a partir do banner oficial e header/hero usam as URLs reais da API |
| Botão Iniciar com canto esquerdo "quadrado" no hover | Removido o `scale` do hover (que estourava o container) e fixado o raio do botão |
| Select de Proton menor que os outros campos | Controles padronizados em 34px de altura e 260px de largura dentro dos campos |
| Outras opções deveriam ser selecionáveis | "Pasta da cheat table" e "Executável" abrem os seletores nativos (pasta / arquivo com filtro .exe, AppImage, .sh, .bin) via `tauri-plugin-dialog` |
| Setas do delay brancas | Stepper próprio com botões −/+ usando as cores de destaque do tema |
| Modal muda de tamanho entre abas | Altura fixa (600px, limitada a 84vh) com corpo rolável |
| Para que serve a aba Anexos | Agora explica: tabelas .CT, patches/cheats do shadPS4, saves e mods vinculados ao jogo |
| Preview de imagem na Personalização | Três prévias (ícone, capa, fundo) com escolha de arquivo local e opção de restaurar |
| Bloodborne 40 troféus virou 1 | Bug real no script: a variável `ids` dos troféus era sobrescrita pelo loop de patches; renomeada |

---

# Quinta leva (temas e acentos)

| Relato | Correção |
|---|---|
| Roxo fixo aparecia em vários temas | Todas as cores roxo/rosa hardcoded do CSS viraram `color-mix(... var(--purple)/var(--pink))`: fundo da linha ativa, chips, hover, badges, abas, toast, bordas e brilhos |
| Tema claro ilegível na barra lateral | Nomes dos jogos passaram a usar `var(--text)`; logos de plataforma escurecidos no tema claro; popover de filtros deixou de ser preto fixo |
| Inverter rosa/roxo no tema branco | Paleta do tema claro trocada (destaque rosa, contraste roxo) e texto sobre o acento ajustado para branco |
| Não dava para alterar as cores de acento | Adicionados 10 presets clicáveis de destaque e 10 de contraste, além do seletor de cor personalizado; ambos aplicam na hora e persistem |

---

# Sexta leva (plataformas e banner)

| Relato | Correção |
|---|---|
| Chip "Emulador" genérico | Os filtros agora usam a plataforma real: Todas, Steam, PS4, PS2 (e NES/SNES/Xbox/etc. quando existirem); o filtro casa com `filterKey(g)` em vez do source |
| Fonte do banner ilegível no tema claro | O hero força texto branco para título, tags e kicker, e as logos de plataforma dentro dele não são escurecidas pelo filtro do tema claro |

---

# Sétima leva (contas e importação)

| Relato | Correção |
|---|---|
| Contas apareciam logadas automaticamente | Contas agora começam **desconectadas**. Steam, RetroAchievements, shadnet (shadPS4), Epic Games e GOG têm botão Conectar/Desconectar, com modal por plataforma |
| Opção de importar todos os jogos da conta | Cada conta conectada ganhou o switch "Importar jogos da conta", **desligado por padrão** e persistido por plataforma |
| Avatar do topo pressupunha conta | O avatar do topo agora só aparece quando há conta conectada (Steam/RA); sem conta mostra um avatar neutro "C" |
| Identificação da conta | O nome usado na conexão é exibido na linha da conta e salvo nas preferências |

Nesta build a autenticação é local/simulada (conta encontrada no PC ou dados digitados); OAuth/tokens reais e a sincronização efetiva da biblioteca da conta entram na fase de integração F2.
