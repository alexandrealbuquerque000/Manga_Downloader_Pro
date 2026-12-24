"""Janela principal do Manga_Downloader_Pro (CustomTkinter).

Identidade ameixa/coral/menta (``src/ui/theme.py``) com refino visual
sobre a v1.3.0: cabeçalho com faixa degradê da marca e pílula de
estado, seções com barra de acento e divisórias, foco em menta,
hover nas linhas de capítulo, contador de seleção, progresso animado
com percentual e cor pelo desfecho, controles desabilitados
visivelmente apagados, tooltips nas ações principais, barra lateral
que se ajusta à largura da janela e abertura com fade suave. Seletor
de tipo de leitura em destaque (Automático/Mangá/Manhwa), hierarquia
clara de botões (primário coral, perigo em contorno vermelho) e lista
de capítulos em linhas-cartão com status em pílula colorida por
significado.

Todas as funções seguem as mesmas: presets de dispositivo, análise de
links, atribuição de volume/capa, seleção total/por faixa, download da
fila com cancelamento e retomada, pasta de saída, metadados opcionais,
preferências persistentes e conversão de pastas locais. O status de
cada capítulo distingue página removida de propósito (``Pronto (11
páginas • 1 removida)``, verde) de falta real (``Incompleto (10/12)``,
âmbar).
"""

import os
import threading
from tkinter import filedialog, messagebox

import customtkinter as ctk

from src.core.config import (
    APP_GEOMETRY,
    APP_MIN_SIZE,
    APP_TITLE,
    APP_VERSION,
    DEFAULT_DOWNLOAD_DIR,
    DEVICE_PRESETS,
)
from src.core.engine import MangaEngine
from src.core.paths import abrir_pasta
from src.core.preferences import carregar_preferencias, salvar_preferencias
from src.core.logger import logger
from src.ui import theme

ctk.set_appearance_mode("Dark")


