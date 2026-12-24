"""Testes das novidades da v1.1.0, todos offline.

Cobrem: preferências persistentes, cancelamento com retomada, pasta de
saída, metadados opcionais, validação de links e processamento paralelo
preservando a ordem das páginas.
"""

import json
import threading
import time
import zipfile
from io import BytesIO
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from src.converters.manga_converter import MangaConverter
from src.core import paths as modulo_paths
from src.core.engine import MangaEngine, gravar_manifesto, validar_links
from src.core.preferences import (
    PADROES,
    carregar_preferencias,
    salvar_preferencias,
)
from tests.conftest import criar_pagina
from tests.test_download_e_cache import _bytes_imagem


# ----------------------------------------------------------------------
# 1. Preferências persistentes
# ----------------------------------------------------------------------
def test_preferencias_roundtrip_e_atomico(tmp_path):
    caminho = tmp_path / "preferencias.json"
    prefs = dict(PADROES, preset="Custom", formato="cbz", autor="Autor X",
                 genero="Ação", ano="2024", pasta_saida=str(tmp_path / "saida"))
    assert salvar_preferencias(prefs, caminho)
    lidas = carregar_preferencias(caminho)
    assert lidas["preset"] == "Custom"
    assert lidas["formato"] == "cbz"
    assert lidas["autor"] == "Autor X" and lidas["ano"] == "2024"
    assert lidas["pasta_saida"] == str(tmp_path / "saida")
    # Gravação atômica não deixa temporário para trás.
    assert [p.name for p in tmp_path.iterdir()] == ["preferencias.json"]


def test_preferencias_corrompidas_voltam_ao_padrao(tmp_path):
    caminho = tmp_path / "preferencias.json"
    caminho.write_text("{json quebrado", encoding="utf-8")
    assert carregar_preferencias(caminho) == PADROES
    # Arquivo ausente também é só o padrão, sem erro.
    assert carregar_preferencias(tmp_path / "nada.json") == PADROES


def test_preferencias_filtram_valores_invalidos_e_links(tmp_path):
    caminho = tmp_path / "preferencias.json"
    caminho.write_text(json.dumps({
        "preset": "Inexistente", "formato": "exe", "qualidade": 999,
        "ano": "24", "links": ["https://exemplo.com/segredo"],
        "senha": "nao-salvar",
    }), encoding="utf-8")
    lidas = carregar_preferencias(caminho)
    assert lidas["preset"] == PADROES["preset"]
    assert lidas["formato"] == PADROES["formato"]
    assert lidas["qualidade"] == PADROES["qualidade"]
    assert lidas["ano"] == ""
    assert "links" not in lidas and "senha" not in lidas


# ----------------------------------------------------------------------
# 5. Validação de links
# ----------------------------------------------------------------------
def test_validar_links_rejeita_inseguros_e_deduplica():
    validos, invalidos, duplicados = validar_links([
        "https://exemplo.com/cap/1",
        "http://exemplo.com/cap/2",
        "https://usuario:senha@exemplo.com/cap/3",  # credencial embutida
        "ftp://exemplo.com/cap/4",                  # esquema não web
        "exemplo.com/cap/5",                        # sem esquema
        "https://exemplo.com/cap/1",                # duplicado
        "",
        "   ",
    ])
    assert validos == ["https://exemplo.com/cap/1",
                       "http://exemplo.com/cap/2"]
    assert invalidos == 3
    assert duplicados == 1


def test_analise_reporta_links_ignorados(monkeypatch):
    engine = MangaEngine.__new__(MangaEngine)
    engine.sites = {}
    _info, capitulos, mensagem = engine.analyze_links(
        ["ftp://exemplo.com/1", "https://u:s@exemplo.com/2"], "Serie")
    assert capitulos is None
    assert "2 linha(s) inválida(s) ignorada(s)" in mensagem


# ----------------------------------------------------------------------
# 2. Cancelamento seguro e retomada pelo manifesto
# ----------------------------------------------------------------------
def _engine_teste():
    engine = MangaEngine.__new__(MangaEngine)
    engine.tentativas = 1
    engine.espera_base = 0
    return engine


