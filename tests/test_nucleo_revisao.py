"""Testes da revisão do núcleo pós-v1.3.0, todos offline.

Cada teste aqui nasceu de um defeito confirmado na auditoria: site
configurado que extraía zero páginas, webtoon perdendo a primeira e a
última página na limpeza, imagem truncada aceita como pronta, manifesto
adulterado conferindo, preferências que derrubavam a abertura, conversão
falha reportada como pronta, 404 repetido três vezes etc. A semântica da
v1.2.0 continua valendo: removida de propósito não é incompleto.
"""

import json
import struct
import threading
import time
import zlib
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

import pytest
import requests
from PIL import Image

from src.core import paths as modulo_paths
from src.core.config import MANIFEST_FILENAME, QUARENTENA_DIRNAME, get_config_path
from src.core.engine import (
    MangaEngine,
    carregar_sites,
    estimar_tempo_restante,
    extrair_numero_capitulo,
    formatar_duracao,
    gravar_manifesto,
    manifesto_confere,
    normalizar_dominio,
    validar_imagem_arquivo,
    validar_imagem_bytes,
    validar_links,
    validar_sites,
)
from src.core.logger import setup_logger
from src.core.paths import nome_saida_padronizado, sanitizar_nome
from src.core.preferences import PADROES, carregar_preferencias
from tests.conftest import criar_pagina
from tests.test_download_e_cache import _RespostaFalsa, _bytes_imagem
from tests.test_v110 import _engine_teste, _item_fila

RAIZ = Path(__file__).resolve().parent.parent


def _engine_com_html(monkeypatch, html_por_url):
    """Engine cujo download de HTML devolve o conteúdo simulado."""
    engine = _engine_teste()
    engine.sites = {}
    monkeypatch.setattr(
        engine, "_baixar_bytes",
        lambda url, limite, **_kw: html_por_url[url])
    return engine


# ----------------------------------------------------------------------
# sites.json validado entrada a entrada
# ----------------------------------------------------------------------
def test_sites_json_real_e_valido_sem_problemas():
    bruto = json.loads((RAIZ / "sites.json").read_text(encoding="utf-8"))
    sites, problemas = validar_sites(bruto)
    assert problemas == []
    assert set(sites) == {"mangakatana.com", "mangalivre.blog",
                          "mangalivre.to", "mangaorbit.com"}


@pytest.mark.parametrize("bruto", [
    [1, 2],
    "texto",
    {"x.com": {"selectors": "div"}},
    {"x.com": {"selectors": {}}},
    {"x.com": {"selectors": {"container_imagens": "div["}}},
    {"x.com": {"selectors": {"container_imagens": ""}}},
    {"sem-dominio": {"selectors": {"container_imagens": "div"}}},
])
def test_validar_sites_descarta_entrada_quebrada(bruto):
    sites, problemas = validar_sites(bruto)
    assert sites == {}
    assert problemas  # o motivo é dito, não escondido


def test_validar_sites_nome_invalido_cai_para_title_e_duplicado_fora():
    sites, problemas = validar_sites({
        "https://www.exemplo.com": {"selectors": {
            "container_imagens": "div#imgs", "nome_capitulo": 5}},
        "exemplo.com": {"selectors": {"container_imagens": "div#outro"}},
    })
    assert list(sites) == ["exemplo.com"]  # o primeiro fica
    assert sites["exemplo.com"]["selectors"]["nome_capitulo"] == "title"
    assert len(problemas) == 2


def test_carregar_sites_estruturalmente_errado_nao_levanta(tmp_path):
    arquivo = tmp_path / "sites.json"
    arquivo.write_text("[1, 2]", encoding="utf-8")
    assert carregar_sites(arquivo) == {}


def test_normalizar_dominio_tira_credencial_porta_e_ponto():
    assert normalizar_dominio("https://user:senha@www.exemplo.com:8443/cap") \
        == "exemplo.com"
    assert normalizar_dominio("exemplo.com.") == "exemplo.com"


