"""Ajudantes compartilhados dos testes: imagens sintéticas, sem rede."""

import pytest
from PIL import Image, ImageDraw


def criar_pagina(caminho, largura=600, altura=900, cor_fundo="white"):
    """Cria uma página sintética com conteúdo escuro no centro."""
    img = Image.new("RGB", (largura, altura), cor_fundo)
    desenho = ImageDraw.Draw(img)
    desenho.rectangle(
        [largura * 0.2, altura * 0.2, largura * 0.8, altura * 0.8], fill="black")
    img.save(caminho, format="JPEG", quality=90)
    return caminho


@pytest.fixture()
def pasta_capitulo(tmp_path):
    """Pasta de capítulo com 3 páginas sintéticas válidas."""
    pasta = tmp_path / "Cap_001"
    pasta.mkdir()
    for indice in range(1, 4):
        criar_pagina(pasta / f"{indice:04d}.jpg")
    return pasta


@pytest.fixture()
def opcoes_kindle():
    """Opções equivalentes ao preset Kindle Paperwhite 11."""
    return {
        "rtl": True, "autocrop": True, "grayscale": True, "contrast": True,
        "contrast_factor": 1.2, "width": 1236, "height": 1648,
        "double_page_mode": "Rotacionar", "quality": 85, "resize_mode": "Keep",
    }
