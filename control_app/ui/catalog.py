"""Páginas internas de consulta ao fórum e vínculo de tabelas."""

import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog

from .. import forum
from .theme import ACCENT, FONT, PAGE_BG, TEXT, UI_BORDER, UI_MUTED, UI_SIDE


def list_panel(parent):
    frame = tk.Frame(parent, bg=PAGE_BG)
    frame.pack(fill='both', expand=True, pady=6)
    box = tk.Listbox(frame, exportselection=False, bg=UI_SIDE, fg=TEXT,
                     selectbackground=ACCENT, selectforeground=UI_SIDE,
                     font=(FONT, 11), relief='flat', highlightthickness=1,
                     highlightbackground=UI_BORDER, highlightcolor=ACCENT)
    bar = tk.Scrollbar(frame, command=box.yview, bg=UI_BORDER, troughcolor=UI_SIDE,
                       relief='flat', highlightthickness=0)
    box.configure(yscrollcommand=bar.set)
    bar.pack(side='right', fill='y')
    box.pack(side='left', fill='both', expand=True)
    return box


def entry_field(parent, variable):
    return tk.Entry(parent, textvariable=variable, bg=UI_SIDE, fg=TEXT,
                    insertbackground=TEXT, font=(FONT, 11), relief='flat',
                    highlightthickness=1, highlightbackground=UI_BORDER, highlightcolor=ACCENT)


def label(parent, text='', color=TEXT, size=10, **kwargs):
    return tk.Label(parent, text=text, bg=PAGE_BG, fg=color, font=(FONT, size), **kwargs)


def choose_game(app, callback, button, filename=None, confirm_text='Salvar jogo'):
    origin = app.active_page
    previous = app.pages.pop('catalog_game', None)
    if previous is not None:
        previous.destroy()
    win = tk.Frame(app.content, bg=PAGE_BG)
    app.pages['catalog_game'] = win
    body = tk.Frame(win, bg=PAGE_BG)
    body.pack(fill='both', expand=True, padx=20, pady=14)

    def close():
        app.pages.pop('catalog_game', None)
        win.destroy()
        app.show_page(origin)

    button(body, '← Voltar', close).pack(anchor='w')
    label(body, '3  /  DESTINO' if filename else 'BIBLIOTECA', ACCENT).pack(anchor='w', pady=(8, 0))
    label(body, 'Escolher o jogo da tabela' if filename else 'Configurar um jogo', size=18).pack(anchor='w')
    if filename:
        label(body, filename, UI_MUTED, wraplength=480, justify='left').pack(anchor='w', pady=(0, 8))
    query, name, executable = tk.StringVar(win), tk.StringVar(win), tk.StringVar(win)
    custom = tk.BooleanVar(win, value=not app.games)
    modes = tk.Frame(body, bg=PAGE_BG)
    modes.pack(fill='x', pady=6)
    existing = tk.Frame(body, bg=PAGE_BG)
    create = tk.Frame(body, bg=PAGE_BG)
    label(existing, 'Pesquisar na biblioteca (Steam e jogos personalizados)', UI_MUTED).pack(anchor='w')
    search_entry = entry_field(existing, query)
    search_entry.pack(fill='x', ipady=5)
    box = list_panel(existing)
    box.configure(height=5)
    label(create, 'Nome do jogo', UI_MUTED).pack(anchor='w')
    name_entry = entry_field(create, name)
    name_entry.pack(fill='x', ipady=4)
    matches = []

    def filter_games(*_):
        matches[:] = [g for g in app.games if query.get().strip().casefold() in g.name.casefold()]
        box.delete(0, 'end')
        for game in matches:
            box.insert('end', f'{game.name} [{"Steam" if game.source == "steam" else "Custom"}]')

    def selected(_event=None):
        if box.curselection():
            game = matches[box.curselection()[0]]
            custom.set(False)
            executable.set(app.store.exe(game.appid) or getattr(game, 'exe_path', '') or '')

    def browse():
        initial = Path(executable.get()).parent if executable.get() else None
        if box.curselection() and not custom.get() and not initial:
            initial = matches[box.curselection()[0]].path
        path = filedialog.askopenfilename(parent=app.root, initialdir=initial,
                                         title='Selecione o executável do jogo')
        if path:
            executable.set(path)

    fields = tk.Frame(body, bg=PAGE_BG)
    fields.pack(fill='x')

    def show_mode():
        existing.pack_forget()
        create.pack_forget()
        panel = create if custom.get() else existing
        panel.pack(fill='x', before=fields)
        executable.set('')
        error.set('')
        if not custom.get():
            selected()
        (name_entry if custom.get() else search_entry).focus_set()

    for text, value in [('Jogo da biblioteca', False), ('Novo jogo', True)]:
        tk.Radiobutton(modes, text=text, variable=custom, value=value, command=show_mode,
                       bg=PAGE_BG, fg=TEXT, activebackground=PAGE_BG,
                       activeforeground=ACCENT, selectcolor=UI_SIDE,
                       font=(FONT, 10)).pack(side='left', padx=(0, 10))
    label(fields, 'Executável do jogo', UI_MUTED).pack(anchor='w', pady=(8, 0))
    row = tk.Frame(fields, bg=PAGE_BG)
    row.pack(fill='x')
    entry_field(row, executable).pack(side='left', fill='x', expand=True, ipady=4)
    button(row, 'Procurar…', browse).pack(side='right', padx=(6, 0))
    error = tk.StringVar(win)
    label(body, color=ACCENT, textvariable=error, wraplength=560, justify='left').pack(anchor='w')

    def confirm():
        if not custom.get() and not box.curselection():
            error.set('Escolha um jogo da biblioteca ou selecione Novo jogo.')
            return
        raw = executable.get().strip()
        exe = Path(raw).expanduser()
        if not raw or not exe.is_file():
            error.set('Selecione um executável existente.')
            return
        game = None
        if custom.get() and not name.get().strip():
            error.set('Informe o nome do jogo custom.')
            return
        if not custom.get():
            if not box.curselection():
                error.set('Selecione um jogo ou marque a opção de cadastro.')
                return
            game = matches[box.curselection()[0]]
        try:
            callback(game, name.get().strip(), str(exe.absolute()))
        except (OSError, ValueError) as exc:
            error.set(str(exc))
            return
        close()

    button(body, confirm_text, confirm, fg=ACCENT, width=158).pack(anchor='e', pady=(8, 0))
    query.trace_add('write', filter_games)
    box.bind('<<ListboxSelect>>', selected)
    filter_games()
    app.show_page('catalog_game')
    show_mode()


