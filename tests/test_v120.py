"""Testes da v1.2.0: status honesto e tema visual, todos offline.

A correção central: página removida intencionalmente pela
limpeza/quarentena (banner/propaganda) não torna o capítulo incompleto.
``Incompleto`` é só falta real de download. Também cobre o manifesto com
removidas (cache/retomada sem rebaixar nem ressuscitar) e as constantes
do novo tema da interface.
"""

import json
import re
from pathlib import Path

from src.core.config import APP_VERSION, MANIFEST_FILENAME, QUARENTENA_DIRNAME
from src.core.engine import MangaEngine, gravar_manifesto, manifesto_confere
from src.ui import theme
from tests.test_download_e_cache import _bytes_imagem
from tests.test_v110 import _engine_teste, _item_fila

RAIZ = Path(__file__).resolve().parent.parent


def _baixar(monkeypatch, tmp_path, urls, comportamento):
    """Roda a fila com download simulado; comportamento(url)->bytes|None."""
    engine = _engine_teste()
    monkeypatch.setattr(engine, "_extrair_urls_imagens", lambda item: urls)
    baixadas = []

    def salvar(url, path, referer=None, **_kw):
        baixadas.append(url)
        conteudo = comportamento(url)
        if conteudo is None:
            return False
        Path(path).write_bytes(conteudo)
        return True

    monkeypatch.setattr(engine, "_save_image_file", salvar)
    status = []
    resumo = engine.download_queue(
        _item_fila(), str(tmp_path), "cbz",
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {})
    return engine, resumo, status, baixadas


def test_removida_na_limpeza_nao_e_incompleto(monkeypatch, tmp_path):
    """Banner removido de propósito: Pronto, completo, removida contada."""
    urls = [f"https://exemplo.com/{i}.jpg" for i in range(1, 7)]

    def comportamento(url):
        # A 1ª "página" é um banner minúsculo: a limpeza a quarentena.
        return b"banner" if url.endswith("/1.jpg") else _bytes_imagem()

    _engine, resumo, status, _baixadas = _baixar(
        monkeypatch, tmp_path, urls, comportamento)

    assert resumo["completos"] == 1
    assert resumo["incompletos"] == 0
    assert resumo["paginas_removidas"] == 1
    assert "Pronto (5 páginas • 1 removida)" in status
    assert not any(msg.startswith("Incompleto") for msg in status)

    pasta = tmp_path / "Serie Teste" / "Cap_001"
    manifesto = json.loads(
        (pasta / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert manifesto["completo"] is True
    assert manifesto["paginas_removidas"] == 1
    assert [r["nome"] for r in manifesto["removidas"]] == ["0001.jpg"]
    assert manifesto_confere(pasta)
    # Nada apagado: o banner continua recuperável na quarentena.
    assert (pasta / QUARENTENA_DIRNAME / "0001.jpg").is_file()


def test_falta_real_continua_incompleto_mesmo_com_removida(monkeypatch, tmp_path):
    """Erro de download é incompleto, ainda que outra página foi removida."""
    urls = [f"https://exemplo.com/{i}.jpg" for i in range(1, 7)]

    def comportamento(url):
        if url.endswith("/1.jpg"):
            return b"banner"          # removida de propósito
        if url.endswith("/6.jpg"):
            return None               # falta real (erro de download)
        return _bytes_imagem()

    _engine, resumo, status, _baixadas = _baixar(
        monkeypatch, tmp_path, urls, comportamento)

    assert resumo["completos"] == 0
    assert resumo["incompletos"] == 1
    assert resumo["paginas_removidas"] == 1
    assert "Incompleto (4/6) • 1 removida" in status
    manifesto = json.loads(
        (tmp_path / "Serie Teste" / "Cap_001" / MANIFEST_FILENAME)
        .read_text(encoding="utf-8"))
    assert manifesto["completo"] is False


def test_retomada_nao_rebaixa_nem_ressuscita_removida(monkeypatch, tmp_path):
    """Segunda execução usa o cache: removida não volta nem é rebaixada."""
    urls = [f"https://exemplo.com/{i}.jpg" for i in range(1, 7)]
    comportamento = lambda url: (  # noqa: E731 - simulação curta do teste
        b"banner" if url.endswith("/1.jpg") else _bytes_imagem())
    engine, resumo, _status, _baixadas = _baixar(
        monkeypatch, tmp_path, urls, comportamento)
    assert resumo["completos"] == 1

    # Nova execução: nem extrair URLs nem baixar página alguma.
    monkeypatch.setattr(
        engine, "_extrair_urls_imagens",
        lambda item: (_ for _ in ()).throw(AssertionError("não extrair")))
    monkeypatch.setattr(
        engine, "_save_image_file",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("não baixar")))
    status = []
    resumo2 = engine.download_queue(
        _item_fila(), str(tmp_path), "cbz",
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {})

    assert resumo2["completos"] == 1
    assert resumo2["paginas_removidas"] == 1
    assert "Pronto (5 páginas • 1 removida)" in status
    pasta = tmp_path / "Serie Teste" / "Cap_001"
    assert not (pasta / "0001.jpg").exists()  # não ressuscitou
    assert (pasta / QUARENTENA_DIRNAME / "0001.jpg").is_file()


def test_manifesto_antigo_com_quarentena_e_migrado(monkeypatch, tmp_path):
    """Manifesto pré-v1.2.0 sem removidas: quarentena no disco é respeitada."""
    pasta = tmp_path / "Serie Teste" / "Cap_001"
    (pasta / QUARENTENA_DIRNAME).mkdir(parents=True)
    urls = ["https://exemplo.com/1.jpg", "https://exemplo.com/2.jpg"]
    (pasta / QUARENTENA_DIRNAME / "0001.jpg").write_bytes(b"banner")
    (pasta / "0002.jpg").write_bytes(_bytes_imagem())
    # Formato antigo: só urls/arquivos/completo (incompleto pela quarentena).
    (pasta / MANIFEST_FILENAME).write_text(json.dumps({
        "urls_esperadas": urls,
        "arquivos": [{"nome": "0002.jpg",
                      "tamanho": (pasta / "0002.jpg").stat().st_size}],
        "completo": False,
    }), encoding="utf-8")

    engine = _engine_teste()
    monkeypatch.setattr(
        engine, "_save_image_file",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("não baixar")))
    status = []
    resumo = engine.download_queue(
        _item_fila(), str(tmp_path), "cbz",
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {})

    assert resumo["completos"] == 1
    assert resumo["paginas_removidas"] == 1
    assert "Pronto (1 página • 1 removida)" in status
    assert manifesto_confere(pasta)  # manifesto regravado já no formato novo


