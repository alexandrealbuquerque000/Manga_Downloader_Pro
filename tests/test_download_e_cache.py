"""Validação de imagem, manifesto/cache, quarentena e download conferido.

Tudo offline: as respostas HTTP são simuladas com objetos falsos e as
imagens são sintéticas.
"""

import json
from io import BytesIO
from pathlib import Path

import requests
from PIL import Image

from src.core.config import MANIFEST_FILENAME, QUARENTENA_DIRNAME
from src.core.engine import (
    MangaEngine,
    gravar_manifesto,
    manifesto_confere,
    validar_imagem_bytes,
)
from tests.conftest import criar_pagina


def _bytes_imagem():
    # Ruído aleatório: JPEG grande o bastante para não cair na quarentena
    # de arquivos minúsculos da limpeza de páginas.
    import os
    buffer = BytesIO()
    Image.frombytes("RGB", (600, 900), os.urandom(600 * 900 * 3)).save(
        buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def test_validar_imagem_bytes():
    assert validar_imagem_bytes(_bytes_imagem())
    assert not validar_imagem_bytes(b"<html><body>404</body></html>")
    assert not validar_imagem_bytes(b"")


def test_manifesto_completo_confere_e_incompleto_nao(tmp_path):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    criar_pagina(pasta / "0001.jpg")
    criar_pagina(pasta / "0002.jpg")

    # Completo: 2 esperadas, 2 arquivos presentes com tamanho certo.
    gravar_manifesto(pasta, ["u1", "u2"], ["0001.jpg", "0002.jpg"])
    assert manifesto_confere(pasta)

    # Arquivo adulterado depois: tamanho não bate, cache não confere.
    (pasta / "0002.jpg").write_bytes(b"x")
    assert not manifesto_confere(pasta)

    # Incompleto: esperava 3, baixou 2.
    gravar_manifesto(pasta, ["u1", "u2", "u3"], ["0001.jpg"])
    assert not manifesto_confere(pasta)

    # Sem manifesto: pasta antiga com arquivos não é reaproveitada.
    (pasta / MANIFEST_FILENAME).unlink()
    assert not manifesto_confere(pasta)


class _RespostaFalsa:
    """Resposta HTTP mínima para simular sucesso/erro sem rede.

    Imita a parte da resposta do requests que o motor usa: fluxo de
    pedaços (iter_content), cabeçalhos, contexto e fechamento.
    """

    def __init__(self, conteudo=b"", status=200, headers=None):
        self.content = conteudo
        self.status_code = status
        self.headers = headers or {}
        self.fechada = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def iter_content(self, chunk_size=8192):
        for inicio in range(0, len(self.content), chunk_size):
            yield self.content[inicio:inicio + chunk_size]

    def close(self):
        self.fechada = True

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False


def _engine_com_respostas(monkeypatch, tmp_path, respostas):
    """Engine cujo _get devolve as respostas da fila, na ordem."""
    engine = MangaEngine.__new__(MangaEngine)
    engine.tentativas = 2
    engine.espera_base = 0  # sem espera real no teste
    fila = list(respostas)

    def get_falso(url, **_kwargs):
        resposta = fila.pop(0)
        resposta.raise_for_status()
        return resposta

    monkeypatch.setattr(engine, "_get", get_falso)
    return engine


def test_download_rejeita_html_e_aceita_imagem(monkeypatch, tmp_path):
    engine = _engine_com_respostas(monkeypatch, tmp_path, [
        _RespostaFalsa(b"<html>erro</html>"),   # tentativa 1: HTML, rejeita
        _RespostaFalsa(_bytes_imagem()),        # tentativa 2: imagem válida
    ])
    destino = tmp_path / "0001.jpg"
    assert engine._save_image_file("https://exemplo.com/1.jpg", str(destino))
    assert validar_imagem_bytes(destino.read_bytes())


def test_download_falha_apos_tentativas(monkeypatch, tmp_path):
    engine = _engine_com_respostas(monkeypatch, tmp_path, [
        _RespostaFalsa(status=500), _RespostaFalsa(status=500),
    ])
    destino = tmp_path / "0001.jpg"
    assert not engine._save_image_file("https://exemplo.com/1.jpg", str(destino))
    assert not destino.exists()


def test_limpeza_move_para_quarentena_sem_apagar(tmp_path):
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    for indice in range(1, 7):
        criar_pagina(pasta / f"{indice:04d}.jpg")
    (pasta / "0000.jpg").write_bytes(b"banner")  # arquivo minúsculo suspeito

    engine = MangaEngine.__new__(MangaEngine)
    movidas = engine.clean_chapter_images(pasta)

    assert "0000.jpg" in movidas
    assert not (pasta / "0000.jpg").exists()
    # Nada foi apagado: o arquivo continua recuperável na quarentena.
    assert (pasta / QUARENTENA_DIRNAME / "0000.jpg").is_file()


def test_fila_reporta_capitulo_incompleto(monkeypatch, tmp_path):
    """Capítulo com página faltando é 'Incompleto (ok/total)', nunca 'Pronto'."""
    engine = MangaEngine.__new__(MangaEngine)
    engine.tentativas = 1
    engine.espera_base = 0

    urls = ["https://exemplo.com/1.jpg", "https://exemplo.com/2.jpg"]
    monkeypatch.setattr(engine, "_extrair_urls_imagens", lambda item: urls)
    monkeypatch.setattr(
        engine, "_save_image_file",
        lambda url, path, referer=None, **_kw: (
            Path(path).write_bytes(_bytes_imagem()) or True)
        if url.endswith("1.jpg") else False)

    status = []
    fila = [{
        "name": "Capítulo 1", "folder": "Cap_001", "num": 1.0,
        "url": "https://exemplo.com/cap/1", "gui_id": 0,
        "vol": None, "cover": None, "rules": {"selectors": {}},
    }]
    resumo = engine.download_queue(
        fila, str(tmp_path), "cbz",
        lambda idx, msg, prog: status.append(msg), "Serie Teste", {})

    assert resumo["capitulos"] == 1
    assert resumo["completos"] == 0
    assert resumo["incompletos"] == 1
    assert resumo["cancelados"] == 0
    assert resumo["paginas_removidas"] == 0
    assert resumo["arquivos_gerados"] == 1  # converteu o que tinha
    assert resumo["conversoes_falhas"] == 0
    assert "Incompleto (1/2)" in status
    manifesto = json.loads(
        (tmp_path / "Serie Teste" / "Cap_001" / MANIFEST_FILENAME)
        .read_text(encoding="utf-8"))
    assert manifesto["completo"] is False