class Catalog:
    def __init__(self, app, parent, button):
        self.app = app
        self.button = button
        self.win = win = tk.Frame(parent, bg=PAGE_BG)
        body = tk.Frame(win, bg=PAGE_BG)
        body.pack(fill='both', expand=True, padx=20, pady=14)
        button(body, '← Tabelas', lambda: app.show_page('tables')).pack(anchor='w')
        self.step = tk.StringVar(win, '1  /  PESQUISA')
        self.heading = tk.StringVar(win, 'Encontrar uma tabela')
        label(body, color=ACCENT, textvariable=self.step).pack(anchor='w', pady=(10, 0))
        label(body, textvariable=self.heading, size=19, wraplength=480,
              justify='left').pack(anchor='w', pady=(0, 8))
        row = tk.Frame(body, bg=PAGE_BG)
        self.search_row = row
        row.pack(fill='x')
        self.query = tk.StringVar(win)
        self.entry = entry = entry_field(row, self.query)
        entry.pack(side='left', fill='x', expand=True, ipady=5)
        entry.bind('<Return>', lambda _: self.search())
        button(row, 'Pesquisar', self.search, fg=ACCENT).pack(side='left', padx=(6, 0))
        self.box = list_panel(body)
        self.box.bind('<Double-1>', lambda _: self.continue_flow())
        self.box.bind('<Return>', lambda _: self.continue_flow())
        buttons = tk.Frame(body, bg=PAGE_BG)
        buttons.pack(fill='x')
        self.primary = button(buttons, 'Ver arquivos →', self.continue_flow, width=165, fg=ACCENT)
        self.file_action = button(buttons, 'Escolher destino →', self.continue_flow, width=165, fg=ACCENT)
        self.previous = button(buttons, '← Voltar', self.back, width=90)
        self.next = button(buttons, 'Continuar busca →', self.advance, width=145)
        self.next_page = button(buttons, 'Próxima página →', self.advance, width=145)
        self.box.bind('<<ListboxSelect>>', lambda _: self.update_download_buttons())
        extras = tk.Frame(body, bg=PAGE_BG)
        extras.pack(fill='x', pady=(6, 0))
        self.import_button = button(extras, 'Importar .CT local', self.import_local, width=132, fg=UI_MUTED)
        self.browser_button = button(extras, 'Abrir no navegador', self.browser, width=145, fg=UI_MUTED)
        self.import_button.pack(side='left')
        self.status = tk.StringVar(win, 'Digite o nome do jogo ou busque sem filtro para ver tópicos recentes.')
        feedback = label(body, color=UI_MUTED, textvariable=self.status, justify='left', anchor='w')
        feedback.pack(fill='x', pady=8)
        feedback.bind('<Configure>', lambda event: feedback.configure(wraplength=max(100, event.width)))
        self.results = []
        self.history = []
        self.topic_title = ''
        self.current = (forum.TABLES, 'topics')
        self.next_url = self.topic = None
        self.filter_query = ''
        self.busy = False
        self.inbox = queue.Queue()
        self.update_download_buttons()
        entry.focus_set()

    def update_download_buttons(self):
        attachments = self.current[1] == 'attachments'
        self.step.set('2  /  ARQUIVO' if attachments else '1  /  PESQUISA')
        self.heading.set(self.topic_title if attachments else 'Encontrar uma tabela')
        if attachments:
            self.search_row.pack_forget()
        else:
            self.search_row.pack(fill='x', before=self.box.master)
        for widget in (self.primary, self.file_action, self.previous, self.next, self.next_page):
            widget.pack_forget()
        action = self.file_action if attachments else self.primary
        action.pack(side='right')
        action.set_enabled(not self.busy and self.selection())
        if self.history:
            self.previous.pack(side='left', padx=(0, 6))
            self.previous.set_enabled(not self.busy)
        if self.next_url:
            next_button = self.next if self.filter_query else self.next_page
            next_button.pack(side='left')
            next_button.set_enabled(not self.busy)

    def run(self, work, done, status=None):
        if self.busy:
            return
        self.busy = True
        self.browser_button.pack_forget()
        self.update_download_buttons()
        self.status.set(status or 'Consultando o fórum… Na primeira consulta, o Obscura será baixado automaticamente.')

        def worker():
            try:
                self.inbox.put((True, work()))
            except (OSError, ValueError) as exc:
                self.inbox.put((False, str(exc)))

        def receive():
            try:
                ok, result = self.inbox.get_nowait()
            except queue.Empty:
                self.win.after(70, receive)
                return
            self.busy = False
            self.update_download_buttons()
            if ok:
                done(result)
            else:
                self.status.set(result)
                if status is None:
                    self.browser_button.pack(side='left', padx=6)

        threading.Thread(target=worker, daemon=True).start()
        self.win.after(70, receive)

    def load(self, url, mode, topic=None, navigation='push', query='', title=''):
        def request():
            try:
                result = forum.browse_filtered(url, query) if query else forum.page(url, mode)
                return result, url, query, False
            except forum.VerificationRequired:
                if mode != 'topics' or not url.startswith(forum.BASE + 'search.php?'):
                    raise
                return forum.browse_filtered(forum.TABLES, search_term), forum.TABLES, search_term, True

        def display(response):
            result, actual_url, actual_query, fallback = response
            if navigation == 'reset':
                self.history.clear()
            else:
                self.history.append((self.current, self.topic, self.filter_query, self.topic_title,
                                     self.results, self.next_url, self.status_before_load))
            self.current = (actual_url, mode)
            self.topic = topic
            self.topic_title = title
            self.filter_query = actual_query
            self.results, self.next_url = result
            self.render_results()
            if mode == 'attachments':
                self.status.set('Selecione um arquivo .CT para continuar.' if self.results else
                                'Nenhum arquivo .CT público nesta página do tópico.')
            else:
                self.status.set(f'{len(self.results)} tópico(s). Selecione um para ver os arquivos.' if self.results else
                                'Nenhum tópico nesta página. Tente outro nome ou avance, se disponível.')
            if actual_query:
                if self.results:
                    self.status.set(f'{len(self.results)} tópico(s) na lista pública. Selecione um para ver os arquivos.')
                elif self.next_url:
                    self.status.set('Nenhum tópico no trecho consultado. Use Continuar busca para verificar mais páginas.')
                else:
                    self.status.set('Não encontrei tópicos com esse nome no trecho consultado da lista pública.')
        search_term = self.query.get().strip()
        if not self.busy:
            self.status_before_load = self.status.get()
        self.run(request, display)

    def render_results(self):
        self.box.delete(0, 'end')
        for name, _ in self.results:
            self.box.insert('end', name)
        if self.results:
            self.box.selection_set(0)
        self.update_download_buttons()

    def search(self):
        self.load(forum.search_url(self.query.get().strip()), 'topics', navigation='reset')

    def browser(self):
        webbrowser.open(self.topic or forum.search_url(self.query.get().strip()))

    def advance(self):
        if self.next_url:
            self.load(self.next_url, self.current[1], self.topic, query=self.filter_query, title=self.topic_title)

    def back(self):
        if self.history and not self.busy:
            (self.current, self.topic, self.filter_query, self.topic_title,
             self.results, self.next_url, status) = self.history.pop()
            self.render_results()
            self.status.set(status)

    def selection(self):
        if self.box.curselection():
            return self.results[self.box.curselection()[0]]
        return None

    def continue_flow(self):
        item = self.selection()
        if not item or self.busy:
            return
        if self.current[1] == 'topics':
            self.load(item[1], 'attachments', item[1], title=item[0])
        else:
            self.choose_destination(item[0], lambda: forum.table_bytes(item[1]))

    def choose_destination(self, name, read_data):
        app = self.app
        previous = app.pages.pop('catalog_destination', None)
        if previous is not None:
            previous.destroy()
        panel = tk.Frame(app.content, bg=PAGE_BG)
        app.pages['catalog_destination'] = panel
        body = tk.Frame(panel, bg=PAGE_BG)
        body.pack(fill='both', expand=True, padx=20, pady=14)

        def finish():
            app.pages.pop('catalog_destination', None)
            panel.destroy()
            app.show_page('catalog')

        self.button(body, '← Voltar', finish).pack(anchor='w')
        label(body, '3  /  DESTINO', ACCENT).pack(anchor='w', pady=(10, 0))
        label(body, 'Onde salvar a tabela?', size=19).pack(anchor='w')
        label(body, name, UI_MUTED, wraplength=480, justify='left').pack(anchor='w', pady=(0, 12))

        def download():
            finish()
            self.save_download(name, read_data)

        def link():
            def attach(game, title, exe):
                def complete(data):
                    try:
                        path = app.attach_catalog_table(game, title, exe, name, data)
                    except (OSError, ValueError) as exc:
                        self.status.set(str(exc))
                        return
                    self.status.set(f'Tabela vinculada: {path}')
                    app.show_page('catalog')
                # O seletor retorna ao destino; em seguida mostramos o progresso no catálogo.
                panel.after_idle(lambda: (finish(), self.run(read_data, complete, f'Preparando {name}…')))
            choose_game(app, attach, self.button, filename=name, confirm_text='Salvar e vincular')

        for title, detail, action in (
            ('Salvar em Downloads', 'Guarda o arquivo na biblioteca sem associar a um jogo.', download),
            ('Vincular a um jogo', 'Escolha um jogo instalado ou cadastre um novo.', link),
        ):
            card = tk.Frame(body, bg=PAGE_BG, highlightthickness=1, highlightbackground=UI_BORDER)
            card.pack(fill='x', pady=(0, 8))
            self.button(card, title, action, width=170, fg=ACCENT).pack(anchor='w', padx=10, pady=(8, 2))
            label(card, detail, UI_MUTED, wraplength=450, justify='left').pack(anchor='w', padx=10, pady=(0, 8))
        label(body, 'O arquivo não será aberto automaticamente.', UI_MUTED).pack(anchor='w', pady=4)
        app.show_page('catalog_destination')

    def save_download(self, name, read_data):
        folder = Path(self.app.store.root()) / 'Downloads FearLess'

        def complete(path):
            self.status.set(f'Download concluído: {path}')
            self.app.refresh_tables()

        self.run(lambda: forum.save_table(folder, name, read_data()), complete,
                 f'Baixando {name}…')

    def import_local(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(parent=self.app.root, filetypes=[('Cheat Table', '*.ct *.CT')])
        if not path:
            return
        try:
            with open(path, 'rb') as stream:
                data = stream.read(forum.MAX_TABLE + 1)
            if len(data) > forum.MAX_TABLE or Path(path).suffix.lower() != '.ct':
                raise ValueError('Selecione uma tabela .CT de até 20 MiB.')
            self.choose_destination(Path(path).name, lambda: data)
        except (OSError, ValueError) as exc:
            self.status.set(str(exc))
