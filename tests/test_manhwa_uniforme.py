"""Regressão: manhwa com páginas uniformes e rolagem contínua sem gaps.

Bug relatado (iPad, PDF): páginas com tamanhos diferentes entre si e
espaço entre páginas ao rolar. Causa: cada imagem era fatiada sozinha em
pedaços fixos e a sobra virava uma última página curta (ex.: fatias de
810 pt e sobra de 270 pt), com largura variando conforme a imagem.

Correção provada aqui: o livro inteiro é uma tira contínua de largura
canônica, fatiada em alturas uniformes (diferença <= 1 px, soma exata,
sem padding), e no PDF toda página tem a mesma caixa em pontos com a
imagem preenchendo a página inteira (sem margem).
"""

import re
import zipfile

from PIL import Image
from pypdf import PdfReader

from src.converters.manga_converter import (
    MangaConverter,
    alturas_fatias_uniformes,
    largura_canonica_manhwa,
    proporcao_fatia_manhwa,
)

# Preset tipo iPad (4:3), o cenário do bug.
OPCOES_IPAD = {
    "width": 1200, "height": 1600, "quality": 90, "resize_mode": "Keep",
    "autocrop": False, "grayscale": False, "contrast": False,
    "double_page_mode": "Manter", "rtl": False, "tipo_leitura": "Automático",
}


def _imagem(caminho, largura, altura, cor=(120, 80, 200)):
    Image.new("RGB", (largura, altura), cor).save(caminho, quality=92)
    return str(caminho)


def _capitulo(tmp_path, nome, especificacoes):
    """Cria capítulo com imagens [(largura, altura), ...] numeradas."""
    pasta = tmp_path / nome
    pasta.mkdir()
    for indice, (largura, altura) in enumerate(especificacoes, 1):
        _imagem(pasta / f"{indice:03d}.jpg", largura, altura,
                cor=(indice * 50 % 256, 100, 150))
    return str(pasta)


def _tamanhos_imagens_zip(zf, nomes):
    tamanhos = []
    for nome in nomes:
        with zf.open(nome) as arquivo, Image.open(arquivo) as img:
            tamanhos.append(img.size)
    return tamanhos


# ----------------------------------------------------------------------
# Unidade: partição uniforme e geometria
# ----------------------------------------------------------------------
def test_alturas_fatias_soma_exata_e_uniformes():
    for total, alvo in [(10000, 1067), (6000, 1067), (3000, 1200),
                        (1200, 1067), (800, 1067), (1, 1067), (16000, 1067)]:
        alturas = alturas_fatias_uniformes(total, alvo)
        assert sum(alturas) == total  # nada cortado, nada duplicado
        assert max(alturas) - min(alturas) <= 1  # sem página curta
    assert alturas_fatias_uniformes(0, 1000) == []
    # Página só um pouco acima do alvo não é partida em duas metades.
    assert alturas_fatias_uniformes(1200, 1067) == [1200]


def test_proporcao_fatia_segue_tela_e_largura_canonica():
    # iPad/Kindle 4:3: fatia na proporção da tela (antes mínimo 1,5).
    assert proporcao_fatia_manhwa(OPCOES_IPAD) == 1600 / 1200
    assert proporcao_fatia_manhwa({}) == 1.5
    # Mediana: página estreita isolada não derruba a largura do livro.
    assert largura_canonica_manhwa([800, 800, 720, 400], OPCOES_IPAD) == 760
    assert largura_canonica_manhwa([2000, 2000], OPCOES_IPAD) == 1200