def test_manifesto_completo_exige_contabilizar_tudo(tmp_path):
    pasta = tmp_path / "Cap_001"
    (pasta / QUARENTENA_DIRNAME).mkdir(parents=True)
    (pasta / "0002.jpg").write_bytes(_bytes_imagem())
    (pasta / QUARENTENA_DIRNAME / "0001.jpg").write_bytes(b"banner")

    manifesto = gravar_manifesto(
        pasta, ["u1", "u2"], ["0002.jpg"], removidas=["0001.jpg"])
    assert manifesto["completo"] is True
    assert manifesto_confere(pasta)

    # Removida adulterada depois: o cache deixa de conferir.
    (pasta / QUARENTENA_DIRNAME / "0001.jpg").write_bytes(b"outro tamanho!")
    assert not manifesto_confere(pasta)

    # Só removidas, nenhuma página de verdade: não é capítulo completo.
    manifesto = gravar_manifesto(pasta, ["u1"], [], removidas=["0001.jpg"])
    assert manifesto["completo"] is False


# ----------------------------------------------------------------------
# Tema visual da interface (sem abrir janela)
# ----------------------------------------------------------------------
def test_tema_paleta_e_hierarquia():
    hex_cor = re.compile(r"^#[0-9A-Fa-f]{6}$")
    for cor in (theme.FUNDO, theme.SUPERFICIE, theme.SUPERFICIE_2,
                theme.BORDA, theme.TEXTO, theme.TEXTO_SUAVE, theme.ACENTO,
                theme.CIANO, theme.SUCESSO, theme.ALERTA, theme.ERRO):
        assert hex_cor.match(cor), cor
    # Fundo, superfície e texto são camadas distintas e legíveis.
    assert len({theme.FUNDO, theme.SUPERFICIE, theme.TEXTO}) == 3

    primario = theme.estilo_botao("primario")
    secundario = theme.estilo_botao("secundario")
    perigo = theme.estilo_botao("perigo")
    assert primario["fg_color"] == theme.ACENTO
    assert secundario["fg_color"] != primario["fg_color"]
    assert perigo["text_color"] == theme.ERRO
    assert perigo["fg_color"] == "transparent"

    # Tipografia hierárquica: título maior que seção, seção maior que texto.
    assert theme.FONTE_TITULO[1] > theme.FONTE_SECAO[1] >= theme.FONTE_TEXTO[1]


def test_tema_cores_de_status_semanticas():
    assert theme.cores_status("Pronto (12 páginas)")[0] == theme.SUCESSO
    # Removida de propósito continua verde: não é problema.
    assert theme.cores_status(
        "Pronto (11 páginas • 1 removida)")[0] == theme.SUCESSO
    assert theme.cores_status("Incompleto (10/12)")[0] == theme.ALERTA
    assert theme.cores_status("Cancelado (5/12)")[0] == theme.NEUTRO
    assert theme.cores_status("Aguardando...")[0] == theme.NEUTRO
    assert theme.cores_status("Baixando...")[0] == theme.TRABALHANDO


def test_versao_consistente():
    assert APP_VERSION == "1.4.0"
    pyproject = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "1.4.0"' in pyproject
    changelog = (RAIZ / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [1.2.0] - 2026-12-12" in changelog