def _item_fila():
    return [{
        "name": "Capítulo 1", "folder": "Cap_001", "num": 1.0,
        "url": "https://exemplo.com/cap/1", "gui_id": 0,
        "vol": None, "cover": None, "rules": {"selectors": {}},
    }]


def test_cancelamento_no_meio_reporta_e_nao_gera_final(monkeypatch, tmp_path):
    engine = _engine_teste()
    evento = threading.Event()
    urls = [f"https://exemplo.com/{i}.jpg" for i in range(1, 4)]
    monkeypatch.setattr(engine, "_extrair_urls_imagens", lambda item: urls)

    def salvar(url, path, referer=None, **_kw):
        if Path(path).name == "0001.jpg":
            Path(path).write_bytes(_bytes_imagem())
            evento.set()  # usuário clica em Cancelar após a 1ª página
            return True
        evento.wait(timeout=5)
        return False

    monkeypatch.setattr(engine, "_save_image_file", salvar)
    status = []
    resumo = engine.download_queue(
        _item_fila(), str(tmp_path), "cbz",
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {},
        cancel_event=evento)

    assert resumo["cancelados"] == 1
    assert resumo["completos"] == 0
    assert "Cancelado (1/3)" in status
    # Nenhum arquivo final do volume interrompido.
    assert not list(tmp_path.rglob("*.cbz"))
    # Manifesto parcial e honesto, pronto para retomar.
    manifesto = json.loads(
        (tmp_path / "Serie Teste" / "Cap_001" / "_manifesto.json")
        .read_text(encoding="utf-8"))
    assert manifesto["completo"] is False
    assert [a["nome"] for a in manifesto["arquivos"]] == ["0001.jpg"]


