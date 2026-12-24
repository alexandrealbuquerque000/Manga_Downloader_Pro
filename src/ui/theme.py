"""Tema visual do Manga_Downloader_Pro.

Paleta, tipografia e hierarquia de botões num lugar só, para a janela
inteira falar a mesma língua visual: fundo ameixa profundo,
superfícies em camadas, acento coral/menta e cores semânticas de
status (pronto verde, incompleto âmbar, cancelado cinza, trabalhando
lilás). O refino visual sobre a v1.3.0 suaviza as bordas, separa
melhor as camadas, dá cor própria ao foco (menta), ao hover das
linhas e aos estados desabilitados — que antes brilhavam como se
estivessem ativos — e colore a barra de progresso pelo andamento.
Nada aqui depende de display: os testes conferem as constantes, o
mapeamento de status e a cor do progresso sem abrir janela.
"""

# ----------------------------------------------------------------------
# Paleta (tema escuro próprio, não o padrão do CustomTkinter)
# ----------------------------------------------------------------------
FUNDO = "#150E1B"            # fundo geral da janela (ameixa profundo)
SUPERFICIE = "#211729"       # cartões e barra lateral
SUPERFICIE_2 = "#2C1F38"     # campos, linhas e superfícies elevadas
SUPERFICIE_3 = "#3A2A49"     # hover/realce sobre a superfície 2
LINHA_HOVER = "#342542"      # fundo da linha de capítulo sob o mouse
BORDA = "#41304F"            # contorno sutil dos cartões e campos
BORDA_SUAVE = "#2E2139"      # divisórias internas dos cartões
TEXTO = "#FBF3EC"            # texto principal
TEXTO_SUAVE = "#CDBBD6"      # texto secundário/legendas
TEXTO_FRACO = "#9A84A8"      # placeholders e estados desabilitados

ACENTO = "#FF6B4A"           # coral da marca (ação primária)
ACENTO_HOVER = "#F0522E"
ACENTO_TEXTO = "#FFFFFF"
ACENTO_SUAVE = "#3A211C"     # fundo discreto em tom de coral
CIANO = "#3EDBB5"            # menta: títulos de seção e foco
CIANO_SUAVE = "#12332B"      # fundo discreto em tom de menta
FOCO = CIANO                 # borda do campo focado
DESABILITADO = "#4A3A57"     # preenchimento de controle desabilitado
DESABILITADO_TEXTO = "#8A759A"

SUCESSO = "#34D399"          # capítulo pronto
SUCESSO_FUNDO = "#0E2E25"
ALERTA = "#FBBF24"           # capítulo incompleto (falta real)
ALERTA_FUNDO = "#33270A"
ERRO = "#F87171"             # erro/cancelar
ERRO_FUNDO = "#3A1620"
NEUTRO = "#94A3B8"           # cancelado/aguardando
NEUTRO_FUNDO = "#2A1F33"
TRABALHANDO = "#C4B5FD"      # baixando/convertendo (lilás da ameixa)
TRABALHANDO_FUNDO = "#2C2145"

# ----------------------------------------------------------------------
# Tipografia hierárquica (Segoe UI no Windows; o sistema substitui fora)
# ----------------------------------------------------------------------
FONTE = "Segoe UI"
FONTE_TITULO = (FONTE, 25, "bold")
FONTE_SUBTITULO = (FONTE, 11)
FONTE_SECAO = (FONTE, 12, "bold")
FONTE_ROTULO = (FONTE, 11, "bold")
FONTE_TEXTO = (FONTE, 12)
FONTE_PEQUENA = (FONTE, 11)
FONTE_BOTAO = (FONTE, 12, "bold")
FONTE_BOTAO_GRANDE = (FONTE, 13, "bold")

# Raios e espaçamentos consistentes em toda a janela.
RAIO_CARTAO = 16
RAIO_CONTROLE = 10
RAIO_PILULA = 999
ESPACO = 16
ESPACO_PEQUENO = 8


def estilo_botao(tipo="secundario"):
    """Cores de botão por hierarquia: primário, secundário ou perigo.

    Devolve um dicionário pronto para ``CTkButton(**estilo)``: o primário
    é o coral da marca, o secundário é superfície com borda e o perigo
    é contorno vermelho discreto (só ganha fundo no hover). Todos trazem
    ``text_color_disabled``: botão desligado (ex.: Cancelar em repouso)
    fica visivelmente apagado, sem parecer clicável.
    """
    if tipo == "primario":
        return {"fg_color": ACENTO, "hover_color": ACENTO_HOVER,
                "text_color": ACENTO_TEXTO, "border_width": 0,
                "text_color_disabled": DESABILITADO_TEXTO}
    if tipo == "perigo":
        return {"fg_color": "transparent", "hover_color": ERRO_FUNDO,
                "text_color": ERRO, "border_width": 1, "border_color": ERRO,
                "text_color_disabled": DESABILITADO_TEXTO}
    return {"fg_color": SUPERFICIE_2, "hover_color": SUPERFICIE_3,
            "text_color": TEXTO, "border_width": 1, "border_color": BORDA,
            "text_color_disabled": DESABILITADO_TEXTO}


def estilo_campo(com_placeholder=True):
    """Cores de campo de entrada.

    Só o ``CTkEntry`` aceita ``placeholder_text_color``; textbox e
    combobox rejeitam o argumento, por isso a opção de desligar.
    """
    estilo = {"fg_color": SUPERFICIE_2, "border_color": BORDA,
              "text_color": TEXTO}
    if com_placeholder:
        estilo["placeholder_text_color"] = TEXTO_FRACO
    return estilo


def cores_status(mensagem):
    """(texto, fundo) semânticos para o status de um capítulo.

    Pronto é verde — inclusive ``Pronto (11 páginas • 1 removida)``,
    porque página removida de propósito não é problema. Incompleto é
    âmbar (falta real), cancelado/aguardando é cinza e o trabalho em
    andamento usa o lilás da família ameixa.
    """
    texto = (mensagem or "").strip()
    if texto.startswith("Pronto"):
        return SUCESSO, SUCESSO_FUNDO
    if texto.startswith("Incompleto"):
        return ALERTA, ALERTA_FUNDO
    if texto.startswith(("Cancelado", "Aguardando")):
        return NEUTRO, NEUTRO_FUNDO
    if texto:
        return TRABALHANDO, TRABALHANDO_FUNDO
    return TEXTO_SUAVE, "transparent"


def cor_progresso(fracao, estado="trabalhando"):
    """Cor da barra de progresso pelo andamento e pelo estado geral.

    Trabalhando é menta, concluído (100%) é verde e cancelando é âmbar:
    a cor conta o desfecho antes de ler o texto do rodapé.
    """
    if estado == "cancelando":
        return ALERTA
    if fracao >= 1.0:
        return SUCESSO
    return CIANO


def texto_progresso(fracao):
    """Percentual do progresso como texto curto (``62%``), limitado a 0–100."""
    percentual = round(max(0.0, min(1.0, fracao or 0.0)) * 100)
    return f"{percentual}%"