# ----------------------------------------------------------------------
# PDF manhwa: caixa idêntica, imagem preenchendo, sem gap
# ----------------------------------------------------------------------
def test_pdf_manhwa_paginas_uniformes_sem_gap(tmp_path):
    # Larguras e alturas diferentes entre imagens e capítulos: era o que
    # gerava páginas de tamanhos diferentes (sobras de 270/450/405 pt).
    cap1 = _capitulo(tmp_path, "Cap_01", [(800, 10000), (720, 6000), (800, 3000)])
    cap2 = _capitulo(tmp_path, "Cap_02", [(800, 4500)])
    destino = str(tmp_path / "obra.pdf")
    assert MangaConverter.create_pdf([cap1, cap2], destino,
                                     options=dict(OPCOES_IPAD))

    leitor = PdfReader(destino)
    caixas = {(round(float(p.mediabox.width), 2),
               round(float(p.mediabox.height), 2)) for p in leitor.pages}
    assert len(caixas) == 1  # TODAS as páginas com a mesma caixa
    (largura_pt, altura_pt), = caixas
    assert largura_pt == 540.0
    # Proporção da página = proporção da tela do preset (4:3), aprox.
    assert abs(altura_pt / largura_pt - 1600 / 1200) < 0.1

    alturas_px = []
    for pagina in leitor.pages:
        assert float(pagina.mediabox.lower_left[0]) == 0
        assert float(pagina.mediabox.lower_left[1]) == 0
        # Imagem desenhada de (0,0) até (largura, altura) da página:
        # preenchimento total, margem zero => nenhum gap entre páginas.
        conteudo = pagina.get_contents().get_data().decode("ascii")
        matriz = re.search(r"q ([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) "
                           r"([\d.]+) ([\d.]+) cm", conteudo)
        numeros = [float(n) for n in matriz.groups()]
        assert numeros == [largura_pt, 0, 0, altura_pt, 0, 0]
        imagem = pagina["/Resources"]["/XObject"]["/Im0"].get_object()
        assert imagem["/Filter"] == "/DCTDecode"  # JPEG sem re-codificar
        assert int(imagem["/Width"]) == 800  # largura canônica única
        alturas_px.append(int(imagem["/Height"]))
    assert max(alturas_px) - min(alturas_px) <= 1
    # Soma das fatias = altura total normalizada (720->800 escala 6000
    # para 6667): partição exata, sem sobra e sem padding.
    assert sum(alturas_px) == 10000 + round(6000 * 800 / 720) + 3000 + 4500
    # Abre em rolagem contínua e o sumário aponta os capítulos.
    assert leitor.trailer["/Root"].get("/PageLayout") == "/OneColumn"
    titulos = [item.title for item in leitor.outline]
    assert titulos == ["Cap 01", "Cap 02"]


def test_pdf_manhwa_com_capa_mesma_caixa(tmp_path):
    cap = _capitulo(tmp_path, "Cap_01", [(800, 5000)])
    capa = _imagem(tmp_path / "capa.jpg", 600, 900)
    destino = str(tmp_path / "obra.pdf")
    assert MangaConverter.create_pdf([cap], destino, cover=capa,
                                     options=dict(OPCOES_IPAD))
    leitor = PdfReader(destino)
    caixas = {(round(float(p.mediabox.width), 2),
               round(float(p.mediabox.height), 2)) for p in leitor.pages}
    assert len(caixas) == 1  # nem a capa muda o tamanho da página
    assert leitor.outline[0].title == "Capa"


def test_pdf_manhwa_manual_paginas_curtas_viram_tira_uniforme(tmp_path):
    # Tipo manual Manhwa em páginas curtas: tira contínua uniforme,
    # sem fatiar cada página ao meio nem deixar sobra.
    cap = _capitulo(tmp_path, "Cap_01", [(800, 1200)] * 3)
    opcoes = dict(OPCOES_IPAD, tipo_leitura="Manhwa")
    destino = str(tmp_path / "obra.pdf")
    assert MangaConverter.create_pdf([cap], destino, options=opcoes)
    leitor = PdfReader(destino)
    assert len(leitor.pages) == 3
    alturas = [int(p["/Resources"]["/XObject"]["/Im0"].get_object()["/Height"])
               for p in leitor.pages]
    assert alturas == [1200, 1200, 1200]


# ----------------------------------------------------------------------
# CBZ/EPUB manhwa íntegros e uniformes
# ----------------------------------------------------------------------
def test_cbz_manhwa_fatias_uniformes_e_manifesto(tmp_path):
    cap = _capitulo(tmp_path, "Cap_01", [(800, 10000), (800, 6000)])
    # Manifesto, quarentena e temporário antigo não viram página.
    pasta = tmp_path / "Cap_01"
    (pasta / "_manifesto.json").write_text("{}", encoding="utf-8")
    quarentena = pasta / "_removidas"
    quarentena.mkdir()
    _imagem(quarentena / "001.jpg", 800, 5000)
    _imagem(pasta / "999_opt.jpg", 800, 5000)

    destino = str(tmp_path / "obra.cbz")
    assert MangaConverter.create_cbz([cap], destino, options=dict(OPCOES_IPAD))
    with zipfile.ZipFile(destino) as zf:
        assert zf.testzip() is None
        nomes = [n for n in zf.namelist()
                 if n.lower().endswith((".jpg", ".jpeg", ".png"))]
        comic_info = zf.read("ComicInfo.xml").decode("utf-8")
        tamanhos = _tamanhos_imagens_zip(zf, nomes)
    assert all(largura == 800 for largura, _ in tamanhos)
    alturas = [altura for _, altura in tamanhos]
    assert sum(alturas) == 16000  # soma exata da tira
    assert max(alturas) - min(alturas) <= 1
    # Automático detectou manhwa: ComicInfo não marca como mangá RTL.
    assert "<Manga>No</Manga>" in comic_info