# ----------------------------------------------------------------------
# Links, número do capítulo, tempo estimado
# ----------------------------------------------------------------------
def test_validar_links_nao_quebra_com_link_malformado():
    validos, invalidos, _dup = validar_links([
        "https://[::1/cap",            # IPv6 quebrado: era ValueError
        "https://exa mple.com/1",      # espaço no domínio
        "https://exemplo.com:99999/1",  # porta fora da faixa
        "HTTPS://exemplo.com/ok",
    ])
    assert validos == ["HTTPS://exemplo.com/ok"]
    assert invalidos == 3


def test_validar_links_aceita_texto_multilinha():
    validos, invalidos, duplicados = validar_links(
        "https://exemplo.com/1\nhttps://exemplo.com/2\nhttps://exemplo.com/1\n")
    assert validos == ["https://exemplo.com/1", "https://exemplo.com/2"]
    assert (invalidos, duplicados) == (0, 1)


@pytest.mark.parametrize("texto,esperado", [
    ("Serie 2024 - Vol 2 Capítulo 5", 5.0),   # não é 2024 nem 2
    ("Capítulo 10,5", 10.5),
    ("Chapter 12", 12.0),
    ("Serie - 7", 7.0),
    ("Especial", None),
])
def test_extrair_numero_capitulo(texto, esperado):
    assert extrair_numero_capitulo(texto) == esperado


def test_formatar_duracao_e_estimativa():
    assert formatar_duracao(45) == "45s"
    assert formatar_duracao(125) == "2min 05s"
    assert formatar_duracao(3780) == "1h 03min"
    assert estimar_tempo_restante(0, 10, 60) is None
    assert estimar_tempo_restante(5, 10, 60) == 60
    assert estimar_tempo_restante(10, 10, 60) == 0


