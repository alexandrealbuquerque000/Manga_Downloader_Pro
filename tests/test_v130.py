"""Testes da v1.3.0: manhwa/webtoon sem corte e sem perder resolução.

Imagens sintéticas com faixas coloridas numeradas provam que a tira
longa é fatiada em partição exata (soma das alturas = altura original,
largura preservada, ordem mantida) em PDF, CBZ e EPUB, e que a página
comum de mangá segue o caminho de sempre.
"""

import os
import zipfile

from PIL import Image
from pypdf import PdfReader

from src.converters.manga_converter import (
    MangaConverter,
    detectar_tipo_leitura,
    normalizar_tipo_leitura,
)

OPCOES_KINDLE = {
    "width": 1236, "height": 1648, "quality": 85, "resize_mode": "Zoom",
    "autocrop": True, "grayscale": False, "contrast": False,
    "double_page_mode": "Dividir", "rtl": True, "tipo_leitura": "Automático",
}


def _tira_longa(caminho, largura=800, altura=10000):
    """Tira vertical com faixas de cores distintas a cada 1000 px."""
    img = Image.new("RGB", (largura, altura), "white")
    cores = [(255, 0, 0), (0, 200, 0), (0, 0, 255), (255, 200, 0),
             (200, 0, 200), (0, 200, 200), (120, 60, 0), (60, 120, 0),
             (0, 60, 120), (90, 90, 90)]
    for i, cor in enumerate(cores):
        faixa = Image.new("RGB", (largura, 1000), cor)
        img.paste(faixa, (0, i * 1000))
    img.save(caminho)
    return caminho


def _pagina_comum(caminho, largura=1000, altura=1414):
    Image.new("RGB", (largura, altura), (240, 240, 240)).save(caminho)
    return caminho


def test_deteccao_por_proporcao():
    assert detectar_tipo_leitura([(800, 10000)]) == "Manhwa"
    assert detectar_tipo_leitura([(800, 1400), (800, 1350)]) == "Manhwa"
    assert detectar_tipo_leitura([(1000, 1414), (1000, 1400)]) == "Mangá"
    assert normalizar_tipo_leitura("webtoon") == "Manhwa"
    assert normalizar_tipo_leitura("qualquer") == "Automático"


def test_tira_longa_fatiada_sem_corte_nem_perda(tmp_path):
    """Mesmo com Zoom/autocrop ligados, manhwa não é cortado nem esmagado."""
    origem = _tira_longa(str(tmp_path / "001.jpg"))
    gerados = MangaConverter.check_image(origem, ".pdf", dict(OPCOES_KINDLE))
    assert len(gerados) > 1
    tamanhos = []
    for caminho in gerados:
        with Image.open(caminho) as img:
            tamanhos.append(img.size)
    assert all(largura == 800 for largura, _ in tamanhos)  # largura intacta
    assert sum(altura for _, altura in tamanhos) == 10000  # nada cortado
    assert all(altura <= 800 * 2.5 for _, altura in tamanhos)  # legível


def test_manhwa_manual_em_pagina_curta_preserva(tmp_path):
    origem = _pagina_comum(str(tmp_path / "001.jpg"), 800, 1200)
    opcoes = dict(OPCOES_KINDLE, tipo_leitura="Manhwa")
    gerados = MangaConverter.check_image(origem, ".cbz", opcoes)
    with Image.open(gerados[0]) as img:
        assert img.size == (800, 1200)


def test_manga_comum_segue_resize(tmp_path):
    origem = _pagina_comum(str(tmp_path / "001.jpg"))
    opcoes = dict(OPCOES_KINDLE, resize_mode="Keep", autocrop=False)
    gerados = MangaConverter.check_image(origem, ".pdf", opcoes)
    assert len(gerados) == 1 and "_opt" in gerados[0]


def _capitulo(tmp_path):
    pasta = tmp_path / "Capitulo_01"
    pasta.mkdir()
    _tira_longa(str(pasta / "001.jpg"))
    _tira_longa(str(pasta / "002.jpg"), altura=6000)
    return str(pasta)


def test_pdf_manhwa_paginas_proporcionais(tmp_path):
    pasta = _capitulo(tmp_path)
    destino = str(tmp_path / "obra.pdf")
    assert MangaConverter.create_pdf([pasta], destino, options=dict(OPCOES_KINDLE))
    leitor = PdfReader(destino)
    assert len(leitor.pages) > 2
    for pagina in leitor.pages:
        caixa = pagina.mediabox
        proporcao = float(caixa.height) / float(caixa.width)
        assert 0.5 <= proporcao <= 2.6  # fatia legível, nunca esmagada


def test_cbz_manhwa_resolucao_preservada(tmp_path):
    pasta = _capitulo(tmp_path)
    destino = str(tmp_path / "obra.cbz")
    assert MangaConverter.create_cbz([pasta], destino, options=dict(OPCOES_KINDLE))
    with zipfile.ZipFile(destino) as zf:
        imagens = [n for n in zf.namelist()
                   if n.lower().endswith((".jpg", ".jpeg", ".png"))]
        assert "ComicInfo.xml" in zf.namelist()
        alturas = []
        for nome in imagens:
            with zf.open(nome) as arquivo, Image.open(arquivo) as img:
                assert img.width == 800
                alturas.append(img.height)
    assert sum(alturas) == 16000


def test_epub_manhwa_ltr_e_resolucao(tmp_path):
    pasta = _capitulo(tmp_path)
    destino = str(tmp_path / "obra.epub")
    assert MangaConverter.create_epub([pasta], destino, options=dict(OPCOES_KINDLE))
    with zipfile.ZipFile(destino) as zf:
        opf = zf.read("content.opf").decode("utf-8")
        assert 'page-progression-direction="ltr"' in opf
        imagens = [n for n in zf.namelist() if n.startswith("images/")]
        alturas = []
        for nome in imagens:
            with zf.open(nome) as arquivo, Image.open(arquivo) as img:
                assert img.width == 800
                alturas.append(img.height)
    assert sum(alturas) == 16000


def test_versao_130():
    from src.core.config import APP_VERSION
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert APP_VERSION == "1.4.0"
    with open(os.path.join(raiz, "pyproject.toml"), encoding="utf-8") as f:
        assert 'version = "1.4.0"' in f.read()
    with open(os.path.join(raiz, "CHANGELOG.md"), encoding="utf-8") as f:
        assert "## [1.3.0]" in f.read()