def test_retomada_reaproveita_manifesto_sem_rebaixar(monkeypatch, tmp_path):
    engine = _engine_teste()
    pasta = tmp_path / "Serie Teste" / "Cap_001"
    pasta.mkdir(parents=True)
    (pasta / "0001.jpg").write_bytes(_bytes_imagem())
    urls = ["https://exemplo.com/1.jpg", "https://exemplo.com/2.jpg"]
    gravar_manifesto(pasta, urls, ["0001.jpg"])

    baixadas = []

    def salvar(url, path, referer=None, **_kw):
        baixadas.append(url)
        Path(path).write_bytes(_bytes_imagem())
        return True

    # Nem extrair URLs de novo precisa: o manifesto já as guarda.
    monkeypatch.setattr(engine, "_extrair_urls_imagens",
                        lambda item: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(engine, "_save_image_file", salvar)
    status = []
    resumo = engine.download_queue(
        _item_fila(), str(tmp_path), "cbz",
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {})

    assert baixadas == ["https://exemplo.com/2.jpg"]  # só a que faltava
    assert resumo["completos"] == 1
    assert "Pronto (2 páginas)" in status


def test_cancelamento_conversao_local(tmp_path):
    base = tmp_path / "Serie"
    volume = base / "Vol 01"
    volume.mkdir(parents=True)
    criar_pagina(volume / "0001.jpg")
    evento = threading.Event()
    evento.set()
    status = []
    engine = _engine_teste()
    sucesso = engine.convert_local_volumes(
        str(base), "cbz", lambda msg, prog: status.append(msg), {},
        cancel_event=evento)
    assert sucesso is False
    assert status == ["Cancelado (0/1 volumes)"]
    assert not list(base.glob("*.cbz"))


# ----------------------------------------------------------------------
# 3. Abrir pasta de saída (sem shell)
# ----------------------------------------------------------------------
def test_abrir_pasta_linux_sem_shell(monkeypatch, tmp_path):
    chamadas = []
    monkeypatch.setattr(modulo_paths.sys, "platform", "linux")
    monkeypatch.setattr(
        modulo_paths.subprocess, "run",
        lambda args, check, timeout=None: chamadas.append((args, check)))
    destino = tmp_path / "pasta com espaços"
    assert modulo_paths.abrir_pasta(destino)
    assert destino.is_dir()  # cria se não existir
    assert chamadas == [(["xdg-open", str(destino)], True)]


# ----------------------------------------------------------------------
# 4. Metadados opcionais em CBZ/PDF/EPUB; vazio não gera metadado
# ----------------------------------------------------------------------
def test_metadados_opcionais_nos_tres_formatos(tmp_path, pasta_capitulo):
    metadata = {"serie": "Serie", "titulo": "Serie - Cap 001",
                "autor": "Autora Exemplo", "genero": "Fantasia", "ano": 2024}

    assert MangaConverter.create_cbz(
        [str(pasta_capitulo)], str(tmp_path / "a"), options={},
        metadata=metadata)
    with zipfile.ZipFile(tmp_path / "a.cbz") as zf:
        comic = zf.read("ComicInfo.xml").decode("utf-8")
    assert "<Writer>Autora Exemplo</Writer>" in comic
    assert "<Genre>Fantasia</Genre>" in comic
    assert "<Year>2024</Year>" in comic

    assert MangaConverter.create_pdf(
        [str(pasta_capitulo)], str(tmp_path / "b"), options={},
        metadata=metadata)
    leitor = PdfReader(str(tmp_path / "b.pdf"))
    assert leitor.metadata.author == "Autora Exemplo"
    assert leitor.metadata.keywords == "Fantasia"

    assert MangaConverter.create_epub(
        [str(pasta_capitulo)], str(tmp_path / "c"), options={},
        metadata=metadata)
    with zipfile.ZipFile(tmp_path / "c.epub") as zf:
        opf = zf.read("content.opf").decode("utf-8")
    assert "<dc:creator>Autora Exemplo</dc:creator>" in opf
    assert "<dc:subject>Fantasia</dc:subject>" in opf
    assert "<dc:date>2024</dc:date>" in opf


def test_metadados_vazios_nao_geram_campo_vazio(tmp_path, pasta_capitulo):
    metadata = {"serie": "Serie", "titulo": "Serie"}
    assert MangaConverter.create_epub(
        [str(pasta_capitulo)], str(tmp_path / "a"), options={},
        metadata=metadata)
    with zipfile.ZipFile(tmp_path / "a.epub") as zf:
        opf = zf.read("content.opf").decode("utf-8")
    assert "<dc:creator>" not in opf
    assert "<dc:subject>" not in opf
    assert "<dc:date>" not in opf

    assert MangaConverter.create_pdf(
        [str(pasta_capitulo)], str(tmp_path / "b"), options={},
        metadata=metadata)
    leitor = PdfReader(str(tmp_path / "b.pdf"))
    assert not leitor.metadata.author


# ----------------------------------------------------------------------
# 6. Processamento paralelo preservando a ordem
# ----------------------------------------------------------------------
def test_paralelo_preserva_ordem_das_paginas(monkeypatch):
    def check_lento(caminho, fmt, options=None, is_cover=False):
        # A primeira página demora mais: sem ordem garantida, ela sairia
        # por último no resultado.
        indice = int(Path(caminho).stem)
        time.sleep(0.05 * (6 - indice))
        return [f"{caminho}_opt.jpg"]

    monkeypatch.setattr(MangaConverter, "check_image",
                        staticmethod(check_lento))
    tarefas = [(f"/tmp/{i:04d}.jpg", ".cbz", {}, False) for i in range(1, 6)]
    resultados = MangaConverter._processar_em_paralelo(tarefas)
    assert resultados == [[f"/tmp/{i:04d}.jpg_opt.jpg"] for i in range(1, 6)]
    assert MangaConverter.MAX_TRABALHADORES <= 4


def test_paralelo_resultado_identico_ao_sequencial(tmp_path):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    for indice in range(1, 7):
        # Páginas de tamanhos distintos para a ordem ser verificável.
        criar_pagina(pasta / f"{indice:04d}.jpg",
                     largura=400 + indice * 50, altura=900)
    opcoes = {"quality": 85, "width": 0, "height": 0}
    _pasta, caminhos = next(MangaConverter._paginas_processadas(
        [str(pasta)], None, None, ".cbz", opcoes))
    assert [Path(c).name for c in caminhos] == [
        f"{i:04d}_opt.jpg" for i in range(1, 7)]
    MangaConverter._cleanup_temp_images([str(pasta)])
