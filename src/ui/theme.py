"""Tema visual do Manga_Downloader_Pro (v1.2.0).

Paleta, tipografia e hierarquia de botões num lugar só, para a janela
inteira falar a mesma língua visual: fundo azul-marinho profundo,
superfícies em camadas, acento violeta/ciano e cores semânticas de
status (pronto verde, incompleto âmbar, cancelado cinza, trabalhando
no acento). Nada aqui depende de display: os testes conferem as
constantes e o mapeamento de status sem abrir janela.
"""

# ----------------------------------------------------------------------
# Paleta (tema escuro próprio, não o padrão do CustomTkinter)
# ----------------------------------------------------------------------
FUNDO = "#0B1220"            # fundo geral da janela
SUPERFICIE = "#111A2E"       # cartões e barra lateral
SUPERFICIE_2 = "#182540"     # campos, linhas e superfícies elevadas
SUPERFICIE_3 = "#1F3054"     # hover/realce sobre a superfície 2
BORDA = "#263A63"            # contorno sutil dos cartões e campos
TEXTO = "#E6EDF7"            # texto principal
TEXTO_SUAVE = "#9FB0C9"      # texto secundário/legendas
TEXTO_FRACO = "#6B7D9E"      # placeholders e estados desabilitados

ACENTO = "#7C5CFC"           # violeta da marca (ação primária)
ACENTO_HOVER = "#6A4AE0"
ACENTO_TEXTO = "#FFFFFF"
CIANO = "#2DD4BF"            # acento secundário (títulos de seção)

SUCESSO = "#34D399"          # capítulo pronto
SUCESSO_FUNDO = "#0E2E25"
ALERTA = "#FBBF24"           # capítulo incompleto (falta real)
ALERTA_FUNDO = "#33270A"
ERRO = "#F87171"             # erro/cancelar
ERRO_FUNDO = "#3A1620"
NEUTRO = "#94A3B8"           # cancelado/aguardando
NEUTRO_FUNDO = "#1B2740"
TRABALHANDO = "#38BDF8"      # baixando/convertendo
TRABALHANDO_FUNDO = "#0C2A3D"

# ----------------------------------------------------------------------
# Tipografia hierárquica (Segoe UI no Windows; o sistema substitui fora)
# ----------------------------------------------------------------------
FONTE = "Segoe UI"
FONTE_TITULO = (FONTE, 20, "bold")
FONTE_SUBTITULO = (FONTE, 11)
FONTE_SECAO = (FONTE, 12, "bold")
FONTE_ROTULO = (FONTE, 11, "bold")
FONTE_TEXTO = (FONTE, 12)
FONTE_PEQUENA = (FONTE, 11)
FONTE_BOTAO = (FONTE, 12, "bold")
FONTE_BOTAO_GRANDE = (FONTE, 13, "bold")

# Raios e espaçamentos consistentes em toda a janela.
RAIO_CARTAO = 14
RAIO_CONTROLE = 9
RAIO_PILULA = 999
ESPACO = 12
ESPACO_PEQUENO = 6


def estilo_botao(tipo="secundario"):
    """Cores de botão por hierarquia: primário, secundário ou perigo.

    Devolve um dicionário pronto para ``CTkButton(**estilo)``: o primário
    é o violeta da marca, o secundário é superfície com borda e o perigo
    é contorno vermelho discreto (só ganha fundo no hover).
    """
    if tipo == "primario":
        return {"fg_color": ACENTO, "hover_color": ACENTO_HOVER,
                "text_color": ACENTO_TEXTO, "border_width": 0}
    if tipo == "perigo":
        return {"fg_color": "transparent", "hover_color": ERRO_FUNDO,
                "text_color": ERRO, "border_width": 1, "border_color": ERRO}
    return {"fg_color": SUPERFICIE_2, "hover_color": SUPERFICIE_3,
            "text_color": TEXTO, "border_width": 1, "border_color": BORDA}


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
    andamento usa o azul do acento secundário.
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
