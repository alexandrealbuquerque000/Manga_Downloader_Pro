"""Testes do tema visual (sem display): cores, estados e progresso.

Cobrem o refino visual sobre a v1.3.0: botão desabilitado apagado,
cor do progresso pelo desfecho, percentual limitado e contraste
mínimo do texto sobre as superfícies ameixa.
"""

from src.ui import theme


def _luminancia(hex_cor):
    """Luminância relativa WCAG de uma cor ``#RRGGBB``."""
    canais = [int(hex_cor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    canais = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
              for c in canais]
    return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]


def _contraste(cor_a, cor_b):
    maior, menor = sorted((_luminancia(cor_a), _luminancia(cor_b)),
                          reverse=True)
    return (maior + 0.05) / (menor + 0.05)


def test_botao_desabilitado_fica_apagado():
    for tipo in ("primario", "secundario", "perigo"):
        estilo = theme.estilo_botao(tipo)
        assert estilo["text_color_disabled"] == theme.DESABILITADO_TEXTO
        assert estilo["text_color_disabled"] != estilo["text_color"]


def test_cor_progresso_pelo_desfecho():
    assert theme.cor_progresso(0.0) == theme.CIANO
    assert theme.cor_progresso(0.62) == theme.CIANO
    assert theme.cor_progresso(1.0) == theme.SUCESSO
    assert theme.cor_progresso(0.62, "cancelando") == theme.ALERTA
    assert theme.cor_progresso(1.0, "cancelando") == theme.ALERTA


def test_texto_progresso_limitado():
    assert theme.texto_progresso(0) == "0%"
    assert theme.texto_progresso(0.62) == "62%"
    assert theme.texto_progresso(1) == "100%"
    assert theme.texto_progresso(1.4) == "100%"
    assert theme.texto_progresso(-0.2) == "0%"
    assert theme.texto_progresso(None) == "0%"


def test_status_trabalhando_na_familia_ameixa():
    texto, fundo = theme.cores_status("Baixando páginas...")
    assert texto == theme.TRABALHANDO
    assert fundo == theme.TRABALHANDO_FUNDO
    # Quarentena/página removida de propósito continua verde.
    assert theme.cores_status("Pronto (11 páginas • 1 removida)")[0] \
        == theme.SUCESSO


def test_contraste_do_texto_sobre_superficies():
    for fundo in (theme.FUNDO, theme.SUPERFICIE, theme.SUPERFICIE_2,
                  theme.LINHA_HOVER):
        assert _contraste(theme.TEXTO, fundo) >= 7.0
        assert _contraste(theme.TEXTO_SUAVE, fundo) >= 4.5
    # Texto branco sobre o coral primário continua legível.
    assert _contraste(theme.ACENTO_TEXTO, theme.ACENTO) >= 2.5
