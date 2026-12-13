"""Janela principal do Manga_Downloader_Pro (CustomTkinter).

Redesenho visual da v1.3.0: identidade ameixa/coral/menta
(``src/ui/theme.py``), cabeçalho com faixa da marca, seletor de tipo
de leitura em destaque (Automático/Mangá/Manhwa), cartões de seção
com cantos arredondados, hierarquia clara de botões (primário coral,
perigo em contorno vermelho), lista de capítulos em linhas-cartão com
status em pílula colorida por significado e rodapé com progresso,
resumo e ações principais.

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
        """Título de seção em ciano, com descrição curta opcional abaixo.

        Sem ``linha`` usa pack (cartões da lateral); com ``linha`` usa grid
        naquela linha (cartões da área principal, que são gradeados).
        """
        titulo = ctk.CTkLabel(pai, text=texto.upper(), font=theme.FONTE_SECAO,
                              text_color=theme.CIANO)
        rotulo_descricao = None
        if descricao:
            rotulo_descricao = ctk.CTkLabel(
                pai, text=descricao, font=theme.FONTE_PEQUENA,
                text_color=theme.TEXTO_SUAVE, wraplength=520, justify="left")
        if linha is None:
            titulo.pack(anchor="w", padx=theme.ESPACO,
                        pady=(theme.ESPACO, 2))
            if rotulo_descricao is not None:
                rotulo_descricao.configure(wraplength=largura_descricao)
                rotulo_descricao.pack(
                    anchor="w", padx=theme.ESPACO,
                    pady=(0, theme.ESPACO_PEQUENO))
        else:
            titulo.grid(row=linha, column=0, columnspan=2, sticky="w",
                        padx=theme.ESPACO, pady=(theme.ESPACO, 2))
            if rotulo_descricao is not None:
                rotulo_descricao.grid(
                    row=linha + 1, column=0, columnspan=2, sticky="w",
                    padx=theme.ESPACO, pady=(0, theme.ESPACO_PEQUENO))

    def _botao(self, pai, texto, comando, tipo="secundario", altura=34,
               fonte=None, **kwargs):
        """Botão com a hierarquia do tema: primário, secundário ou perigo."""
        return ctk.CTkButton(
            pai, text=texto, command=comando, height=altura,
            corner_radius=theme.RAIO_CONTROLE,
            font=fonte or theme.FONTE_BOTAO,
            **theme.estilo_botao(tipo), **kwargs)

    def _campo(self, pai, placeholder="", altura=36, **kwargs):
        """Campo de entrada com as cores do tema."""
        return ctk.CTkEntry(
            pai, placeholder_text=placeholder, height=altura,
            corner_radius=theme.RAIO_CONTROLE, font=theme.FONTE_TEXTO,
            **theme.estilo_campo(), **kwargs)

    def _combo(self, pai, valores, comando=None):
        """Combobox com as cores do tema, inclusive a lista suspensa."""
        return ctk.CTkComboBox(
            pai, values=valores, command=comando, height=36,
            corner_radius=theme.RAIO_CONTROLE, font=theme.FONTE_TEXTO,
            button_color=theme.ACENTO, button_hover_color=theme.ACENTO_HOVER,
            dropdown_fg_color=theme.SUPERFICIE_2,
            dropdown_hover_color=theme.SUPERFICIE_3,
            dropdown_text_color=theme.TEXTO,
            **theme.estilo_campo(com_placeholder=False))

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
            text_color=theme.TEXTO, text_color_disabled=theme.TEXTO_SUAVE,
            fg_color=theme.ACENTO,
            hover_color=theme.ACENTO_HOVER, border_color=theme.BORDA,
            checkbox_width=20, checkbox_height=20,
            corner_radius=6, **kwargs)

    # ------------------------------------------------------------------
    # Cabeçalho da marca
    # ------------------------------------------------------------------
    def _montar_cabecalho(self):
        """Faixa superior: marca, nome do app, subtítulo e pílula de versão."""
        cabecalho = ctk.CTkFrame(self, fg_color="transparent")
        cabecalho.grid(row=0, column=0, columnspan=2, sticky="ew",
                       padx=theme.ESPACO, pady=(theme.ESPACO, 4))
        cabecalho.grid_columnconfigure(1, weight=1)

        # Selo da marca: quadrado arredondado coral com a inicial.
        ctk.CTkLabel(cabecalho, text="M", width=56, height=56,
                     corner_radius=16, fg_color=theme.ACENTO,
                     text_color=theme.ACENTO_TEXTO,
                     font=(theme.FONTE, 26, "bold")).grid(
            row=0, column=0, rowspan=2, padx=(0, theme.ESPACO))
        ctk.CTkLabel(cabecalho, text=APP_TITLE, font=theme.FONTE_TITULO,
                     text_color=theme.TEXTO).grid(
            row=0, column=1, sticky="sw")
        ctk.CTkLabel(
            cabecalho,
            text="Mangá e manhwa/webtoon sem corte e sem perder resolução — "
                 "EPUB, PDF e CBZ para o seu aparelho.",
            font=theme.FONTE_SUBTITULO,
            text_color=theme.TEXTO_SUAVE).grid(row=1, column=1, sticky="nw")
        ctk.CTkLabel(cabecalho, text=f"v{APP_VERSION}", width=64, height=28,
                     corner_radius=theme.RAIO_PILULA,
                     fg_color=theme.SUPERFICIE_2, text_color=theme.CIANO,
                     font=theme.FONTE_ROTULO).grid(row=0, column=2, rowspan=2)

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

        # --- Cartão: formato e leitura --------------------------------
        cartao = self._cartao(self.sidebar)
        cartao.pack(fill="x", pady=theme.ESPACO_PEQUENO)
        self._titulo_secao(cartao, "Formato de saída")
        self.combo_fmt = self._combo(
            cartao, ["epub", "pdf", "cbz"],
            lambda _v: self._salvar_preferencias())
        self.combo_fmt.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))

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

        self._titulo_secao(cartao, "Página dupla")
        self.var_double_page = ctk.StringVar(value="Rotacionar")
        self.seg_double_page = self._segmentado(
            cartao, ["Dividir", "Rotacionar", "Manter"], self.var_double_page)
        self.seg_double_page.pack(fill="x", padx=theme.ESPACO, pady=(2, 6))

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

    def _slider_sidebar(self, pai, rotulo, minimo, maximo, passos, inicial,
                        formatar):
        """Slider com rótulo e valor em destaque; devolve o rótulo do valor."""
        fr_rotulo = ctk.CTkFrame(pai, fg_color="transparent")
        fr_rotulo.pack(fill="x", padx=theme.ESPACO, pady=(8, 0))
        ctk.CTkLabel(fr_rotulo, text=rotulo, font=theme.FONTE_PEQUENA,
                     text_color=theme.TEXTO_SUAVE).pack(side="left")
        lbl_valor = ctk.CTkLabel(fr_rotulo, text=formatar(inicial),
                                 font=theme.FONTE_ROTULO,
                                 text_color=theme.CIANO)
        lbl_valor.pack(side="right")
        slider = ctk.CTkSlider(
            pai, from_=minimo, to=maximo, number_of_steps=passos,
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
            font=theme.FONTE_TEXTO,
            **theme.estilo_campo(com_placeholder=False))
        self.txt_urls.grid(row=3, column=0, sticky="nsew",
                           padx=(theme.ESPACO, 6), pady=(0, theme.ESPACO))
        self.txt_urls.insert("0.0", "Cole os links dos capítulos aqui (um por linha)...")
        self.txt_urls.bind(
            "<FocusIn>",
            lambda _e: self.txt_urls.delete("0.0", "end")
            if "Cole os links" in self.txt_urls.get("1.0", "end-1c") else None)

        self.btn_analyze = self._botao(
            cartao, "Carregar\nlinks", self.analyze_chapters,
            tipo="primario", altura=76, width=128,
            fonte=theme.FONTE_BOTAO_GRANDE)
        self.btn_analyze.grid(row=3, column=1, sticky="nsew",
                              padx=(0, theme.ESPACO), pady=(0, theme.ESPACO))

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
        self._titulo_secao(cartao, "Capítulos", linha=0)
        self.scroll = ctk.CTkScrollableFrame(
            cartao, fg_color="transparent",
            scrollbar_button_color=theme.SUPERFICIE_3,
            scrollbar_button_hover_color=theme.BORDA)
        self.scroll.grid(row=1, column=0, sticky="nsew",
                         padx=theme.ESPACO_PEQUENO,
                         pady=(0, theme.ESPACO_PEQUENO))
        self.lbl_lista_vazia = ctk.CTkLabel(
            self.scroll,
            text="Nenhum capítulo carregado ainda.\n"
                 "Cole os links acima e clique em Carregar links.",
            font=theme.FONTE_TEXTO, text_color=theme.TEXTO_FRACO,
            justify="center")
        self.lbl_lista_vazia.pack(pady=28)

    # ------------------------------------------------------------------
    # Rodapé: status geral, progresso e ações principais
    # ------------------------------------------------------------------
    def _montar_rodape(self):
        """Rodapé em cartão: resumo à esquerda, progresso e ações à direita."""
        rodape = self._cartao(self)
        rodape.grid(row=2, column=0, columnspan=2, sticky="ew",
                    padx=theme.ESPACO, pady=(4, theme.ESPACO))
        rodape.grid_columnconfigure(0, weight=1)

        self.lbl_status_geral = ctk.CTkLabel(
            rodape, text="Pronto para começar.", font=theme.FONTE_PEQUENA,
            text_color=theme.TEXTO_SUAVE, anchor="w", justify="left")
        self.lbl_status_geral.grid(row=0, column=0, sticky="ew",
                                   padx=theme.ESPACO, pady=(10, 2))
        self.progress_bar = ctk.CTkProgressBar(
            rodape, height=10, corner_radius=theme.RAIO_PILULA,
            fg_color=theme.SUPERFICIE_3, progress_color=theme.CIANO)
        self.progress_bar.grid(row=1, column=0, sticky="ew",
                               padx=theme.ESPACO, pady=(2, 12))
        self.progress_bar.set(0)

        self.btn_cancel = self._botao(
            rodape, "Cancelar", self.cancelar, tipo="perigo",
            altura=44, width=130, state="disabled")
        self.btn_cancel.grid(row=0, column=1, rowspan=2,
                             padx=(6, 6), pady=10)
        self.btn_go = self._botao(
            rodape, "Iniciar download", self.start_process,
            tipo="primario", altura=44, width=210,
            fonte=theme.FONTE_BOTAO_GRANDE)
        self.btn_go.grid(row=0, column=2, rowspan=2,
                         padx=(0, theme.ESPACO), pady=10)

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

    def cancelar(self):
        """Pede o cancelamento seguro do download/conversão em andamento."""
        self.cancel_event.set()
        self.btn_cancel.configure(state="disabled", text="Cancelando...")
        self.lbl_status_geral.configure(
            text="Cancelando com segurança (o progresso fica salvo)...",
            text_color=theme.ALERTA)

    def _inicio_trabalho(self):
        """Prepara a tela para download/conversão: cancelar liberado."""
        self.cancel_event = threading.Event()
        self._salvar_preferencias()
        self.btn_cancel.configure(state="normal", text="Cancelar")
        self.lbl_status_geral.configure(
            text="Trabalhando...", text_color=theme.TRABALHANDO)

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
            state="disabled", text="Analisando..."))
        info, capitulos, mensagem = self.engine.analyze_links(urls, titulo)
        if capitulos:
            self.info = info
            self.after(0, lambda: self._populate_list(capitulos))
            if mensagem != "OK":
                self.after(0, lambda: messagebox.showinfo("Sites", mensagem))
        else:
            self.after(0, lambda: messagebox.showerror("Erro de leitura", mensagem))
        self.after(0, lambda: self.btn_analyze.configure(
            state="normal", text="Carregar\nlinks"))

    def _populate_list(self, capitulos):
        """Recria a lista de capítulos: uma linha-cartão por capítulo."""
        for widget in self.widgets:
            widget["frame"].destroy()
        self.widgets = []
        if getattr(self, "lbl_lista_vazia", None) is not None:
            self.lbl_lista_vazia.destroy()
            self.lbl_lista_vazia = None
        for indice, capitulo in enumerate(capitulos):
            capitulo["vol"] = None
            capitulo["cover"] = None
            capitulo["gui_id"] = indice

            # Linha-cartão com superfície alternada para leitura fácil.
            frame = ctk.CTkFrame(
                self.scroll, height=42,
                fg_color=(theme.SUPERFICIE_2 if indice % 2 == 0
                          else theme.SUPERFICIE),
                border_width=1, border_color=theme.BORDA,
                corner_radius=theme.RAIO_CONTROLE)
            frame.pack(fill="x", padx=4, pady=3)
            frame.pack_propagate(False)

            variavel = ctk.BooleanVar(value=True)
            self._checkbox(frame, capitulo["name"], variavel, width=220).pack(
                side="left", padx=theme.ESPACO, pady=6)
            lbl_vol = ctk.CTkLabel(frame, text="Individual",
                                   text_color=theme.TEXTO_SUAVE, anchor="w",
                                   font=theme.FONTE_PEQUENA)
            lbl_vol.pack(side="left", padx=6, expand=True, fill="x")
            # Status em pílula: a cor diz o significado antes da leitura.
            lbl_status = ctk.CTkLabel(
                frame, text="", width=210, height=28,
                corner_radius=theme.RAIO_PILULA, fg_color="transparent",
                text_color=theme.TEXTO_SUAVE, font=theme.FONTE_ROTULO)
            lbl_status.pack(side="right", padx=theme.ESPACO, pady=6)

            self.widgets.append({
                "var": variavel, "lbl_vol": lbl_vol, "lbl_status": lbl_status,
                "data": capitulo, "frame": frame,
            })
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
                 f"Incompletos (falta real de página): {resumo['incompletos']}")
        if resumo.get("paginas_removidas"):
            # Remoção intencional não é erro: entra no resumo como limpeza.
            texto += (f"\nPáginas removidas na limpeza "
                      f"(banner/propaganda): {resumo['paginas_removidas']}")
        if resumo.get("cancelados"):
            texto += (f"\nCancelados: {resumo['cancelados']} "
                      "(retome depois: o progresso foi salvo)")
        self.after(0, lambda: [
            self.btn_go.configure(state="normal"),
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
        propósito), incompleto âmbar, cancelado cinza, baixando azul.
        """
        cor_texto, cor_fundo = theme.cores_status(mensagem)
        self.after(0, lambda: [
            self.widgets[indice]["lbl_status"].configure(
                text=mensagem, text_color=cor_texto, fg_color=cor_fundo),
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