class MangaApp(ctk.CTk):
    """Janela principal: cabeçalho, opções na lateral, capítulos e rodapé."""

    # Texto de ajuda da caixa de links (nunca é tratado como link).
    PLACEHOLDER_LINKS = "Cole os links dos capítulos aqui (um por linha)..."

    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} v{APP_VERSION}")
        self.geometry(APP_GEOMETRY)
        self.minsize(*APP_MIN_SIZE)
        self.configure(fg_color=theme.FUNDO)
        self.engine = MangaEngine()
        self.widgets = []
        self.info = {}
        self.preferencias = carregar_preferencias()
        self.base_dir = self.preferencias["pasta_saida"] or DEFAULT_DOWNLOAD_DIR
        self.cancel_event = threading.Event()
        self._pronto = False  # só salva preferências depois de montar a tela
        # Estado visual: progresso animado, pulso do indicador e timers.
        self._progresso_atual = 0.0
        self._progresso_alvo = 0.0
        self._estado_geral = "repouso"  # repouso | trabalhando | cancelando
        self._pulso_ligado = False
        self._resize_job = None
        self._dica_atual = None
        self._fechando = False

        # Grade geral: cabeçalho / conteúdo (lateral + principal) / rodapé.
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._montar_cabecalho()
        self._montar_sidebar()
        self._montar_area_principal()
        self._montar_rodape()
        self._aplicar_preferencias()
        self._pronto = True
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        # Responsividade e atalho: redimensionar ajusta a lateral (com
        # debounce, para não redesenhar a cada pixel) e Ctrl+Enter
        # carrega os links de qualquer campo da área principal.
        self.bind("<Configure>", self._ao_redimensionar)
        self.bind_all("<Control-Return>", lambda _e: self.analyze_chapters())
        self._fade_in()

    # ------------------------------------------------------------------
    # Peças visuais reutilizáveis (cartão, seção, botão, campo)
    # ------------------------------------------------------------------
    def _cartao(self, pai, **kwargs):
        """Cartão de seção: superfície em camada, borda sutil, canto redondo."""
        return ctk.CTkFrame(
            pai, fg_color=theme.SUPERFICIE, border_width=1,
            border_color=theme.BORDA, corner_radius=theme.RAIO_CARTAO,
            **kwargs)

    def _titulo_secao(self, pai, texto, descricao=None, linha=None,
                      largura_descricao=300):
        """Título de seção com barra coral e descrição curta opcional.

        A barrinha coral à esquerda ancora o olhar em cada seção e
        separa visualmente os cartões sem precisar de mais bordas.
        Sem ``linha`` usa pack (cartões da lateral); com ``linha`` usa grid
        naquela linha (cartões da área principal, que são gradeados).
        """
        bloco = ctk.CTkFrame(pai, fg_color="transparent")
        cabeca = ctk.CTkFrame(bloco, fg_color="transparent")
        cabeca.pack(anchor="w", fill="x")
        ctk.CTkFrame(cabeca, width=4, height=16, corner_radius=2,
                     fg_color=theme.ACENTO).pack(side="left", padx=(0, 8))
        ctk.CTkLabel(cabeca, text=texto.upper(), font=theme.FONTE_SECAO,
                     text_color=theme.CIANO).pack(side="left")
        if descricao:
            ctk.CTkLabel(
                bloco, text=descricao, font=theme.FONTE_PEQUENA,
                text_color=theme.TEXTO_SUAVE, justify="left",
                wraplength=(largura_descricao if linha is None else 520),
            ).pack(anchor="w", pady=(3, 0))
        if linha is None:
            # Lateral é densa: respiro um pouco menor que o da área central.
            bloco.pack(anchor="w", fill="x", padx=theme.ESPACO,
                       pady=(10, 5))
        else:
            bloco.grid(row=linha, column=0, columnspan=2, sticky="w",
                       padx=theme.ESPACO,
                       pady=(theme.ESPACO, theme.ESPACO_PEQUENO))
        return bloco

    def _divisor(self, pai):
        """Linha fina que separa subseções dentro do mesmo cartão."""
        ctk.CTkFrame(pai, height=1, fg_color=theme.BORDA_SUAVE).pack(
            fill="x", padx=theme.ESPACO, pady=(6, 0))

    def _ligar_foco(self, widget):
        """Borda em menta enquanto o campo está focado; volta ao sair."""
        widget.bind("<FocusIn>", lambda _e: widget.configure(
            border_color=theme.FOCO), add="+")
        widget.bind("<FocusOut>", lambda _e: widget.configure(
            border_color=theme.BORDA), add="+")

    def _tooltip(self, widget, texto):
        """Dica flutuante discreta ao passar o mouse sobre a ação."""
        widget.bind("<Enter>", lambda _e: self._mostrar_tooltip(widget, texto),
                    add="+")
        widget.bind("<Leave>", lambda _e: self._esconder_tooltip(), add="+")
        widget.bind("<ButtonPress>", lambda _e: self._esconder_tooltip(),
                    add="+")

    def _mostrar_tooltip(self, widget, texto):
        self._esconder_tooltip()
        if self._fechando:
            return
        dica = ctk.CTkToplevel(self)
        dica.overrideredirect(True)
        dica.attributes("-topmost", True)
        ctk.CTkLabel(dica, text=texto, font=theme.FONTE_PEQUENA,
                     text_color=theme.TEXTO, fg_color=theme.SUPERFICIE_3,
                     corner_radius=theme.RAIO_CONTROLE).pack(
            ipadx=10, ipady=5)
        dica.update_idletasks()
        x = widget.winfo_rootx() + (widget.winfo_width() - dica.winfo_width()) // 2
        y = widget.winfo_rooty() - dica.winfo_height() - 6
        dica.geometry(f"+{max(0, x)}+{max(0, y)}")
        self._dica_atual = dica

    def _esconder_tooltip(self):
        if self._dica_atual is not None:
            try:
                self._dica_atual.destroy()
            except Exception:
                pass
            self._dica_atual = None

    def _botao(self, pai, texto, comando, tipo="secundario", altura=34,
               fonte=None, **kwargs):
        """Botão com a hierarquia do tema: primário, secundário ou perigo."""
        return ctk.CTkButton(
            pai, text=texto, command=comando, height=altura,
            corner_radius=theme.RAIO_CONTROLE, cursor="hand2",
            font=fonte or theme.FONTE_BOTAO,
            **theme.estilo_botao(tipo), **kwargs)

    def _primario_ativo(self, botao, ativo):
        """Liga/desliga botão primário apagando o fundo junto do texto.

        Só ``state="disabled"`` deixaria texto cinza sobre coral vivo;
        aqui o fundo também apaga enquanto o trabalho roda.
        """
        if ativo:
            botao.configure(state="normal", fg_color=theme.ACENTO,
                            hover_color=theme.ACENTO_HOVER,
                            text_color=theme.ACENTO_TEXTO)
        else:
            botao.configure(state="disabled", fg_color=theme.DESABILITADO,
                            hover_color=theme.DESABILITADO)

    def _campo(self, pai, placeholder="", altura=36, **kwargs):
        """Campo de entrada com as cores do tema e foco em menta."""
        campo = ctk.CTkEntry(
            pai, placeholder_text=placeholder, height=altura,
            corner_radius=theme.RAIO_CONTROLE, font=theme.FONTE_TEXTO,
            border_width=1, **theme.estilo_campo(), **kwargs)
        self._ligar_foco(campo)
        return campo

    def _combo(self, pai, valores, comando=None):
        """Combobox com as cores do tema, inclusive a lista suspensa."""
        combo = ctk.CTkComboBox(
            pai, values=valores, command=comando, height=36,
            corner_radius=theme.RAIO_CONTROLE, font=theme.FONTE_TEXTO,
            border_width=1, cursor="hand2",
            button_color=theme.ACENTO, button_hover_color=theme.ACENTO_HOVER,
            dropdown_fg_color=theme.SUPERFICIE_2,
            dropdown_hover_color=theme.SUPERFICIE_3,
            dropdown_text_color=theme.TEXTO,
            **theme.estilo_campo(com_placeholder=False))
        self._ligar_foco(combo)
        return combo

    def _segmentado(self, pai, valores, variavel):
        """Botão segmentado com seleção no violeta da marca."""
        return ctk.CTkSegmentedButton(
            pai, values=valores, variable=variavel, height=34,
            corner_radius=theme.RAIO_CONTROLE, font=theme.FONTE_PEQUENA,
            fg_color=theme.SUPERFICIE_2, selected_color=theme.ACENTO,
            selected_hover_color=theme.ACENTO_HOVER,
            unselected_color=theme.SUPERFICIE_2,
            unselected_hover_color=theme.SUPERFICIE_3,
            text_color=theme.TEXTO, text_color_disabled=theme.TEXTO_SUAVE)

    def _checkbox(self, pai, texto, variavel, **kwargs):
        """Checkbox com marca no violeta da marca."""
        return ctk.CTkCheckBox(
            pai, text=texto, variable=variavel, font=theme.FONTE_TEXTO,
            cursor="hand2",
            text_color=theme.TEXTO, text_color_disabled=theme.TEXTO_SUAVE,
            fg_color=theme.ACENTO,
            hover_color=theme.ACENTO_HOVER, border_color=theme.BORDA,
            checkbox_width=20, checkbox_height=20,
            corner_radius=6, **kwargs)

    # ------------------------------------------------------------------
    # Cabeçalho da marca
    # ------------------------------------------------------------------
    def _montar_cabecalho(self):
        """Faixa superior: marca, nome, subtítulo, estado e versão.

        À direita, a pílula de estado (repouso/trabalhando/cancelando)
        espelha o rodapé; embaixo, uma faixa fina coral→menta fecha o
        cabeçalho e amarra a identidade ameixa/coral/menta.
        """
        cabecalho = ctk.CTkFrame(self, fg_color="transparent")
        cabecalho.grid(row=0, column=0, columnspan=2, sticky="ew",
                       padx=theme.ESPACO, pady=(theme.ESPACO, 2))
        cabecalho.grid_columnconfigure(1, weight=1)

        # Selo da marca: quadrado coral sobre halo menta, com a inicial.
        anel = ctk.CTkFrame(cabecalho, width=60, height=60,
                            corner_radius=18, fg_color=theme.CIANO_SUAVE)
        anel.grid(row=0, column=0, rowspan=2, padx=(0, theme.ESPACO))
        anel.pack_propagate(False)
        ctk.CTkLabel(anel, text="M", width=52, height=52,
                     corner_radius=15, fg_color=theme.ACENTO,
                     text_color=theme.ACENTO_TEXTO,
                     font=(theme.FONTE, 26, "bold")).pack(expand=True)
        ctk.CTkLabel(cabecalho, text=APP_TITLE, font=theme.FONTE_TITULO,
                     text_color=theme.TEXTO).grid(
            row=0, column=1, sticky="sw")
        self.lbl_subtitulo = ctk.CTkLabel(
            cabecalho,
            text="Mangá e manhwa/webtoon sem corte e sem perder resolução — "
                 "EPUB, PDF e CBZ para o seu aparelho.",
            font=theme.FONTE_SUBTITULO, justify="left",
            text_color=theme.TEXTO_SUAVE)
        self.lbl_subtitulo.grid(row=1, column=1, sticky="nw")

        lado = ctk.CTkFrame(cabecalho, fg_color="transparent")
        lado.grid(row=0, column=2, rowspan=2, sticky="e")
        self.lbl_estado_topo = ctk.CTkLabel(
            lado, text="●  Pronto", height=28, corner_radius=theme.RAIO_PILULA,
            fg_color=theme.CIANO_SUAVE, text_color=theme.CIANO,
            font=theme.FONTE_ROTULO)
        self.lbl_estado_topo.pack(fill="x", pady=(0, 6), ipadx=12)
        ctk.CTkLabel(lado, text=f"versão {APP_VERSION}", height=24,
                     corner_radius=theme.RAIO_PILULA,
                     fg_color=theme.SUPERFICIE_2, text_color=theme.TEXTO_SUAVE,
                     font=theme.FONTE_PEQUENA).pack(fill="x", ipadx=12)

        # Faixa da marca: três segmentos do coral ao menta (degradê seco).
        faixa = ctk.CTkFrame(cabecalho, fg_color="transparent", height=3)
        faixa.grid(row=2, column=0, columnspan=3, sticky="ew",
                   pady=(theme.ESPACO_PEQUENO, 0))
        for coluna, (cor, peso) in enumerate(
                ((theme.ACENTO, 3), (theme.TRABALHANDO, 2), (theme.CIANO, 3))):
            faixa.grid_columnconfigure(coluna, weight=peso)
            ctk.CTkFrame(faixa, height=3, corner_radius=2,
                         fg_color=cor).grid(row=0, column=coluna, sticky="ew")

    # ------------------------------------------------------------------
    # Barra lateral: cartões de aparelho, saída, imagem, metadados e pasta
    # ------------------------------------------------------------------
    def _montar_sidebar(self):
        """Barra lateral rolável com os cartões de configuração."""
        self.sidebar = ctk.CTkScrollableFrame(
            self, width=348, fg_color="transparent",
            scrollbar_button_color=theme.SUPERFICIE_3,
            scrollbar_button_hover_color=theme.BORDA)
        self.sidebar.grid(row=1, column=0, sticky="nsew",
                          padx=(theme.ESPACO, 4), pady=theme.ESPACO_PEQUENO)

        # --- Cartão: perfil do aparelho -------------------------------
        cartao = self._cartao(self.sidebar)
        cartao.pack(fill="x", pady=(0, theme.ESPACO_PEQUENO))
        self._titulo_secao(cartao, "Perfil do aparelho",
                           "O preset ajusta formato, resolução e leitura.")
        self.presets = DEVICE_PRESETS
        self.combo_dev = self._combo(
            cartao, list(self.presets.keys()), self._on_device_change)
        self.combo_dev.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))

        fr_res = ctk.CTkFrame(cartao, fg_color="transparent")
        fr_res.pack(fill="x", padx=theme.ESPACO, pady=(0, theme.ESPACO))
        fr_res.grid_columnconfigure((0, 2), weight=1)
        self.entry_w = self._campo(fr_res, "Largura")
        self.entry_w.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(fr_res, text="×", font=theme.FONTE_TEXTO,
                     text_color=theme.TEXTO_SUAVE).grid(
            row=0, column=1, padx=6)
        self.entry_h = self._campo(fr_res, "Altura")
        self.entry_h.grid(row=0, column=2, sticky="ew")
        # Resolução digitada à mão (preset Custom) também persiste.
        for entrada in (self.entry_w, self.entry_h):
            entrada.bind("<FocusOut>",
                         lambda _e: self._salvar_preferencias(), add="+")

        # --- Cartão: formato e leitura --------------------------------
        cartao = self._cartao(self.sidebar)
        cartao.pack(fill="x", pady=theme.ESPACO_PEQUENO)
        self._titulo_secao(cartao, "Formato de saída")
        self.combo_fmt = self._combo(
            cartao, ["epub", "pdf", "cbz"],
            lambda _v: self._salvar_preferencias())
        self.combo_fmt.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))

        self._divisor(cartao)
        self._titulo_secao(
            cartao, "Tipo de leitura",
            "Automático detecta manhwa/webtoon pela proporção e nunca "
            "corta a tira longa.")
        self.var_tipo_leitura = ctk.StringVar(value="Automático")
        self.seg_tipo_leitura = self._segmentado(
            cartao, ["Automático", "Mangá", "Manhwa"], self.var_tipo_leitura)
        self.seg_tipo_leitura.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))
        self.lbl_tipo_leitura = ctk.CTkLabel(
            cartao, text="Detecção automática por capítulo.",
            font=theme.FONTE_PEQUENA, text_color=theme.CIANO,
            wraplength=300, justify="left")
        self.lbl_tipo_leitura.pack(anchor="w", padx=theme.ESPACO, pady=(0, 6))

        self._divisor(cartao)
        self._titulo_secao(cartao, "Página dupla")
        self.var_double_page = ctk.StringVar(value="Rotacionar")
        self.seg_double_page = self._segmentado(
            cartao, ["Dividir", "Rotacionar", "Manter"], self.var_double_page)
        self.seg_double_page.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))

        self._divisor(cartao)
        self._titulo_secao(cartao, "Redimensionamento")
        self.var_resize_mode = ctk.StringVar(value="Keep")
        self.seg_resize_mode = self._segmentado(
            cartao, ["Keep", "Stretch", "Zoom"], self.var_resize_mode)
        self.seg_resize_mode.pack(
            fill="x", padx=theme.ESPACO, pady=(2, theme.ESPACO))

        # --- Cartão: ajustes visuais ----------------------------------
        cartao = self._cartao(self.sidebar)
        cartao.pack(fill="x", pady=theme.ESPACO_PEQUENO)
        self._titulo_secao(cartao, "Ajustes visuais")
        self.var_rtl = ctk.BooleanVar(value=True)
        self.chk_rtl = self._checkbox(
            cartao, "Leitura oriental (RTL)", self.var_rtl)
        self.chk_rtl.pack(anchor="w", padx=theme.ESPACO, pady=4)
        self.var_autocrop = ctk.BooleanVar(value=True)
        self.chk_autocrop = self._checkbox(
            cartao, "Auto-crop (remover bordas)", self.var_autocrop)
        self.chk_autocrop.pack(anchor="w", padx=theme.ESPACO, pady=4)
        self.var_gray = ctk.BooleanVar(value=True)
        self.chk_gray = self._checkbox(
            cartao, "Forçar tons de cinza", self.var_gray)
        self.chk_gray.pack(anchor="w", padx=theme.ESPACO, pady=4)

        self.lbl_contrast_val = self._slider_sidebar(
            cartao, "Contraste (1.0 = original)", 1.0, 2.0, 10, 1.2,
            lambda v: f"{v:.1f}")
        self.slider_contrast = self._ultimo_slider
        self.lbl_qual = self._slider_sidebar(
            cartao, "Qualidade da imagem", 50, 100, 50, 85,
            lambda v: f"{int(v)}%")
        self.slider_qual = self._ultimo_slider
        # Respiro inferior do cartão, depois do último slider.
        ctk.CTkFrame(cartao, fg_color="transparent", height=8).pack()

        # --- Cartão: metadados opcionais ------------------------------
        cartao = self._cartao(self.sidebar)
        cartao.pack(fill="x", pady=theme.ESPACO_PEQUENO)
        self._titulo_secao(cartao, "Metadados (opcional)",
                           "Autor, gênero e ano vão para o arquivo gerado.")
        self.entry_autor = self._campo(cartao, "Autor")
        self.entry_autor.pack(fill="x", padx=theme.ESPACO, pady=3)
        self.entry_genero = self._campo(cartao, "Gênero (ex.: Ação, Fantasia)")
        self.entry_genero.pack(fill="x", padx=theme.ESPACO, pady=3)
        self.entry_ano = self._campo(cartao, "Ano (ex.: 2024)")
        self.entry_ano.pack(
            fill="x", padx=theme.ESPACO, pady=(3, theme.ESPACO))
        for entrada in (self.entry_autor, self.entry_genero, self.entry_ano):
            entrada.bind("<FocusOut>", lambda _e: self._salvar_preferencias())

        # --- Cartão: pasta de saída e conversão local -----------------
        cartao = self._cartao(self.sidebar)
        cartao.pack(fill="x", pady=theme.ESPACO_PEQUENO)
        self._titulo_secao(cartao, "Pasta de saída",
                           "Onde os arquivos convertidos são salvos.")
        self.entry_saida = self._campo(cartao)
        self.entry_saida.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))
        # Pasta digitada à mão persiste ao sair do campo ou dar Enter.
        self.entry_saida.bind("<FocusOut>",
                              lambda _e: self._salvar_preferencias(), add="+")
        self.entry_saida.bind("<Return>",
                              lambda _e: self._salvar_preferencias(), add="+")
        fr_saida = ctk.CTkFrame(cartao, fg_color="transparent")
        fr_saida.pack(fill="x", padx=theme.ESPACO, pady=(0, 6))
        fr_saida.grid_columnconfigure((0, 1), weight=1)
        self._botao(fr_saida, "Escolher pasta", self.escolher_pasta_saida,
                    altura=32).grid(row=0, column=0, sticky="ew", padx=(0, 3))
        self._botao(fr_saida, "Abrir pasta", self.abrir_pasta_saida,
                    altura=32).grid(row=0, column=1, sticky="ew", padx=(3, 0))
        self.btn_local = self._botao(
            cartao, "Converter pastas locais", self.convert_local_folders,
            altura=38)
        self.btn_local.pack(
            fill="x", padx=theme.ESPACO, pady=(2, theme.ESPACO))
        self._tooltip(self.btn_local,
                      "Converte volumes já baixados, sem acessar a rede")

    def _slider_sidebar(self, pai, rotulo, minimo, maximo, passos, inicial,
                        formatar):
        """Slider com rótulo e valor em destaque; devolve o rótulo do valor."""
        fr_rotulo = ctk.CTkFrame(pai, fg_color="transparent")
        fr_rotulo.pack(fill="x", padx=theme.ESPACO, pady=(8, 0))
        ctk.CTkLabel(fr_rotulo, text=rotulo, font=theme.FONTE_PEQUENA,
                     text_color=theme.TEXTO_SUAVE).pack(side="left")
        lbl_valor = ctk.CTkLabel(fr_rotulo, text=formatar(inicial), width=52,
                                 height=22, corner_radius=theme.RAIO_PILULA,
                                 fg_color=theme.CIANO_SUAVE,
                                 font=theme.FONTE_ROTULO,
                                 text_color=theme.CIANO)
        lbl_valor.pack(side="right")
        slider = ctk.CTkSlider(
            pai, from_=minimo, to=maximo, number_of_steps=passos,
            cursor="hand2",
            button_color=theme.ACENTO, button_hover_color=theme.ACENTO_HOVER,
            progress_color=theme.ACENTO, fg_color=theme.SUPERFICIE_3,
            command=lambda v: (lbl_valor.configure(text=formatar(v)),
                               self._salvar_preferencias()))
        slider.set(inicial)
        slider.pack(fill="x", padx=theme.ESPACO, pady=(2, 4))
        self._ultimo_slider = slider
        return lbl_valor

    # ------------------------------------------------------------------
    # Área principal: links, organização e capítulos
    # ------------------------------------------------------------------
    def _montar_area_principal(self):
        """Área central em cartões: links, organização e lista de capítulos."""
        self.main = ctk.CTkFrame(self, fg_color="transparent")
        self.main.grid(row=1, column=1, sticky="nsew",
                       padx=(4, theme.ESPACO), pady=theme.ESPACO_PEQUENO)
        self.main.grid_columnconfigure(0, weight=1)
        self.main.grid_rowconfigure(2, weight=1)

        # --- Cartão: título e links -----------------------------------
        cartao = self._cartao(self.main)
        cartao.grid(row=0, column=0, sticky="ew",
                    pady=(0, theme.ESPACO_PEQUENO))
        cartao.grid_columnconfigure(0, weight=1)
        self._titulo_secao(cartao, "Mangá e capítulos",
                           "Título e links dos capítulos, um por linha.",
                           linha=0)
        self.entry_title = self._campo(
            cartao, "Título do mangá (obrigatório)", altura=40)
        self.entry_title.grid(row=2, column=0, columnspan=2, sticky="ew",
                              padx=theme.ESPACO, pady=(2, 6))

        self.txt_urls = ctk.CTkTextbox(
            cartao, height=76, corner_radius=theme.RAIO_CONTROLE,
            font=theme.FONTE_TEXTO, border_width=1,
            **theme.estilo_campo(com_placeholder=False))
        self.txt_urls.grid(row=3, column=0, sticky="nsew",
                           padx=(theme.ESPACO, 6), pady=(0, theme.ESPACO))
        self._ligar_foco(self.txt_urls)
        self.txt_urls.insert("0.0", self.PLACEHOLDER_LINKS)
        self.txt_urls.configure(text_color=theme.TEXTO_FRACO)
        self.txt_urls.bind("<FocusIn>", self._links_foco_in, add="+")
        self.txt_urls.bind("<FocusOut>", self._links_foco_out, add="+")

        # Coluna da ação: botão primário e o atalho logo abaixo.
        coluna_acao = ctk.CTkFrame(cartao, fg_color="transparent",
                                   width=140, height=76)
        coluna_acao.grid(row=3, column=1, sticky="nsew",
                         padx=(0, theme.ESPACO), pady=(0, theme.ESPACO))
        coluna_acao.pack_propagate(False)
        self.btn_analyze = self._botao(
            coluna_acao, "↓  Carregar links", self.analyze_chapters,
            tipo="primario", altura=52, fonte=theme.FONTE_BOTAO_GRANDE)
        self.btn_analyze.pack(fill="x")
        ctk.CTkLabel(coluna_acao, text="ou Ctrl + Enter",
                     font=theme.FONTE_PEQUENA,
                     text_color=theme.TEXTO_FRACO).pack(pady=(6, 0))
        self._tooltip(self.btn_analyze,
                      "Analisa os links e monta a lista de capítulos")

        # --- Cartão: organizar (volume/capa e seleção) -----------------
        cartao = self._cartao(self.main)
        cartao.grid(row=1, column=0, sticky="ew", pady=theme.ESPACO_PEQUENO)
        self._titulo_secao(
            cartao, "Organizar",
            "As caixas dos capítulos servem para atribuir volume e capa.",
            largura_descricao=640)
        fr_assign = ctk.CTkFrame(cartao, fg_color="transparent")
        fr_assign.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))
        for coluna in range(1, 5):
            fr_assign.grid_columnconfigure(coluna, weight=1)
        ctk.CTkLabel(fr_assign, text="Vol:", font=theme.FONTE_ROTULO,
                     text_color=theme.TEXTO_SUAVE).grid(
            row=0, column=0, sticky="e", padx=(0, 6))
        self.entry_assign = self._campo(fr_assign, "Ex: Vol 01", altura=34)
        self.entry_assign.grid(row=0, column=1, sticky="ew", padx=3)
        self._botao(fr_assign, "Definir vol", self.assign_volume,
                    altura=34).grid(row=0, column=2, sticky="ew", padx=3)
        self._botao(fr_assign, "Definir capa", self.assign_cover,
                    altura=34).grid(row=0, column=3, sticky="ew", padx=3)
        self._botao(fr_assign, "Resetar", self.reset_selection,
                    tipo="perigo", altura=34).grid(
            row=0, column=4, sticky="ew", padx=(3, 0))

        fr_selection = ctk.CTkFrame(cartao, fg_color="transparent")
        fr_selection.pack(fill="x", padx=theme.ESPACO,
                          pady=(0, theme.ESPACO))
        for coluna in range(3):
            fr_selection.grid_columnconfigure(coluna, weight=1)
        self._botao(fr_selection, "Selecionar tudo", self.select_all,
                    altura=32).grid(row=0, column=0, sticky="ew", padx=(0, 3))
        self._botao(fr_selection, "Selecionar faixa", self.select_range,
                    altura=32).grid(row=0, column=1, sticky="ew", padx=3)
        self._botao(fr_selection, "Desmarcar tudo", self.clear_selection,
                    altura=32).grid(row=0, column=2, sticky="ew", padx=(3, 0))

        # --- Cartão: lista de capítulos --------------------------------
        cartao = self._cartao(self.main)
        cartao.grid(row=2, column=0, sticky="nsew",
                    pady=(theme.ESPACO_PEQUENO, 0))
        cartao.grid_columnconfigure(0, weight=1)
        cartao.grid_rowconfigure(1, weight=1)
        # Cabeçalho da lista: título à esquerda, contador em pílula à
        # direita (total carregado e quantos estão marcados).
        cabeca = ctk.CTkFrame(cartao, fg_color="transparent")
        cabeca.grid(row=0, column=0, sticky="ew", padx=theme.ESPACO,
                    pady=(theme.ESPACO, theme.ESPACO_PEQUENO))
        cabeca.grid_columnconfigure(0, weight=1)
        titulo = ctk.CTkFrame(cabeca, fg_color="transparent")
        titulo.grid(row=0, column=0, sticky="w")
        ctk.CTkFrame(titulo, width=4, height=16, corner_radius=2,
                     fg_color=theme.ACENTO).pack(side="left", padx=(0, 8))
        ctk.CTkLabel(titulo, text="CAPÍTULOS", font=theme.FONTE_SECAO,
                     text_color=theme.CIANO).pack(side="left")
        self.lbl_contador = ctk.CTkLabel(
            cabeca, text="nenhum carregado", height=24,
            corner_radius=theme.RAIO_PILULA, fg_color=theme.SUPERFICIE_2,
            text_color=theme.TEXTO_SUAVE, font=theme.FONTE_PEQUENA)
        self.lbl_contador.grid(row=0, column=1, sticky="e", ipadx=10)
        self.scroll = ctk.CTkScrollableFrame(
            cartao, fg_color="transparent",
            scrollbar_button_color=theme.SUPERFICIE_3,
            scrollbar_button_hover_color=theme.BORDA)
        self.scroll.grid(row=1, column=0, sticky="nsew",
                         padx=theme.ESPACO_PEQUENO,
                         pady=(0, theme.ESPACO_PEQUENO))
        self.lbl_lista_vazia = None
        self._mostrar_lista_vazia()

    def _mostrar_lista_vazia(self):
        """Estado vazio acolhedor: selo, explicação e próximo passo."""
        if self.lbl_lista_vazia is not None:
            return
        bloco = ctk.CTkFrame(self.scroll, fg_color="transparent")
        bloco.pack(pady=16)
        ctk.CTkLabel(bloco, text="⧉", width=44, height=44,
                     corner_radius=theme.RAIO_PILULA,
                     fg_color=theme.SUPERFICIE_2, text_color=theme.CIANO,
                     font=(theme.FONTE, 19, "bold")).pack()
        ctk.CTkLabel(bloco, text="Nenhum capítulo carregado ainda",
                     font=(theme.FONTE, 13, "bold"),
                     text_color=theme.TEXTO_SUAVE).pack(pady=(8, 2))
        ctk.CTkLabel(
            bloco,
            text="Cole os links acima e clique em Carregar links —\n"
                 "a lista aparece aqui, pronta para organizar.",
            font=theme.FONTE_PEQUENA, text_color=theme.TEXTO_FRACO,
            justify="center").pack()
        self.lbl_lista_vazia = bloco

    def _atualizar_contador(self):
        """Contador da lista: total carregado e marcados para baixar."""
        total = len(self.widgets)
        if not total:
            texto = "nenhum carregado"
        else:
            marcados = sum(1 for w in self.widgets if w["var"].get())
            texto = f"{total} capítulo(s) · {marcados} marcado(s)"
        if getattr(self, "lbl_contador", None) is not None:
            self.lbl_contador.configure(text=texto)

    # ------------------------------------------------------------------
    # Rodapé: status geral, progresso e ações principais
    # ------------------------------------------------------------------
    def _montar_rodape(self):
        """Rodapé em cartão: resumo à esquerda, progresso e ações à direita."""
        rodape = self._cartao(self)
        rodape.grid(row=2, column=0, columnspan=2, sticky="ew",
                    padx=theme.ESPACO, pady=(4, theme.ESPACO))
        rodape.grid_columnconfigure(0, weight=1)

        # Linha de estado: ponto colorido (pulsa trabalhando), texto do
        # andamento e percentual à direita, alinhado com a barra.
        linha_estado = ctk.CTkFrame(rodape, fg_color="transparent")
        linha_estado.grid(row=0, column=0, sticky="ew",
                          padx=theme.ESPACO, pady=(10, 4))
        linha_estado.grid_columnconfigure(1, weight=1)
        self.lbl_ponto_estado = ctk.CTkLabel(
            linha_estado, text="●", font=(theme.FONTE, 12),
            text_color=theme.CIANO, width=16)
        self.lbl_ponto_estado.grid(row=0, column=0, sticky="w")
        self.lbl_status_geral = ctk.CTkLabel(
            linha_estado, text="Pronto para começar.",
            font=theme.FONTE_PEQUENA, text_color=theme.TEXTO_SUAVE,
            anchor="w", justify="left")
        self.lbl_status_geral.grid(row=0, column=1, sticky="ew", padx=(2, 8))
        self.lbl_percentual = ctk.CTkLabel(
            linha_estado, text="0%", font=theme.FONTE_ROTULO,
            text_color=theme.CIANO, width=44, anchor="e")
        self.lbl_percentual.grid(row=0, column=2, sticky="e")
        self.progress_bar = ctk.CTkProgressBar(
            rodape, height=10, corner_radius=theme.RAIO_PILULA,
            fg_color=theme.SUPERFICIE_3, progress_color=theme.CIANO)
        self.progress_bar.grid(row=1, column=0, sticky="ew",
                               padx=theme.ESPACO, pady=(0, 12))
        self.progress_bar.set(0)

        self.btn_cancel = self._botao(
            rodape, "Cancelar", self.cancelar, tipo="perigo",
            altura=44, width=130, state="disabled")
        self.btn_cancel.grid(row=0, column=1, rowspan=2,
                             padx=(6, 6), pady=10)
        self._tooltip(self.btn_cancel,
                      "Para com segurança: o progresso fica salvo para retomar")
        self.btn_go = self._botao(
            rodape, "▶  Iniciar download", self.start_process,
            tipo="primario", altura=44, width=220,
            fonte=theme.FONTE_BOTAO_GRANDE)
        self.btn_go.grid(row=0, column=2, rowspan=2,
                         padx=(0, theme.ESPACO), pady=10)
        self._tooltip(self.btn_go,
                      "Baixa e converte os capítulos da lista")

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
            self.var_tipo_leitura.set(prefs.get("tipo_leitura", "Automático"))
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
                         self.var_double_page, self.var_resize_mode,
                         self.var_tipo_leitura):
            variavel.trace_add("write", lambda *_a: self._salvar_preferencias())

    def _atualizar_texto_tipo(self):
        """Explica em uma linha o que o tipo de leitura escolhido faz."""
        textos = {
            "Automático": "Detecção automática por capítulo.",
            "Mangá": "Página comum: página dupla, auto-crop e resize valem.",
            "Manhwa": "Tira vertical: sem corte, resolução preservada, "
                      "fatiada em partes legíveis.",
        }
        if getattr(self, "lbl_tipo_leitura", None) is not None:
            self.lbl_tipo_leitura.configure(
                text=textos.get(self.var_tipo_leitura.get(), textos["Automático"]))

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
            "tipo_leitura": self.var_tipo_leitura.get(),
            "pasta_saida": self.entry_saida.get().strip() or self.base_dir,
            "autor": self.entry_autor.get().strip(),
            "genero": self.entry_genero.get().strip(),
            "ano": self.entry_ano.get().strip(),
        }

    def _salvar_preferencias(self):
        """Grava as preferências (atômico); chamado ao alterar e ao fechar."""
        self._atualizar_texto_tipo()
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

    # ------------------------------------------------------------------
    # Estado geral, progresso animado e movimento da janela
    # ------------------------------------------------------------------
    def _definir_estado(self, estado):
        """Sincroniza pílula do topo, ponto do rodapé e cor da barra.

        repouso = menta, trabalhando = lilás pulsante, cancelando =
        âmbar. Um lugar só decide a cor do estado em toda a janela.
        """
        self._estado_geral = estado
        aparencias = {
            "repouso": ("●  Pronto", theme.CIANO, theme.CIANO_SUAVE),
            "trabalhando": ("●  Trabalhando", theme.TRABALHANDO,
                            theme.TRABALHANDO_FUNDO),
            "cancelando": ("●  Cancelando", theme.ALERTA, theme.ALERTA_FUNDO),
        }
        texto, cor, fundo = aparencias.get(estado, aparencias["repouso"])
        self.lbl_estado_topo.configure(text=texto, text_color=cor,
                                       fg_color=fundo)
        self.lbl_ponto_estado.configure(text_color=cor)
        self._pintar_progresso()
        if estado == "trabalhando" and not self._pulso_ligado:
            self._pulso_ligado = True
            self._pulsar(True)

    def _pulsar(self, aceso):
        """Pulso suave do ponto de estado enquanto há trabalho rodando."""
        if self._fechando or self._estado_geral != "trabalhando":
            self._pulso_ligado = False
            return
        self.lbl_ponto_estado.configure(
            text_color=theme.TRABALHANDO if aceso else theme.DESABILITADO)
        self.after(550, lambda: self._pulsar(not aceso))

    def _pintar_progresso(self):
        """Aplica fração, percentual e cor do progresso de uma vez."""
        self.progress_bar.set(self._progresso_atual)
        cor = theme.cor_progresso(self._progresso_atual, self._estado_geral)
        self.progress_bar.configure(
            progress_color=cor if self._progresso_atual > 0
            else theme.SUPERFICIE_3)
        self.lbl_percentual.configure(
            text=theme.texto_progresso(self._progresso_atual), text_color=cor)

    def _definir_progresso(self, fracao, imediato=False):
        """Move a barra até a fração com animação curta e fluida.

        O motor reporta saltos (capítulo pronto); a barra desliza até
        lá em passos de ~16 ms na thread da UI, sem bloquear nada.
        ``imediato`` zera na hora ao começar um trabalho novo.
        """
        self._progresso_alvo = max(0.0, min(1.0, fracao or 0.0))
        if imediato:
            self._progresso_atual = self._progresso_alvo
            self._pintar_progresso()
        elif abs(self._progresso_alvo - self._progresso_atual) > 0.001:
            self.after(16, self._animar_progresso)

    def _animar_progresso(self):
        if self._fechando:
            return
        diferenca = self._progresso_alvo - self._progresso_atual
        if abs(diferenca) <= 0.004:
            self._progresso_atual = self._progresso_alvo
            self._pintar_progresso()
            return
        self._progresso_atual += diferenca * 0.22
        self._pintar_progresso()
        self.after(16, self._animar_progresso)

    def _fade_in(self, passo=0):
        """Abertura suave: a janela surge em ~180 ms, sem piscar."""
        try:
            self.attributes("-alpha", min(1.0, passo / 10))
        except Exception:
            return  # plataforma sem transparência: abre direto
        if passo < 10 and not self._fechando:
            self.after(18, lambda: self._fade_in(passo + 1))

    def _ao_redimensionar(self, evento):
        """Ajusta a lateral à largura da janela (com debounce).

        Janela estreita ganha lateral mais fina para a lista respirar;
        janela larga ganha lateral um pouco mais larga e subtítulo sem
        quebra apertada. Só reage ao redimensionar da janela em si.
        """
        if evento.widget is not self or self._fechando:
            return
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
        largura = evento.width
        self._resize_job = self.after(
            120, lambda: self._aplicar_largura(largura))

    def _aplicar_largura(self, largura):
        self._resize_job = None
        if self._fechando:
            return
        lateral = 300 if largura < 1080 else 348 if largura < 1400 else 384
        self.sidebar.configure(width=lateral)
        self.lbl_subtitulo.configure(
            wraplength=max(320, largura - lateral - 260))

    def cancelar(self):
        """Pede o cancelamento seguro do download/conversão em andamento."""
        self.cancel_event.set()
        self.btn_cancel.configure(state="disabled", text="Cancelando...")
        self._definir_estado("cancelando")
        self.lbl_status_geral.configure(
            text="Cancelando com segurança (o progresso fica salvo)...",
            text_color=theme.ALERTA)

    def _inicio_trabalho(self):
        """Prepara a tela para download/conversão: cancelar liberado."""
        self.cancel_event = threading.Event()
        self._salvar_preferencias()
        self.btn_cancel.configure(state="normal", text="Cancelar")
        self._definir_estado("trabalhando")
        self.lbl_status_geral.configure(
            text="Trabalhando...", text_color=theme.TRABALHANDO)

    def _fim_trabalho(self):
        """Volta a tela ao estado de repouso ao terminar/cancelar."""
        self.btn_cancel.configure(state="disabled", text="Cancelar")
        self._definir_estado("repouso")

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
        self._pintar_controlados(val == "Custom")
        self._salvar_preferencias()

    def _pintar_controlados(self, editavel):
        """Apaga visualmente o que o preset trava; reacende no Custom.

        Sem isto, segmentado/slider/checkbox desabilitados continuavam
        em coral vivo, parecendo clicáveis. O tipo de leitura não é
        controlado pelo preset e fica sempre aceso.
        """
        cor = theme.ACENTO if editavel else theme.DESABILITADO
        cor_hover = theme.ACENTO_HOVER if editavel else theme.DESABILITADO
        for segmentado in (self.seg_double_page, self.seg_resize_mode):
            segmentado.configure(selected_color=cor,
                                 selected_hover_color=cor_hover)
        for slider in (self.slider_contrast, self.slider_qual):
            slider.configure(button_color=cor, button_hover_color=cor_hover,
                             progress_color=cor)
        for caixa in (self.chk_rtl, self.chk_autocrop, self.chk_gray):
            caixa.configure(fg_color=cor, hover_color=cor_hover)
        for rotulo in (self.lbl_contrast_val, self.lbl_qual):
            rotulo.configure(
                text_color=theme.CIANO if editavel else theme.TEXTO_FRACO,
                fg_color=theme.CIANO_SUAVE if editavel else theme.SUPERFICIE_2)
        # Seta do formato e números da resolução acompanham o apagado.
        self.combo_fmt.configure(button_color=cor, button_hover_color=cor_hover)
        for entrada in (self.entry_w, self.entry_h):
            entrada.configure(
                text_color=theme.TEXTO if editavel else theme.TEXTO_SUAVE)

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
            "tipo_leitura": self.var_tipo_leitura.get(),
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
                capa = " · capa definida" if widget["data"].get("cover") else ""
                widget["lbl_vol"].configure(text=f"{nome_volume}{capa}")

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
                prefixo = (widget["data"]["vol"]
                           if widget["data"].get("vol") else "Individual")
                widget["lbl_vol"].configure(text=f"{prefixo} · capa definida")

    def reset_selection(self):
        """Limpa volume/capa dos capítulos marcados."""
        for widget in self.widgets:
            if widget["var"].get():
                widget["data"]["vol"] = None
                widget["data"]["cover"] = None
                widget["lbl_vol"].configure(text="Individual")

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
    def _links_foco_in(self, _evento):
        """Ao focar, some o texto de ajuda e a escrita fica em cor cheia."""
        if self.txt_urls.get("1.0", "end-1c").strip() == self.PLACEHOLDER_LINKS:
            self.txt_urls.delete("1.0", "end")
        self.txt_urls.configure(text_color=theme.TEXTO)

    def _links_foco_out(self, _evento):
        """Ao sair sem escrever nada, o texto de ajuda volta apagado."""
        if not self.txt_urls.get("1.0", "end-1c").strip():
            self.txt_urls.insert("1.0", self.PLACEHOLDER_LINKS)
            self.txt_urls.configure(text_color=theme.TEXTO_FRACO)

    def analyze_chapters(self):
        """Valida título/links e dispara a análise em segundo plano."""
        bruto = self.txt_urls.get("1.0", "end-1c").strip()
        if bruto == self.PLACEHOLDER_LINKS:
            bruto = ""
        urls = [linha.strip() for linha in bruto.split("\n") if linha.strip()]
        titulo = self.entry_title.get().strip()
        if not titulo:
            messagebox.showerror("Aviso", "Digite o título do mangá.")
            self.entry_title.focus_set()
            return
        if not urls:
            messagebox.showerror("Aviso", "Cole os links dos capítulos.")
            self.txt_urls.focus_set()
            return
        self._primario_ativo(self.btn_analyze, False)
        self.btn_analyze.configure(text="Analisando...")
        self._definir_estado("trabalhando")
        threading.Thread(target=self._thread_analyze,
                         args=(urls, titulo), daemon=True).start()

    def _thread_analyze(self, urls, titulo):
        """Roda a análise fora da thread da interface e atualiza a tela."""
        info, capitulos, mensagem = self.engine.analyze_links(urls, titulo)
        if capitulos:
            self.info = info
            self.after(0, lambda: self._populate_list(capitulos))
            if mensagem != "OK":
                self.after(0, lambda: messagebox.showinfo("Sites", mensagem))
        else:
            self.after(0, lambda: messagebox.showerror("Erro de leitura", mensagem))
        self.after(0, lambda: [
            self._primario_ativo(self.btn_analyze, True),
            self.btn_analyze.configure(text="↓  Carregar links"),
            self._definir_estado("repouso"),
        ])

    def _populate_list(self, capitulos):
        """Recria a lista de capítulos: uma linha-cartão por capítulo.

        Cada linha tem selo com o número, caixa com o nome (que estica
        com a janela, sem cortar nomes longos), volume/capa e a pílula
        de status. Passar o mouse realça a linha e a borda.
        """
        for widget in self.widgets:
            widget["frame"].destroy()
        self.widgets = []
        if getattr(self, "lbl_lista_vazia", None) is not None:
            self.lbl_lista_vazia.destroy()
            self.lbl_lista_vazia = None
        if not capitulos:
            self._mostrar_lista_vazia()
            self._atualizar_contador()
            return
        for indice, capitulo in enumerate(capitulos):
            capitulo["vol"] = None
            capitulo["cover"] = None
            capitulo["gui_id"] = indice

            # Linha-cartão com superfície alternada para leitura fácil.
            fundo = (theme.SUPERFICIE_2 if indice % 2 == 0
                     else theme.SUPERFICIE)
            frame = ctk.CTkFrame(
                self.scroll, height=46, fg_color=fundo,
                border_width=1, border_color=theme.BORDA_SUAVE,
                corner_radius=theme.RAIO_CONTROLE)
            frame.pack(fill="x", padx=4, pady=3)
            frame.pack_propagate(False)
            frame.grid_columnconfigure(1, weight=1)
            frame.grid_rowconfigure(0, weight=1)

            # Selo com o número do capítulo (ou a posição na lista).
            numero = capitulo.get("num")
            selo_texto = (f"{numero:g}" if isinstance(numero, (int, float))
                          else str(indice + 1))
            ctk.CTkLabel(frame, text=selo_texto, width=38, height=26,
                         corner_radius=theme.RAIO_PILULA,
                         fg_color=theme.ACENTO_SUAVE,
                         text_color=theme.ACENTO,
                         font=theme.FONTE_ROTULO).grid(
                row=0, column=0, padx=(theme.ESPACO_PEQUENO, 4))
            variavel = ctk.BooleanVar(value=True)
            variavel.trace_add("write", lambda *_a: self._atualizar_contador())
            # Nome longo ganha reticências na linha (o dado fica intacto).
            nome = capitulo["name"]
            nome_exibido = nome if len(nome) <= 38 else nome[:37].rstrip() + "…"
            self._checkbox(frame, nome_exibido, variavel).grid(
                row=0, column=1, sticky="w", padx=4)
            lbl_vol = ctk.CTkLabel(frame, text="Individual", width=150,
                                   text_color=theme.TEXTO_SUAVE, anchor="w",
                                   font=theme.FONTE_PEQUENA)
            lbl_vol.grid(row=0, column=2, sticky="w", padx=6)
            # Status em pílula: a cor diz o significado antes da leitura.
            lbl_status = ctk.CTkLabel(
                frame, text="", width=196, height=28,
                corner_radius=theme.RAIO_PILULA, fg_color="transparent",
                text_color=theme.TEXTO_SUAVE, font=theme.FONTE_ROTULO)
            lbl_status.grid(row=0, column=3, padx=(6, theme.ESPACO_PEQUENO))

            # Hover da linha inteira, inclusive sobre os filhos dela.
            def _realcar(_e, f=frame):
                f.configure(fg_color=theme.LINHA_HOVER,
                            border_color=theme.BORDA)

            def _desrealcar(_e, f=frame, cor=fundo):
                f.configure(fg_color=cor, border_color=theme.BORDA_SUAVE)

            for alvo in (frame, *frame.winfo_children()):
                alvo.bind("<Enter>", _realcar, add="+")
                alvo.bind("<Leave>", _desrealcar, add="+")

            self.widgets.append({
                "var": variavel, "lbl_vol": lbl_vol, "lbl_status": lbl_status,
                "data": capitulo, "frame": frame,
            })
        self._atualizar_contador()
        self.lbl_status_geral.configure(
            text=f"{len(capitulos)} capítulo(s) carregado(s). "
                 "Confira a lista e clique em Iniciar download.",
            text_color=theme.TEXTO_SUAVE)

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
            cor_texto, cor_fundo = theme.cores_status("Aguardando...")
            widget["lbl_status"].configure(
                text="Aguardando...", text_color=cor_texto, fg_color=cor_fundo)
        self._primario_ativo(self.btn_go, False)
        self._definir_progresso(0, imediato=True)
        self._inicio_trabalho()
        # Formato/opções/pasta/título são lidos aqui, na thread da UI:
        # a thread de trabalho nunca toca em widget do Tk.
        formato = self.combo_fmt.get()
        opcoes = self.get_options()
        threading.Thread(
            target=self._thread_download,
            args=(fila, extras, formato, opcoes, self.base_dir,
                  self.info.get("title", "Manga"),
                  self.cancel_event), daemon=True).start()

    def _thread_download(self, fila, extras, formato, opcoes, pasta,
                         titulo, cancel_event):
        """Executa a fila e mostra o resumo real (completos x incompletos)."""
        resumo = self.engine.download_queue(
            fila, pasta, formato, self._update_status,
            titulo, opcoes,
            cancel_event=cancel_event, metadata_extra=extras)
        logger.info("Lote concluído: %s", resumo)
        texto = (f"Capítulos completos: {resumo['completos']}/{resumo['capitulos']}\n"
                 f"Incompletos (falta real de página): {resumo['incompletos']}")
        if resumo.get("paginas_removidas"):
            # Remoção intencional não é erro: entra no resumo como limpeza.
            texto += (f"\nPáginas removidas na limpeza "
                      f"(banner/propaganda): {resumo['paginas_removidas']}")
        if resumo.get("cancelados"):
            texto += (f"\nCancelados: {resumo['cancelados']} "
                      "(retome depois: o progresso foi salvo)")
        self.after(0, lambda: [
            self._primario_ativo(self.btn_go, True),
            self._fim_trabalho(),
            self.lbl_status_geral.configure(
                text=texto.replace("\n", " · "),
                text_color=(theme.ALERTA if resumo["incompletos"]
                            else theme.SUCESSO)),
            messagebox.showinfo("Concluído", f"Processamento terminado!\n\n{texto}"),
        ])

    def _update_status(self, indice, mensagem, progresso):
        """Atualiza a pílula de status e o progresso (na thread da UI).

        A cor vem do tema: pronto verde (mesmo com página removida de
        propósito), incompleto âmbar, cancelado cinza, baixando lilás.
        Também reflete a mensagem no rodapé, para acompanhar sem rolar
        a lista, e ignora índice fora da lista atual.
        """
        cor_texto, cor_fundo = theme.cores_status(mensagem)

        def aplicar():
            if 0 <= indice < len(self.widgets):
                self.widgets[indice]["lbl_status"].configure(
                    text=mensagem, text_color=cor_texto, fg_color=cor_fundo)
                nome = self.widgets[indice]["data"].get("name", "")
                self.lbl_status_geral.configure(
                    text=f"{nome} — {mensagem}" if nome else mensagem,
                    text_color=cor_texto)
            self._definir_progresso(progresso)

        self.after(0, aplicar)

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
        self._primario_ativo(self.btn_go, False)
        self._definir_progresso(0, imediato=True)
        self._inicio_trabalho()
        threading.Thread(
            target=self._thread_local_conversion,
            args=(diretorio, formato, opcoes, extras, self.cancel_event),
            daemon=True).start()

    def _thread_local_conversion(self, diretorio, formato, opcoes, extras,
                                 cancel_event):
        """Converte as pastas locais fora da thread da interface."""
        sucesso = self.engine.convert_local_volumes(
            diretorio, formato, self._update_local_status, opcoes,
            cancel_event=cancel_event, metadata_extra=extras)
        logger.info("Conversão local concluída (sucesso=%s).", sucesso)
        self.after(0, lambda: [
            self._primario_ativo(self.btn_go, True),
            self._fim_trabalho(),
            self.btn_local.configure(text="Converter pastas locais", state="normal"),
            messagebox.showinfo(
                "Concluído",
                "Conversão local terminada!" if sucesso
                else "A conversão local terminou com erro; veja o log."),
        ])

    def _update_local_status(self, mensagem, progresso):
        """Mostra o andamento da conversão local no botão, rodapé e barra."""
        def aplicar():
            if mensagem != "Pronto":
                self.btn_local.configure(text=mensagem)
                self.lbl_status_geral.configure(
                    text=mensagem, text_color=theme.TRABALHANDO)
            self._definir_progresso(progresso)

        self.after(0, aplicar)

    def on_close(self):
        """Ao fechar, salva preferências, limpa o cache e encerra a janela."""
        self._fechando = True  # para pulso/animações/tooltip na hora
        self._esconder_tooltip()
        self._salvar_preferencias()
        if self.info.get("title"):
            try:
                self.engine.clear_cache(self.base_dir, self.info["title"])
            except Exception as erro:
                logger.warning("Não consegui limpar o cache ao fechar: %s", erro)
        self.destroy()
