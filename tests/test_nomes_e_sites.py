"""Sanitização de nomes/caminhos e normalização do sites.json."""

import json

import pytest

from src.core.engine import carregar_sites, extrair_numero_volume, normalizar_dominio
from src.core.paths import caminho_seguro, nome_saida_padronizado, sanitizar_nome


@pytest.mark.parametrize("entrada,esperado", [
    ("Serie: Teste?", "Serie Teste"),
    ('A/B\\C*D"E<F>G|H', "A B C D E F G H"),
    ("  nome com espaços  ", "nome com espaços"),
    ("nome...", "nome"),
    ("CON", "CON_"),
    ("aux.txt", "aux.txt_"),
    ("", "Sem nome"),
    ("///", "Sem nome"),
])
def test_sanitizar_nome(entrada, esperado):
    assert sanitizar_nome(entrada) == esperado


def test_caminho_seguro_nao_escapa_da_base(tmp_path):
    destino = caminho_seguro(tmp_path, "..", "..", "etc", "Serie: X")
    assert tmp_path.resolve() in destino.parents
    assert ".." not in destino.parts


def test_nome_saida_padronizado():
    assert nome_saida_padronizado("Serie", volume=1) == "Serie - Vol 01"
    assert nome_saida_padronizado("Serie", capitulo=1) == "Serie - Cap 001"
    assert nome_saida_padronizado("Serie", volume=2, capitulo=10.5) == \
        "Serie - Vol 02 - Cap 010.5"


@pytest.mark.parametrize("chave", [
    "mangaorbit.com", "www.mangaorbit.com",
    "https://www.mangaorbit.com", "https://mangaorbit.com/cap/1",
])
def test_normalizar_dominio(chave):
    assert normalizar_dominio(chave) == "mangaorbit.com"


def test_carregar_sites_normaliza_chaves(tmp_path):
    arquivo = tmp_path / "sites.json"
    arquivo.write_text(json.dumps({
        "https://www.mangaorbit.com": {
            "selectors": {"container_imagens": "img.lazyloaded",
                          "nome_capitulo": "span.manga-chapter-number"}},
        "mangalivre.blog": {
            "selectors": {"container_imagens": "div.reading-content",
                          "nome_capitulo": "h1.entry-title"}},
        "entrada-invalida": {"sem": "seletores"},
    }), encoding="utf-8")
    sites = carregar_sites(arquivo)
    assert set(sites) == {"mangaorbit.com", "mangalivre.blog"}
    assert sites["mangaorbit.com"]["selectors"]["container_imagens"] == "img.lazyloaded"


@pytest.mark.parametrize("texto,esperado", [
    ("Vol 01", 1), ("Volume 3", 3), ("v2", 2), ("Especial", None), ("", None),
])
def test_extrair_numero_volume(texto, esperado):
    assert extrair_numero_volume(texto) == esperado
