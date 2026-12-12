"""Conversores CBZ/EPUB/PDF gerando arquivos válidos, offline."""

import zipfile
from pathlib import Path

from pypdf import PdfReader

from src.converters.manga_converter import MangaConverter
from tests.conftest import criar_pagina


def test_cbz_valido_com_comicinfo_completo(tmp_path, pasta_capitulo, opcoes_kindle):
    destino = str(tmp_path / "Serie - Vol 01")
    metadata = {"serie": "Serie Teste", "volume": 1, "capitulo": 1,
                "titulo": "Serie Teste - Vol 01"}
    assert MangaConverter.create_cbz(
        [str(pasta_capitulo)], destino, options=opcoes_kindle, metadata=metadata)

    arquivo = Path(destino + ".cbz")
    assert arquivo.is_file() and arquivo.stat().st_size > 0
    with zipfile.ZipFile(arquivo) as zf:
        nomes = zf.namelist()
        comic_info = zf.read("ComicInfo.xml").decode("utf-8")
    assert len([n for n in nomes if n.lower().endswith((".jpg", ".jpeg"))]) == 3
    assert "<Series>Serie Teste</Series>" in comic_info
    assert "<Volume>1</Volume>" in comic_info
    # Grayscale ligado precisa refletir no preto-e-branco (antes era fixo).
    assert "<BlackAndWhite>Yes</BlackAndWhite>" in comic_info
    assert "<LanguageISO>pt</LanguageISO>" in comic_info


def test_epub_valido_com_escape_xml(tmp_path, pasta_capitulo, opcoes_kindle):
    destino = str(tmp_path / "saida")
    metadata = {"titulo": "Serie <Teste> & Filhos", "serie": "Serie"}
    assert MangaConverter.create_epub(
        [str(pasta_capitulo)], destino, options=opcoes_kindle, metadata=metadata)

    with zipfile.ZipFile(destino + ".epub") as zf:
        # mimetype primeiro e sem compressão, como manda o padrão EPUB.
        primeiro = zf.infolist()[0]
        assert primeiro.filename == "mimetype"
        assert primeiro.compress_type == zipfile.ZIP_STORED
        opf = zf.read("content.opf").decode("utf-8")
        paginas = [n for n in zf.namelist() if n.startswith("images/")]
    assert len(paginas) == 3
    assert "Serie &lt;Teste&gt; &amp; Filhos" in opf
    assert 'page-progression-direction="rtl"' in opf


def test_pdf_valido_com_paginas(tmp_path, pasta_capitulo, opcoes_kindle):
    destino = str(tmp_path / "saida")
    assert MangaConverter.create_pdf(
        [str(pasta_capitulo)], destino, options=opcoes_kindle,
        metadata={"titulo": "Serie Teste", "serie": "Serie Teste"})
    leitor = PdfReader(destino + ".pdf")
    assert len(leitor.pages) == 3
    assert leitor.metadata.title == "Serie Teste"


def test_conversor_sem_pagina_valida_falha(tmp_path):
    pasta_vazia = tmp_path / "Cap_999"
    pasta_vazia.mkdir()
    (pasta_vazia / "0001.jpg").write_bytes(b"<html>erro 404</html>")
    assert not MangaConverter.create_cbz(
        [str(pasta_vazia)], str(tmp_path / "x"), options={}, metadata={})
    assert not (tmp_path / "x.cbz").exists()


def test_pagina_dupla_dividida_rtl(tmp_path):
    pasta = tmp_path / "Cap_002"
    pasta.mkdir()
    criar_pagina(pasta / "0001.jpg", largura=1600, altura=900)
    opcoes = {"rtl": True, "double_page_mode": "Dividir", "width": 0,
              "height": 0, "quality": 85}
    caminhos = MangaConverter.check_image(str(pasta / "0001.jpg"), ".cbz", opcoes)
    assert len(caminhos) == 2


def test_auto_crop_remove_bordas(tmp_path):
    caminho = criar_pagina(tmp_path / "pagina.jpg", largura=1000, altura=1400)
    from PIL import Image
    with Image.open(caminho) as img:
        cortada = MangaConverter.auto_crop_image(img.convert("RGB"))
    assert cortada.width < 1000 and cortada.height < 1400
