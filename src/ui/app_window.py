"""Janela principal do Manga_Downloader_Pro (CustomTkinter, modo escuro).

Mantém todas as funções da interface original: presets de dispositivo,
análise de links, atribuição de volume/capa, seleção total/por faixa,
download da fila e conversão de pastas locais. O status de cada capítulo
mostra a contagem real de páginas (ex.: ``Incompleto (10/12)``).

Novidades da v1.1.0: preferências persistentes (preset, ajustes, pasta de
saída e últimos metadados), botão Cancelar com retomada pelo manifesto,
escolha/abertura da pasta de saída e metadados opcionais (autor, gênero,
ano) na barra lateral.
"""

import os
import threading
from tkinter import filedialog, messagebox

import customtkinter as ctk

from src.core.config import (
    APP_GEOMETRY,
    APP_MIN_SIZE,
    APP_TITLE,
    DEFAULT_DOWNLOAD_DIR,
    DEVICE_PRESETS,
)
from src.core.engine import MangaEngine
from src.core.paths import abrir_pasta
from src.core.preferences import carregar_preferencias, salvar_preferencias
from src.core.logger import logger

ctk.set_appearance_mode("Dark")


class MangaApp(ctk.CTk):
    """Janela principal: opções na lateral, capítulos e ações na área central."""

    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry(APP_GEOMETRY)
        self.minsize(*APP_MIN_SIZE)
        self.engine = MangaEngine()
        self.widgets = []
        self.info = {}
        self.preferencias = carregar_preferencias()
        self.base_dir = self.preferencias["pasta_saida"] or DEFAULT_DOWNLOAD_DIR
        self.cancel_event = threading.Event()
        self._pronto = False  # só salva preferências depois de montar a tela

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._montar_sidebar()
        self._montar_area_principal()
        self._aplicar_preferencias()
        self._pronto = True
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------
    # Construção da interface
    # ------------------------------------------------------------------
    def _montar_sidebar(self):
        """Barra lateral com preset, formato e ajustes visuais."""
        self.sidebar = ctk.CTkScrollableFrame(self, width=340, corner_radius=0)
        self.sidebar.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=10, pady=10)

        self._rotulo_sidebar("📱 Perfil do aparelho")
        self.presets = DEVICE_PRESETS
        self.combo_dev = ctk.CTkComboBox(
            self.sidebar, values=list(self.presets.keys()),
            command=self._on_device_change)
        self.combo_dev.pack(pady=5, padx=15, fill="x")

        fr_res = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        fr_res.pack(fill="x", padx=15, pady=2)
        self.entry_w = ctk.CTkEntry(fr_res, width=70, placeholder_text="Largura")
        self.entry_w.pack(side="left", padx=(0, 5))
        ctk.CTkLabel(fr_res, text="x").pack(side="left")
        self.entry_h = ctk.CTkEntry(fr_res, width=70, placeholder_text="Altura")
        self.entry_h.pack(side="left", padx=(5, 0))

        self._rotulo_sidebar("📂 Formato de saída")
        self.combo_fmt = ctk.CTkComboBox(
            self.sidebar, values=["epub", "pdf", "cbz"],
            command=lambda _v: self._salvar_preferencias())
        self.combo_fmt.pack(pady=5, padx=15, fill="x")

        self._rotulo_sidebar("📖 Página dupla")
        self.var_double_page = ctk.StringVar(value="Rotacionar")
        self.seg_double_page = ctk.CTkSegmentedButton(
            self.sidebar, values=["Dividir", "Rotacionar", "Manter"],
            variable=self.var_double_page)
        self.seg_double_page.pack(pady=4, padx=15, fill="x")

        self._rotulo_sidebar("🔍 Redimensionamento")
        self.var_resize_mode = ctk.StringVar(value="Keep")
        self.seg_resize_mode = ctk.CTkSegmentedButton(
            self.sidebar, values=["Keep", "Stretch", "Zoom"],
            variable=self.var_resize_mode)
        self.seg_resize_mode.pack(pady=4, padx=15, fill="x")

        self._rotulo_sidebar("⚙️ Ajustes visuais finos")
        self.var_rtl = ctk.BooleanVar(value=True)
        self.chk_rtl = ctk.CTkCheckBox(
            self.sidebar, text="Leitura oriental (RTL)", variable=self.var_rtl)
        self.chk_rtl.pack(pady=4, padx=15, anchor="w")
        self.var_autocrop = ctk.BooleanVar(value=True)
        self.chk_autocrop = ctk.CTkCheckBox(
            self.sidebar, text="Auto-crop (remover bordas)", variable=self.var_autocrop)
        self.chk_autocrop.pack(pady=4, padx=15, anchor="w")
        self.var_gray = ctk.BooleanVar(value=True)
        self.chk_gray = ctk.CTkCheckBox(
            self.sidebar, text="Forçar tons de cinza", variable=self.var_gray)
        self.chk_gray.pack(pady=4, padx=15, anchor="w")

        self.lbl_contrast_val = self._slider_sidebar(
            "Contraste (1.0 = original):", 1.0, 2.0, 10, 1.2,
            lambda v: f"{v:.1f}")
        self.slider_contrast = self._ultimo_slider
        self.lbl_qual = self._slider_sidebar(
            "Qualidade da imagem:", 50, 100, 50, 85, lambda v: f"{int(v)}%")
        self.slider_qual = self._ultimo_slider

        # Metadados opcionais: vão para ComicInfo/PDF/EPUB se preenchidos.
        self._rotulo_sidebar("🏷️ Metadados (opcional)")
        self.entry_autor = ctk.CTkEntry(
            self.sidebar, placeholder_text="Autor")
        self.entry_autor.pack(pady=3, padx=15, fill="x")
        self.entry_genero = ctk.CTkEntry(
            self.sidebar, placeholder_text="Gênero (ex.: Ação, Fantasia)")
        self.entry_genero.pack(pady=3, padx=15, fill="x")
        self.entry_ano = ctk.CTkEntry(
            self.sidebar, placeholder_text="Ano (ex.: 2024)")
        self.entry_ano.pack(pady=3, padx=15, fill="x")
        for entrada in (self.entry_autor, self.entry_genero, self.entry_ano):
            entrada.bind("<FocusOut>", lambda _e: self._salvar_preferencias())

        # Pasta de saída: escolhida uma vez, lembrada nas próximas aberturas.
        self._rotulo_sidebar("💾 Pasta de saída")
        self.entry_saida = ctk.CTkEntry(self.sidebar)
        self.entry_saida.pack(pady=3, padx=15, fill="x")
        fr_saida = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        fr_saida.pack(fill="x", padx=15, pady=2)
        fr_saida.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(fr_saida, text="Escolher pasta", fg_color="#005580",
                      height=28, command=self.escolher_pasta_saida).grid(
            row=0, column=0, sticky="ew", padx=(0, 3))
        ctk.CTkButton(fr_saida, text="Abrir pasta", fg_color="#333333",
                      height=28, command=self.abrir_pasta_saida).grid(
            row=0, column=1, sticky="ew", padx=(3, 0))

        self.btn_local = ctk.CTkButton(
            self.sidebar, text="Converter pastas locais", fg_color="#005580",
            command=self.convert_local_folders)
        self.btn_local.pack(pady=(20, 10), padx=20, fill="x")

    def _rotulo_sidebar(self, texto):
        """Título de seção da barra lateral."""
        ctk.CTkLabel(self.sidebar, text=texto, font=("Arial", 13, "bold"),
                     text_color="#00a8cc").pack(anchor="w", padx=10, pady=(15, 5))

    def _slider_sidebar(self, rotulo, minimo, maximo, passos, inicial, formatar):
        """Slider com rótulo e valor ao lado; devolve o rótulo do valor."""
        ctk.CTkLabel(self.sidebar, text=rotulo, font=("Arial", 11)).pack(
            anchor="w", padx=15, pady=(10, 0))
        frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        frame.pack(fill="x", padx=15, pady=2)
        lbl_valor = ctk.CTkLabel(frame, text=formatar(inicial), font=("Arial", 11))
        lbl_valor.pack(side="right")
        slider = ctk.CTkSlider(
            frame, from_=minimo, to=maximo, number_of_steps=passos,
            command=lambda v: (lbl_valor.configure(text=formatar(v)),
                               self._salvar_preferencias()))
        slider.set(inicial)
        slider.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self._ultimo_slider = slider
        return lbl_valor

    def _montar_area_principal(self):
        """Área central: título, links, atribuição, seleção e lista de capítulos."""
        self.main = ctk.CTkFrame(self, fg_color="transparent")
        self.main.grid(row=0, column=1, sticky="nsew", padx=10, pady=10)
        self.main.grid_columnconfigure(0, weight=1)
        self.main.grid_rowconfigure(4, weight=1)

        self.entry_title = ctk.CTkEntry(
            self.main, placeholder_text="Título do mangá (obrigatório)", height=35)
        self.entry_title.grid(row=0, column=0, columnspan=2, sticky="ew", padx=5, pady=(0, 5))

        self.txt_urls = ctk.CTkTextbox(self.main, height=70)
        self.txt_urls.grid(row=1, column=0, sticky="nsew", padx=5, pady=0)
        self.txt_urls.insert("0.0", "Cole os links dos capítulos aqui (um por linha)...")
        self.txt_urls.bind(
            "<FocusIn>",
            lambda _e: self.txt_urls.delete("0.0", "end")
            if "Cole os links" in self.txt_urls.get("1.0", "end-1c") else None)

        self.btn_analyze = ctk.CTkButton(
            self.main, text="CARREGAR\nLINKS", width=100, command=self.analyze_chapters)
        self.btn_analyze.grid(row=1, column=1, sticky="nsew", padx=5, pady=0)

        # Atribuição de volume/capa aos capítulos marcados.
        fr_assign = ctk.CTkFrame(self.main, fg_color="#1a1a1a", corner_radius=6)
        fr_assign.grid(row=2, column=0, columnspan=2, sticky="ew", padx=5, pady=(10, 5))
        for coluna in range(1, 5):
            fr_assign.grid_columnconfigure(coluna, weight=1)
        ctk.CTkLabel(fr_assign, text="Vol:", font=("Arial", 11, "bold")).grid(
            row=0, column=0, sticky="e", padx=(10, 2), pady=5)
        self.entry_assign = ctk.CTkEntry(
            fr_assign, placeholder_text="Ex: Vol 01", height=28)
        self.entry_assign.grid(row=0, column=1, sticky="ew", padx=2, pady=5)
        ctk.CTkButton(fr_assign, text="Definir vol", fg_color="#005580", height=28,
                      command=self.assign_volume).grid(row=0, column=2, sticky="ew", padx=2, pady=5)
        ctk.CTkButton(fr_assign, text="Definir capa", fg_color="#b35900", height=28,
                      command=self.assign_cover).grid(row=0, column=3, sticky="ew", padx=2, pady=5)
        ctk.CTkButton(fr_assign, text="Resetar", fg_color="#800000", height=28,
                      command=self.reset_selection).grid(row=0, column=4, sticky="ew", padx=(2, 10), pady=5)

        # Seleção em massa dos capítulos.
        fr_selection = ctk.CTkFrame(self.main, fg_color="transparent")
        fr_selection.grid(row=3, column=0, columnspan=2, sticky="ew", padx=5, pady=0)
        for coluna in range(3):
            fr_selection.grid_columnconfigure(coluna, weight=1)
        ctk.CTkButton(fr_selection, text="Selecionar tudo", fg_color="#333", height=26,
                      command=self.select_all).grid(row=0, column=0, sticky="ew", padx=2)
        ctk.CTkButton(fr_selection, text="Selecionar faixa", fg_color="#333", height=26,
                      command=self.select_range).grid(row=0, column=1, sticky="ew", padx=2)
        ctk.CTkButton(fr_selection, text="Desmarcar tudo", fg_color="#555", height=26,
                      command=self.clear_selection).grid(row=0, column=2, sticky="ew", padx=2)

        self.scroll = ctk.CTkScrollableFrame(
            self.main,
            label_text="Capítulos (as caixas servem só para atribuir volume/capa)")
        self.scroll.grid(row=4, column=0, columnspan=2, sticky="nsew", padx=5, pady=(5, 10))

        self.progress_bar = ctk.CTkProgressBar(self.main, height=15)
        self.progress_bar.grid(row=5, column=0, sticky="ew", padx=5, pady=(0, 5))
        self.progress_bar.set(0)
        self.btn_go = ctk.CTkButton(
            self.main, text="Iniciar download", height=35, fg_color="green",
            font=("Arial", 12, "bold"), command=self.start_process)
        self.btn_go.grid(row=5, column=1, sticky="ew", padx=5, pady=(0, 5))

        self.lbl_status_geral = ctk.CTkLabel(
            self.main, text="", font=("Arial", 11), text_color="#aaaaaa")
        self.lbl_status_geral.grid(row=6, column=0, sticky="w", padx=5, pady=(0, 5))
        self.btn_cancel = ctk.CTkButton(
            self.main, text="Cancelar", height=30, fg_color="#800000",
            state="disabled", command=self.cancelar)
        self.btn_cancel.grid(row=6, column=1, sticky="ew", padx=5, pady=(0, 5))

    # ------------------------------------------------------------------
    # Preferências, pasta de saída e cancelamento
    # ------------------------------------------------------------------
    def _aplicar_preferencias(self):
        """Restaura preset/ajustes/pasta/metadados salvos na última sessão."""
        prefs = self.preferencias
        preset = prefs["preset"] if prefs["preset"] in self.presets else "Kindle Paperwhite 11"
        self.combo_dev.set(preset)
        self._on_device_change(preset)
        if preset == "Custom":
            # No Custom os ajustes salvos mandam; nos presets, o preset manda.
            self.combo_fmt.set(prefs["formato"])
            for entrada, chave in ((self.entry_w, "largura"),
                                   (self.entry_h, "altura")):
                entrada.delete(0, "end")
                entrada.insert(0, prefs[chave])
            self.var_rtl.set(prefs["rtl"])
            self.var_autocrop.set(prefs["autocrop"])
            self.var_gray.set(prefs["grayscale"])
            self.var_double_page.set(prefs["pagina_dupla"])
            self.var_resize_mode.set(prefs["resize"])
            self.slider_contrast.set(prefs["contraste"])
            self.lbl_contrast_val.configure(text=f"{prefs['contraste']:.1f}")
            self.slider_qual.set(prefs["qualidade"])
            self.lbl_qual.configure(text=f"{int(prefs['qualidade'])}%")
        for entrada, chave in ((self.entry_autor, "autor"),
                               (self.entry_genero, "genero"),
                               (self.entry_ano, "ano")):
            if prefs[chave]:
                entrada.insert(0, prefs[chave])
        self.entry_saida.insert(0, self.base_dir)
        # Salva ao alterar qualquer ajuste visual (sem links, sem senhas).
        for variavel in (self.var_rtl, self.var_autocrop, self.var_gray,
                         self.var_double_page, self.var_resize_mode):
            variavel.trace_add("write", lambda *_a: self._salvar_preferencias())

    def _coletar_preferencias(self):
        """Foto atual da interface, só com o que pode ser persistido."""
        return {
            "preset": self.combo_dev.get(),
            "formato": self.combo_fmt.get(),
            "largura": self.entry_w.get().strip(),
            "altura": self.entry_h.get().strip(),
            "rtl": self.var_rtl.get(),
            "autocrop": self.var_autocrop.get(),
            "grayscale": self.var_gray.get(),
            "contraste": float(self.slider_contrast.get()),
            "qualidade": int(self.slider_qual.get()),
            "pagina_dupla": self.var_double_page.get(),
            "resize": self.var_resize_mode.get(),
            "pasta_saida": self.entry_saida.get().strip() or self.base_dir,
            "autor": self.entry_autor.get().strip(),
            "genero": self.entry_genero.get().strip(),
            "ano": self.entry_ano.get().strip(),
        }

    def _salvar_preferencias(self):
        """Grava as preferências (atômico); chamado ao alterar e ao fechar."""
        if not getattr(self, "_pronto", False):
            return
        self.preferencias = self._coletar_preferencias()
        self.base_dir = self.preferencias["pasta_saida"]
        salvar_preferencias(self.preferencias)

    def escolher_pasta_saida(self):
        """Escolhe a pasta onde os arquivos convertidos serão salvos."""
        pasta = filedialog.askdirectory(
            title="Pasta de saída", initialdir=self.base_dir
            if os.path.isdir(self.base_dir) else None)
        if pasta:
            self.base_dir = pasta
            self.entry_saida.delete(0, "end")
            self.entry_saida.insert(0, pasta)
            self._salvar_preferencias()

    def abrir_pasta_saida(self):
        """Abre a pasta de saída no gerenciador de arquivos do sistema."""
        pasta = self.entry_saida.get().strip() or self.base_dir
        self.base_dir = pasta
        if not abrir_pasta(pasta):
            messagebox.showerror(
                "Erro", f"Não consegui abrir a pasta:\n{pasta}")

    def get_metadata_extra(self):
        """Autor/gênero/ano preenchidos; ano inválido devolve None (avisar)."""
        ano = self.entry_ano.get().strip()
        if ano and not (ano.isdigit() and len(ano) == 4):
            return None
        extras = {}
        if self.entry_autor.get().strip():
            extras["autor"] = self.entry_autor.get().strip()
        if self.entry_genero.get().strip():
            extras["genero"] = self.entry_genero.get().strip()
        if ano:
            extras["ano"] = int(ano)
        return extras

    def cancelar(self):
        """Pede o cancelamento seguro do download/conversão em andamento."""
        self.cancel_event.set()
        self.btn_cancel.configure(state="disabled", text="Cancelando...")
        self.lbl_status_geral.configure(
            text="Cancelando com segurança (o progresso fica salvo)...")

    def _inicio_trabalho(self):
        """Prepara a tela para download/conversão: cancelar liberado."""
        self.cancel_event = threading.Event()
        self._salvar_preferencias()
        self.btn_cancel.configure(state="normal", text="Cancelar")
        self.lbl_status_geral.configure(text="")

    def _fim_trabalho(self):
        """Volta a tela ao estado de repouso ao terminar/cancelar."""
        self.btn_cancel.configure(state="disabled", text="Cancelar")

    # ------------------------------------------------------------------
    # Presets e opções
    # ------------------------------------------------------------------
    def _on_device_change(self, val):
        """Aplica o preset escolhido; só o Custom libera edição manual."""
        preset = self.presets.get(val)
        if not preset:
            return
        controlados = [
            self.entry_w, self.entry_h, self.seg_double_page, self.chk_rtl,
            self.chk_autocrop, self.seg_resize_mode, self.chk_gray,
            self.slider_contrast, self.slider_qual, self.combo_fmt,
        ]
        for widget in controlados:
            widget.configure(state="normal")

        self.combo_fmt.set(preset["fmt"])
        self.entry_w.delete(0, "end")
        self.entry_w.insert(0, preset["w"])
        self.entry_h.delete(0, "end")
        self.entry_h.insert(0, preset["h"])
        self.var_rtl.set(preset["rtl"])
        self.var_autocrop.set(preset["crop"])
        self.var_resize_mode.set(preset["resize"])
        self.var_gray.set(preset["gray"])
        self.slider_contrast.set(preset["contrast_val"])
        self.lbl_contrast_val.configure(text=f"{preset['contrast_val']:.1f}")
        self.slider_qual.set(preset["qual"])
        self.lbl_qual.configure(text=f"{int(preset['qual'])}%")
        self.var_double_page.set(preset["dp_mode"])

        if val != "Custom":
            for widget in controlados:
                widget.configure(state="disabled")
        else:
            self.combo_fmt.configure(state="readonly")
        self._salvar_preferencias()

    def get_options(self):
        """Opções atuais da interface, no formato esperado pelo motor/conversor."""
        largura = self.entry_w.get()
        altura = self.entry_h.get()
        return {
            "rtl": self.var_rtl.get(),
            "autocrop": self.var_autocrop.get(),
            "grayscale": self.var_gray.get(),
            "contrast": self.slider_contrast.get() > 1.0,
            "contrast_factor": float(self.slider_contrast.get()),
            "width": int(largura) if largura.isdigit() else 0,
            "height": int(altura) if altura.isdigit() else 0,
            "double_page_mode": self.var_double_page.get(),
            "quality": int(self.slider_qual.get()),
            "resize_mode": self.var_resize_mode.get(),
        }

    # ------------------------------------------------------------------
    # Atribuição de volume/capa e seleção
    # ------------------------------------------------------------------
    def assign_volume(self):
        """Atribui o volume digitado aos capítulos marcados."""
        nome_volume = self.entry_assign.get().strip()
        if not nome_volume:
            messagebox.showwarning("Aviso", "Digite o nome do volume na caixa ao lado.")
            return
        for widget in self.widgets:
            if widget["var"].get():
                widget["data"]["vol"] = nome_volume
                capa = " | 🖼️ Capa OK" if widget["data"].get("cover") else ""
                widget["lbl_vol"].configure(text=f"📁 {nome_volume}{capa}")

    def assign_cover(self):
        """Atribui a imagem escolhida como capa dos capítulos marcados."""
        selecionados = [w for w in self.widgets if w["var"].get()]
        if not selecionados:
            messagebox.showwarning(
                "Aviso", "Marque pelo menos um capítulo para atribuir a capa.")
            return
        caminho = filedialog.askopenfilename(
            filetypes=[("Imagens", "*.jpg;*.png;*.webp")])
        if caminho:
            for widget in selecionados:
                widget["data"]["cover"] = caminho
                prefixo = (f"📁 {widget['data']['vol']}"
                           if widget["data"].get("vol") else "📄 Individual")
                widget["lbl_vol"].configure(text=f"{prefixo} | 🖼️ Capa OK")

    def reset_selection(self):
        """Limpa volume/capa dos capítulos marcados."""
        for widget in self.widgets:
            if widget["var"].get():
                widget["data"]["vol"] = None
                widget["data"]["cover"] = None
                widget["lbl_vol"].configure(text="📄 Individual")

    def select_all(self):
        """Marca todos os capítulos."""
        for widget in self.widgets:
            widget["var"].set(True)

    def clear_selection(self):
        """Desmarca todos os capítulos."""
        for widget in self.widgets:
            widget["var"].set(False)

    def select_range(self):
        """Marca os capítulos dentro da faixa de números digitada (ex.: 10-25)."""
        dialogo = ctk.CTkInputDialog(
            text="Digite a faixa (ex.: 10-25):", title="Seleção por faixa")
        entrada = dialogo.get_input()
        if entrada and "-" in entrada:
            try:
                inicio, fim = map(float, entrada.split("-", 1))
            except ValueError:
                messagebox.showerror(
                    "Erro", "Formato inválido. Use número-número (ex.: 1-15).")
                return
            for widget in self.widgets:
                widget["var"].set(inicio <= widget["data"]["num"] <= fim)

    # ------------------------------------------------------------------
    # Análise, download e conversão local (sempre em thread separada)
    # ------------------------------------------------------------------
    def analyze_chapters(self):
        """Valida título/links e dispara a análise em segundo plano."""
        urls = self.txt_urls.get("1.0", "end-1c").strip().split("\n")
        titulo = self.entry_title.get().strip()
        if not titulo:
            messagebox.showerror("Aviso", "Digite o título do mangá.")
            return
        if not urls or not urls[0].strip():
            messagebox.showerror("Aviso", "Cole os links dos capítulos.")
            return
        threading.Thread(target=self._thread_analyze,
                         args=(urls, titulo), daemon=True).start()

    def _thread_analyze(self, urls, titulo):
        """Roda a análise fora da thread da interface e atualiza a tela."""
        self.after(0, lambda: self.btn_analyze.configure(
            state="disabled", text="Analisando\nHTML..."))
        info, capitulos, mensagem = self.engine.analyze_links(urls, titulo)
        if capitulos:
            self.info = info
            self.after(0, lambda: self._populate_list(capitulos))
            if mensagem != "OK":
                self.after(0, lambda: messagebox.showinfo("Sites", mensagem))
        else:
            self.after(0, lambda: messagebox.showerror("Erro de leitura", mensagem))
        self.after(0, lambda: self.btn_analyze.configure(
            state="normal", text="CARREGAR\nLINKS"))

    def _populate_list(self, capitulos):
        """Recria a lista de capítulos na tela."""
        for widget in self.widgets:
            widget["frame"].destroy()
        self.widgets = []
        for indice, capitulo in enumerate(capitulos):
            capitulo["vol"] = None
            capitulo["cover"] = None
            capitulo["gui_id"] = indice

            frame = ctk.CTkFrame(self.scroll, fg_color="transparent", height=25)
            frame.pack(fill="x", pady=1)
            frame.pack_propagate(False)

            variavel = ctk.BooleanVar(value=True)
            ctk.CTkCheckBox(frame, text=capitulo["name"], variable=variavel,
                            width=140, checkbox_width=18, checkbox_height=18,
                            font=("Arial", 12)).pack(side="left", padx=5, pady=2)
            lbl_vol = ctk.CTkLabel(frame, text="📄 Individual", text_color="#888",
                                   anchor="w", font=("Arial", 11))
            lbl_vol.pack(side="left", padx=5, expand=True, fill="x")
            lbl_status = ctk.CTkLabel(frame, text="", width=130, font=("Arial", 11))
            lbl_status.pack(side="right", padx=5)

            self.widgets.append({
                "var": variavel, "lbl_vol": lbl_vol, "lbl_status": lbl_status,
                "data": capitulo, "frame": frame,
            })

    def start_process(self):
        """Dispara o download/conversão da fila em segundo plano."""
        fila = [w["data"] for w in self.widgets]
        if not fila:
            messagebox.showwarning("Aviso", "Nenhum capítulo carregado para baixar.")
            return
        extras = self.get_metadata_extra()
        if extras is None:
            messagebox.showerror("Aviso", "Ano inválido: use 4 dígitos (ex.: 2024).")
            return
        for widget in self.widgets:
            widget["lbl_status"].configure(text="Aguardando...", text_color="gray")
        self.btn_go.configure(state="disabled")
        self.progress_bar.set(0)
        self._inicio_trabalho()
        threading.Thread(target=self._thread_download,
                         args=(fila, extras), daemon=True).start()

    def _thread_download(self, fila, extras):
        """Executa a fila e mostra o resumo real (completos x incompletos)."""
        formato = self.combo_fmt.get()
        opcoes = self.get_options()
        resumo = self.engine.download_queue(
            fila, self.base_dir, formato, self._update_status,
            self.info.get("title", "Manga"), opcoes,
            cancel_event=self.cancel_event, metadata_extra=extras)
        logger.info("Lote concluído: %s", resumo)
        texto = (f"Capítulos completos: {resumo['completos']}/{resumo['capitulos']}\n"
                 f"Incompletos: {resumo['incompletos']}")
        if resumo.get("cancelados"):
            texto += (f"\nCancelados: {resumo['cancelados']} "
                      "(retome depois: o progresso foi salvo)")
        self.after(0, lambda: [
            self.btn_go.configure(state="normal"),
            self._fim_trabalho(),
            self.lbl_status_geral.configure(text=texto.replace("\n", " · ")),
            messagebox.showinfo("Concluído", f"Processamento terminado!\n\n{texto}"),
        ])

    def _update_status(self, indice, mensagem, progresso):
        """Atualiza status do capítulo e barra de progresso (na thread da UI)."""
        if mensagem.startswith("Pronto"):
            cor = "green"
        elif mensagem.startswith("Cancelado"):
            cor = "gray"
        elif mensagem.startswith("Incompleto"):
            cor = "red"
        else:
            cor = "orange"
        self.after(0, lambda: [
            self.widgets[indice]["lbl_status"].configure(text=mensagem, text_color=cor),
            self.progress_bar.set(progresso),
        ])

    def convert_local_folders(self):
        """Escolhe a pasta do mangá e converte os volumes locais."""
        diretorio = filedialog.askdirectory(title="Selecione a pasta principal do mangá")
        if not diretorio:
            return
        extras = self.get_metadata_extra()
        if extras is None:
            messagebox.showerror("Aviso", "Ano inválido: use 4 dígitos (ex.: 2024).")
            return
        formato = self.combo_fmt.get()
        opcoes = self.get_options()
        self.btn_local.configure(text="Processando...", state="disabled")
        self.btn_go.configure(state="disabled")
        self.progress_bar.set(0)
        self._inicio_trabalho()
        threading.Thread(target=self._thread_local_conversion,
                         args=(diretorio, formato, opcoes, extras),
                         daemon=True).start()

    def _thread_local_conversion(self, diretorio, formato, opcoes, extras):
        """Converte as pastas locais fora da thread da interface."""
        sucesso = self.engine.convert_local_volumes(
            diretorio, formato, self._update_local_status, opcoes,
            cancel_event=self.cancel_event, metadata_extra=extras)
        logger.info("Conversão local concluída (sucesso=%s).", sucesso)
        self.after(0, lambda: [
            self.btn_go.configure(state="normal"),
            self._fim_trabalho(),
            self.btn_local.configure(text="Converter pastas locais", state="normal"),
            messagebox.showinfo(
                "Concluído",
                "Conversão local terminada!" if sucesso
                else "A conversão local terminou com erro; veja o log."),
        ])

    def _update_local_status(self, mensagem, progresso):
        """Mostra o andamento da conversão local no botão e na barra."""
        self.after(0, lambda: [
            self.btn_local.configure(text=mensagem) if mensagem != "Pronto" else None,
            self.progress_bar.set(progresso),
        ])

    def on_close(self):
        """Ao fechar, salva preferências, limpa o cache e encerra a janela."""
        self._salvar_preferencias()
        if self.info.get("title"):
            try:
                self.engine.clear_cache(self.base_dir, self.info["title"])
            except Exception as erro:
                logger.warning("Não consegui limpar o cache ao fechar: %s", erro)
        self.destroy()