def test_epub_manhwa_viewport_uniforme_e_integro(tmp_path):
    cap1 = _capitulo(tmp_path, "Cap_01", [(800, 10000)])
    cap2 = _capitulo(tmp_path, "Cap_02", [(720, 6000)])
    destino = str(tmp_path / "obra.epub")
    assert MangaConverter.create_epub([cap1, cap2], destino,
                                      options=dict(OPCOES_IPAD))
    with zipfile.ZipFile(destino) as zf:
        assert zf.testzip() is None
        assert zf.infolist()[0].filename == "mimetype"
        opf = zf.read("content.opf").decode("utf-8")
        imagens = [n for n in zf.namelist() if n.startswith("images/")]
        tamanhos = _tamanhos_imagens_zip(zf, imagens)
        viewports = set()
        for nome in zf.namelist():
            if re.fullmatch(r"page_\d+\.xhtml", nome):
                xhtml = zf.read(nome).decode("utf-8")
                viewports.add(re.search(
                    r'content="width=(\d+), height=(\d+)"', xhtml).groups())
    assert 'page-progression-direction="ltr"' in opf
    assert len(viewports) == 1  # viewport idêntico em toda página
    # Largura canônica = mediana de [800, 720] = 760, igual p/ todas.
    assert all(largura == 760 for largura, _ in tamanhos)
    alturas = [altura for _, altura in tamanhos]
    assert max(alturas) - min(alturas) <= 1
    assert sum(alturas) == round(10000 * 760 / 800) + round(6000 * 760 / 720)


# ----------------------------------------------------------------------
# Sem regressão: mangá normal e tipos manuais
# ----------------------------------------------------------------------
def test_pdf_manga_normal_largura_fixa_altura_proporcional(tmp_path):
    cap = _capitulo(tmp_path, "Cap_01", [(1000, 1414), (800, 1200), (400, 600)])
    opcoes = dict(OPCOES_IPAD, tipo_leitura="Mangá", width=0, height=0)
    destino = str(tmp_path / "obra.pdf")
    assert MangaConverter.create_pdf([cap], destino, options=opcoes)
    leitor = PdfReader(destino)
    assert len(leitor.pages) == 3  # página comum não é fatiada
    larguras = [round(float(p.mediabox.width), 2) for p in leitor.pages]
    alturas = [round(float(p.mediabox.height), 2) for p in leitor.pages]
    # Largura física idêntica (inclusive imagem estreita de 400 px);
    # altura proporcional à página original, sem forçar uniformidade.
    assert larguras == [540.0, 540.0, 540.0]
    assert alturas == [round(540 * 1414 / 1000, 2),
                       round(540 * 1200 / 800, 2),
                       round(540 * 600 / 400, 2)]


def test_manga_manual_em_tira_longa_nao_fatia(tmp_path):
    cap = _capitulo(tmp_path, "Cap_01", [(800, 10000)])
    opcoes = dict(OPCOES_IPAD, tipo_leitura="Mangá")
    destino = str(tmp_path / "obra.pdf")
    assert MangaConverter.create_pdf([cap], destino, options=opcoes)
    assert len(PdfReader(destino).pages) == 1


def test_cbz_epub_manga_normal_integros(tmp_path, pasta_capitulo,
                                          opcoes_kindle):
    destino_cbz = str(tmp_path / "manga.cbz")
    assert MangaConverter.create_cbz([str(pasta_capitulo)], destino_cbz,
                                     options=dict(opcoes_kindle))
    with zipfile.ZipFile(destino_cbz) as zf:
        assert zf.testzip() is None
        assert "<Manga>Yes</Manga>" in zf.read("ComicInfo.xml").decode("utf-8")
    destino_epub = str(tmp_path / "manga.epub")
    assert MangaConverter.create_epub([str(pasta_capitulo)], destino_epub,
                                      options=dict(opcoes_kindle))
    with zipfile.ZipFile(destino_epub) as zf:
        assert zf.testzip() is None
        opf = zf.read("content.opf").decode("utf-8")
    assert 'page-progression-direction="rtl"' in opf