# ----------------------------------------------------------------------
# Imagem truncada/bomba não é página pronta
# ----------------------------------------------------------------------
def test_imagem_truncada_e_rejeitada(tmp_path):
    dados = _bytes_imagem()
    assert validar_imagem_bytes(dados)
    assert not validar_imagem_bytes(dados[:len(dados) // 2])
    assert not validar_imagem_bytes(dados[:-10])
    arquivo = tmp_path / "0001.jpg"
    arquivo.write_bytes(dados[:len(dados) // 2])
    assert not validar_imagem_arquivo(arquivo)
    arquivo.write_bytes(dados)
    assert validar_imagem_arquivo(arquivo)


def _png_so_cabecalho(largura, altura):
    """PNG mínimo só com IHDR de dimensões absurdas (bomba de pixels)."""
    def pedaco(tipo, dados):
        return (struct.pack(">I", len(dados)) + tipo + dados
                + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + pedaco(b"IHDR", ihdr)
            + pedaco(b"IEND", b""))


def test_imagem_bomba_de_pixels_e_rejeitada():
    assert not validar_imagem_bytes(_png_so_cabecalho(20000, 20000))


# ----------------------------------------------------------------------
# Manifesto adulterado não confere; gravação atômica com data
# ----------------------------------------------------------------------
def _pasta_com_manifesto(tmp_path, manifesto):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    (pasta / "0001.jpg").write_bytes(b"x" * 10)
    (tmp_path / "fora.jpg").write_bytes(b"y" * 10)
    (pasta / MANIFEST_FILENAME).write_text(
        json.dumps(manifesto), encoding="utf-8")
    return pasta


def test_manifesto_com_traversal_nao_confere(tmp_path):
    pasta = _pasta_com_manifesto(tmp_path, {
        "urls_esperadas": ["u1", "u2"], "completo": True,
        "arquivos": [{"nome": "0001.jpg", "tamanho": 10},
                     {"nome": "../fora.jpg", "tamanho": 10}]})
    assert not manifesto_confere(pasta)


def test_manifesto_com_registro_duplicado_nao_confere(tmp_path):
    pasta = _pasta_com_manifesto(tmp_path, {
        "urls_esperadas": ["u1", "u2"], "completo": True,
        "arquivos": [{"nome": "0001.jpg", "tamanho": 10},
                     {"nome": "0001.jpg", "tamanho": 10}]})
    assert not manifesto_confere(pasta)


def test_manifesto_com_item_quebrado_nao_levanta(tmp_path):
    pasta = _pasta_com_manifesto(tmp_path, {
        "urls_esperadas": ["u1"], "completo": True, "arquivos": ["lixo"]})
    assert not manifesto_confere(pasta)


def test_gravar_manifesto_atomico_e_com_data(tmp_path):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    criar_pagina(pasta / "0001.jpg")
    manifesto = gravar_manifesto(pasta, ["u1"], ["0001.jpg"])
    assert manifesto["completo"] is True
    assert manifesto["atualizado_em"]
    # Nenhum temporário sobra na pasta do capítulo.
    assert sorted(p.name for p in pasta.iterdir()) == [
        "0001.jpg", MANIFEST_FILENAME]


# ----------------------------------------------------------------------
# Preferências e nomes que não derrubam o programa
# ----------------------------------------------------------------------
def test_preferencias_tipos_hostis_voltam_ao_padrao(tmp_path):
    caminho = tmp_path / "preferencias.json"
    caminho.write_text(json.dumps({
        "preset": ["Kindle"],          # era TypeError (não-hasheável)
        "autor": None, "pasta_saida": None,  # virava a palavra "None"
        "qualidade": True, "contraste": "alto",
    }), encoding="utf-8")
    prefs = carregar_preferencias(caminho)
    assert prefs["preset"] == PADROES["preset"]
    assert prefs["autor"] == "" and prefs["pasta_saida"] == PADROES["pasta_saida"]
    assert prefs["qualidade"] == PADROES["qualidade"]
    assert prefs["contraste"] == PADROES["contraste"]


def test_preferencias_com_bom_e_gigante(tmp_path):
    caminho = tmp_path / "preferencias.json"
    caminho.write_bytes(b"\xef\xbb\xbf" + json.dumps(
        {"formato": "cbz"}).encode("utf-8"))
    assert carregar_preferencias(caminho)["formato"] == "cbz"
    caminho.write_bytes(b" " * (2 * 1024 * 1024))
    assert carregar_preferencias(caminho) == PADROES


def test_sanitizar_remove_invisiveis_e_normaliza():
    assert sanitizar_nome("Serie\u202egnp\u200b teste") == "Serie gnp teste"
    # NFD (macOS) e NFC viram o mesmo nome.
    assert sanitizar_nome("Cafe\u0301") == sanitizar_nome("Café")
    assert sanitizar_nome("", padrao="///") == "Sem nome"


def test_nome_saida_recusa_numero_absurdo():
    with pytest.raises(ValueError):
        nome_saida_padronizado("Serie", capitulo=-1)
    with pytest.raises(ValueError):
        nome_saida_padronizado("Serie", capitulo=float("nan"))
    with pytest.raises(ValueError):
        nome_saida_padronizado("Serie", volume=float("inf"))


def test_abrir_pasta_de_arquivo_abre_a_pasta_dele(monkeypatch, tmp_path):
    chamadas = []
    monkeypatch.setattr(modulo_paths.sys, "platform", "linux")
    monkeypatch.setattr(
        modulo_paths.subprocess, "run",
        lambda args, check, timeout=None: chamadas.append(args))
    arquivo = tmp_path / "serie.cbz"
    arquivo.write_bytes(b"x")
    assert modulo_paths.abrir_pasta(arquivo)
    assert chamadas == [["xdg-open", str(tmp_path)]]


def test_get_config_path_nao_escapa_com_caminho():
    caminho = get_config_path("../../etc/passwd")
    assert Path(caminho).name == "passwd"
    assert ".." not in Path(caminho).parts


def test_logger_sem_handler_duplicado():
    logger = setup_logger("TesteRevisaoNucleo")
    quantidade = len(logger.handlers)
    assert setup_logger("TesteRevisaoNucleo") is logger
    assert len(logger.handlers) == quantidade
    assert logger.propagate is False


def test_main_importavel_sem_interface_grafica():
    import main
    assert callable(main.main)


# ----------------------------------------------------------------------
# Extração de páginas: contêiner-img, srcset, script com query
# ----------------------------------------------------------------------
def _item_extracao(url, seletor):
    return {"url": url, "rules": {"selectors": {
        "container_imagens": seletor, "nome_capitulo": "h1"}}}


def test_extrair_container_que_e_a_propria_img(monkeypatch):
    """Regressão: mangaorbit (img.lazyloaded) extraía zero páginas."""
    html = b"<html><body>" + b"".join(
        b'<img class="lazyloaded" src="https://cdn.exemplo.com/%d.jpg">' % i
        for i in range(1, 4)) + b"</body></html>"
    engine = _engine_com_html(monkeypatch, {"https://mangaorbit.com/cap/1": html})
    urls = engine._extrair_urls_imagens(
        _item_extracao("https://mangaorbit.com/cap/1", "img.lazyloaded"))
    assert urls == [f"https://cdn.exemplo.com/{i}.jpg" for i in range(1, 4)]


def test_extrair_srcset_escolhe_maior_e_ignora_data_uri(monkeypatch):
    html = (b'<div id="imgs">'
            b'<img src="data:image/gif;base64,R0lGOD" '
            b'srcset="https://cdn.exemplo.com/1-300.jpg 300w, '
            b'https://cdn.exemplo.com/1-1200.jpg 1200w">'
            b'<img data-src="https://cdn.exemplo.com/2.jpg"></div>')
    engine = _engine_com_html(monkeypatch, {"https://x.com/cap/1": html})
    urls = engine._extrair_urls_imagens(
        _item_extracao("https://x.com/cap/1", "div#imgs"))
    assert urls == ["https://cdn.exemplo.com/1-1200.jpg",
                    "https://cdn.exemplo.com/2.jpg"]


def test_extrair_script_com_query_e_sem_credencial(monkeypatch):
    html = (b'<script>var p=["https://cdn.exemplo.com/1.jpg?v=2",'
            b'"https://user:senha@cdn.exemplo.com/2.jpg",'
            b'"https://cdn.exemplo.com/3.jpg"];</script>')
    engine = _engine_com_html(monkeypatch, {"https://x.com/cap/1": html})
    urls = engine._extrair_urls_imagens(
        _item_extracao("https://x.com/cap/1", "div#imgs"))
    assert urls == ["https://cdn.exemplo.com/1.jpg?v=2",
                    "https://cdn.exemplo.com/3.jpg"]


# ----------------------------------------------------------------------
# Análise: número certo, pastas únicas, erro isolado
# ----------------------------------------------------------------------
def test_analise_numero_pastas_unicas_e_erro_isolado(monkeypatch):
    paginas = {
        "https://exemplo.com/a": b"<h1>Serie 2024 - Vol 2 Capitulo 5</h1>",
        "https://exemplo.com/b": b"<h1>Capitulo 5</h1>",
        "https://exemplo.com/c": b"<h1>Capitulo 10,5</h1>",
    }
    engine = _engine_com_html(monkeypatch, paginas)
    engine.sites = {"exemplo.com": {"selectors": {
        "container_imagens": "div#imgs", "nome_capitulo": "h1"}}}
    _info, capitulos, _msg = engine.analyze_links(list(paginas), "Serie")
    assert [(c["num"], c["folder"]) for c in capitulos] == [
        (5.0, "Cap_005"), (5.0, "Cap_005_2"), (10.5, "Cap_010.5")]

    def baixar_com_erro(url, limite, **_kw):
        if url.endswith("/b"):
            raise RuntimeError("site explodiu")
        return paginas[url]

    monkeypatch.setattr(engine, "_baixar_bytes", baixar_com_erro)
    _info, capitulos, mensagem = engine.analyze_links(list(paginas), "Serie")
    assert len(capitulos) == 2  # o erro de um não derruba os outros
    assert "1 link(s) com erro" in mensagem


# ----------------------------------------------------------------------
# Limpeza: webtoon e scan com 1px de diferença não são propaganda
# ----------------------------------------------------------------------
def _pagina_ruido(caminho, largura, altura):
    import os
    Image.frombytes("RGB", (largura, altura),
                    os.urandom(largura * altura * 3)).save(
        caminho, format="JPEG", quality=80)


def test_limpeza_nao_quarentena_webtoon(tmp_path):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    for indice, altura in enumerate([3000, 2500, 3200, 2800, 3000, 2600], 1):
        _pagina_ruido(pasta / f"{indice:04d}.jpg", 800, altura)
    engine = MangaEngine.__new__(MangaEngine)
    assert engine.clean_chapter_images(pasta) == []
    assert len(list(pasta.glob("*.jpg"))) == 6


def test_limpeza_altura_quase_igual_nao_e_suspeita(tmp_path):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    for indice in range(1, 7):
        _pagina_ruido(pasta / f"{indice:04d}.jpg", 600,
                      901 if indice == 1 else 900)
    engine = MangaEngine.__new__(MangaEngine)
    assert engine.clean_chapter_images(pasta) == []


def test_limpeza_primeira_pagina_muito_diferente_ainda_sai(tmp_path):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    _pagina_ruido(pasta / "0001.jpg", 1200, 300)  # banner paisagem
    for indice in range(2, 7):
        _pagina_ruido(pasta / f"{indice:04d}.jpg", 600, 900)
    engine = MangaEngine.__new__(MangaEngine)
    assert engine.clean_chapter_images(pasta) == ["0001.jpg"]
    assert (pasta / QUARENTENA_DIRNAME / "0001.jpg").is_file()


# ----------------------------------------------------------------------
# Download de página: retry inteligente, teto, cancelamento, .part
# ----------------------------------------------------------------------
def _engine_download(monkeypatch, respostas, tentativas=3):
    engine = _engine_teste()
    engine.tentativas = tentativas
    fila = list(respostas)
    chamadas = []

    def get_falso(url, **_kwargs):
        chamadas.append(url)
        resposta = fila.pop(0)
        resposta.raise_for_status()
        return resposta

    monkeypatch.setattr(engine, "_get", get_falso)
    return engine, chamadas


def test_download_404_nao_repete(monkeypatch, tmp_path):
    engine, chamadas = _engine_download(
        monkeypatch, [_RespostaFalsa(status=404)])
    destino = tmp_path / "0001.jpg"
    assert not engine._save_image_file("https://exemplo.com/x.jpg", destino)
    assert len(chamadas) == 1
    assert not destino.exists()
    assert not list(tmp_path.glob("*.part"))


def test_download_429_respeita_retry_after_e_recupera(monkeypatch, tmp_path):
    engine, chamadas = _engine_download(monkeypatch, [
        _RespostaFalsa(status=429, headers={"Retry-After": "0"}),
        _RespostaFalsa(_bytes_imagem()),
    ])
    destino = tmp_path / "0001.jpg"
    assert engine._save_image_file("https://exemplo.com/x.jpg", destino)
    assert len(chamadas) == 2
    assert validar_imagem_arquivo(destino)
    assert not list(tmp_path.glob("*.part"))


def test_download_acima_do_teto_falha_sem_deixar_arquivo(monkeypatch, tmp_path):
    engine, _chamadas = _engine_download(
        monkeypatch, [_RespostaFalsa(_bytes_imagem())], tentativas=1)
    engine.tamanho_max_pagina = 1024
    destino = tmp_path / "0001.jpg"
    assert not engine._save_image_file("https://exemplo.com/x.jpg", destino)
    assert not destino.exists()
    assert not list(tmp_path.glob("*.part"))


def test_download_truncado_nao_vira_pagina(monkeypatch, tmp_path):
    dados = _bytes_imagem()
    engine, _chamadas = _engine_download(
        monkeypatch, [_RespostaFalsa(dados[:len(dados) // 2])], tentativas=1)
    destino = tmp_path / "0001.jpg"
    assert not engine._save_image_file("https://exemplo.com/x.jpg", destino)
    assert not destino.exists()
    assert not list(tmp_path.glob("*.part"))


def test_cancelamento_interrompe_espera_do_retry(monkeypatch, tmp_path):
    engine, _chamadas = _engine_download(
        monkeypatch, [_RespostaFalsa(status=500)], tentativas=3)
    engine.espera_base = 30  # sem cancelamento, esperaria o teto de 20s
    evento = threading.Event()
    threading.Timer(0.2, evento.set).start()
    inicio = time.monotonic()
    assert not engine._save_image_file(
        "https://exemplo.com/x.jpg", tmp_path / "0001.jpg",
        cancel_event=evento)
    assert time.monotonic() - inicio < 5


def test_previa_devolve_imagem_destacada(monkeypatch):
    engine = _engine_teste()
    monkeypatch.setattr(engine, "_baixar_bytes",
                        lambda url, limite, **_kw: _bytes_imagem())
    imagem = engine.get_preview_image("https://exemplo.com/capa.jpg")
    assert imagem is not None and imagem.size == (600, 900)
    imagem.close()
    monkeypatch.setattr(engine, "_baixar_bytes",
                        lambda url, limite, **_kw: b"<html>erro</html>")
    assert engine.get_preview_image("https://exemplo.com/capa.jpg") is None


def test_fechar_sessoes_devolve_conexoes():
    engine = MangaEngine()
    sessao = engine._session()
    assert engine._session() is sessao  # mesma thread, mesma sessão
    engine.fechar_sessoes()
    assert not engine._sessoes


# ----------------------------------------------------------------------
# Retomada inteligente e progresso por página
# ----------------------------------------------------------------------
def test_retomada_manifesto_velho_remapeia_pela_url(monkeypatch, tmp_path):
    """Capítulo ganhou página no início: a já baixada muda de posição."""
    pasta = tmp_path / "Serie Teste" / "Cap_001"
    pasta.mkdir(parents=True)
    conteudo_antigo = _bytes_imagem()
    (pasta / "0001.jpg").write_bytes(conteudo_antigo)
    urls_antigas = ["https://exemplo.com/1.jpg", "https://exemplo.com/2.jpg"]
    gravar_manifesto(pasta, urls_antigas, ["0001.jpg"], completo=False)
    # Envelhece o manifesto para passar da janela de reconferência.
    manifesto = json.loads((pasta / MANIFEST_FILENAME).read_text("utf-8"))
    manifesto["atualizado_em"] = (
        datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    (pasta / MANIFEST_FILENAME).write_text(json.dumps(manifesto), "utf-8")

    engine = _engine_teste()
    urls_novas = ["https://exemplo.com/0.jpg"] + urls_antigas
    monkeypatch.setattr(engine, "_extrair_urls_imagens",
                        lambda item: urls_novas)
    baixadas = []

    def salvar(url, path, referer=None, **_kw):
        baixadas.append(url)
        Path(path).write_bytes(_bytes_imagem())
        return True

    monkeypatch.setattr(engine, "_save_image_file", salvar)
    status, progresso = [], []
    resumo = engine.download_queue(
        _item_fila(), str(tmp_path), "cbz",
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {},
        progresso_callback=lambda item, feitas, total:
            progresso.append((feitas, total)))

    assert sorted(baixadas) == ["https://exemplo.com/0.jpg",
                                "https://exemplo.com/2.jpg"]
    # A página antiga foi renomeada para a nova posição, sem rebaixar.
    assert (pasta / "0002.jpg").read_bytes() == conteudo_antigo
    assert resumo["completos"] == 1
    assert "Pronto (3 páginas)" in status
    assert progresso[-1] == (3, 3)


# ----------------------------------------------------------------------
# Fila e conversão local honestas
# ----------------------------------------------------------------------
def _fila_simples(monkeypatch, tmp_path, formato="cbz", itens=None):
    engine = _engine_teste()
    monkeypatch.setattr(engine, "_extrair_urls_imagens",
                        lambda item: ["https://exemplo.com/1.jpg"])
    monkeypatch.setattr(
        engine, "_save_image_file",
        lambda url, path, referer=None, **_kw:
            Path(path).write_bytes(_bytes_imagem()) or True)
    status = []
    resumo = engine.download_queue(
        itens if itens is not None else _item_fila(), str(tmp_path), formato,
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {})
    return resumo, status


def test_fila_formato_invalido_nao_e_arquivo_gerado(monkeypatch, tmp_path):
    resumo, status = _fila_simples(monkeypatch, tmp_path, formato="xyz")
    assert resumo["completos"] == 1        # o download em si foi pronto
    assert resumo["arquivos_gerados"] == 0
    assert resumo["conversoes_falhas"] == 1
    assert resumo["tempo_segundos"] >= 0


def test_fila_item_sem_url_e_ignorado_sem_derrubar(monkeypatch, tmp_path):
    itens = _item_fila() + [{"name": "Quebrado"}, "lixo"]
    resumo, _status = _fila_simples(monkeypatch, tmp_path, itens=itens)
    assert resumo["capitulos"] == 1
    assert resumo["ignorados"] == 2
    assert resumo["completos"] == 1
    assert resumo["arquivos_gerados"] == 1


def test_fila_mostra_estimativa_de_tempo(monkeypatch, tmp_path):
    itens = _item_fila() + [dict(_item_fila()[0], folder="Cap_002",
                                 num=2.0, gui_id=1,
                                 url="https://exemplo.com/cap/2")]
    _resumo, status = _fila_simples(monkeypatch, tmp_path, itens=itens)
    assert any("restam ~" in mensagem for mensagem in status)


def test_conversao_local_paginas_na_raiz(tmp_path):
    base = tmp_path / "Serie"
    base.mkdir()
    criar_pagina(base / "0001.jpg")
    status = []
    engine = _engine_teste()
    assert engine.convert_local_volumes(
        str(base), "cbz", lambda msg, prog: status.append(msg), {})
    assert status[-1] == "Pronto"
    assert list(base.glob("*.cbz"))


def test_conversao_local_falha_e_dita(tmp_path):
    base = tmp_path / "Serie"
    volume = base / "Vol 01"
    volume.mkdir(parents=True)
    criar_pagina(volume / "0001.jpg")
    status = []
    engine = _engine_teste()
    assert not engine.convert_local_volumes(
        str(base), "xyz", lambda msg, prog: status.append(msg), {})
    assert status[-1].startswith("Erro na conversão")
    assert not engine.convert_local_volumes(
        str(tmp_path / "nada"), "cbz", lambda msg, prog: status.append(msg), {})
    assert status[-1] == "Pasta não encontrada."


def test_limpar_cache_preserva_convertido_e_usuario(tmp_path):
    base = tmp_path / "Downloads"
    serie = base / "Serie"
    (serie / "Cap_001").mkdir(parents=True)
    (serie / "Cap_001" / "0001.jpg").write_bytes(b"x")
    (serie / "Serie - Cap 001.cbz").write_bytes(b"convertido")
    (serie / "anotacoes.txt").write_text("minhas", encoding="utf-8")
    (serie / "cover_preparada.jpg").write_bytes(b"capa")
    (serie / "0002.jpg.part").write_bytes(b"resto")
    fora = tmp_path / "fora"
    fora.mkdir()
    (fora / "importante.txt").write_text("não apagar", encoding="utf-8")
    try:
        (serie / "atalho").symlink_to(fora, target_is_directory=True)
    except OSError:
        pass  # sem permissão de symlink: o resto do teste continua válido

    engine = _engine_teste()
    removidos = engine.clear_cache(str(base), "Serie")
    assert removidos == 3  # pasta do capítulo + capa + .part
    assert (serie / "Serie - Cap 001.cbz").is_file()
    assert (serie / "anotacoes.txt").is_file()
    assert (fora / "importante.txt").is_file()
    assert not (serie / "Cap_001").exists()


def test_pagina_obsoleta_nao_entra_na_conversao(monkeypatch, tmp_path):
    """Capítulo encolheu: 0003.jpg esquecido vai p/ quarentena, não p/ CBZ."""
    pasta = tmp_path / "Serie Teste" / "Cap_001"
    pasta.mkdir(parents=True)
    (pasta / "0001.jpg").write_bytes(_bytes_imagem())
    (pasta / "0003.jpg").write_bytes(_bytes_imagem())  # obsoleta
    (pasta / "0002.jpg.part").write_bytes(b"resto")
    urls = ["https://exemplo.com/1.jpg", "https://exemplo.com/2.jpg"]
    gravar_manifesto(pasta, urls, ["0001.jpg"], completo=False)

    engine = _engine_teste()
    monkeypatch.setattr(
        engine, "_save_image_file",
        lambda url, path, referer=None, **_kw:
            Path(path).write_bytes(_bytes_imagem()) or True)
    resumo = engine.download_queue(
        _item_fila(), str(tmp_path), "cbz",
        lambda idx, msg, prog: None, "Serie Teste", {})
    assert resumo["completos"] == 1
    assert not (pasta / "0003.jpg").exists()
    assert (pasta / QUARENTENA_DIRNAME / "0003.jpg").is_file()
    assert not list(pasta.glob("*.part"))
