"""Preferências do usuário, gravadas em JSON de forma atômica e segura.

Guarda apenas ajustes da interface (preset, formato, ajustes visuais, pasta
de saída e últimos metadados). Links colados e qualquer dado sensível nunca
são salvos. Arquivo ausente ou corrompido não quebra o programa: volta aos
padrões e registra o problema no log.
"""

import json
import os
import tempfile
from pathlib import Path

from src.core.config import DEFAULT_DOWNLOAD_DIR, DEVICE_PRESETS, get_root_dir
from src.core.logger import logger

# Nome do arquivo de preferências, ao lado do programa/executável.
PREFERENCES_FILENAME = "preferencias.json"

# Valores padrão: os mesmos da abertura original (preset Kindle).
PADROES = {
    "preset": "Kindle Paperwhite 11",
    "formato": "epub",
    "largura": "1236",
    "altura": "1648",
    "rtl": True,
    "autocrop": True,
    "grayscale": True,
    "contraste": 1.2,
    "qualidade": 85,
    "pagina_dupla": "Rotacionar",
    "resize": "Keep",
    "tipo_leitura": "Automático",
    "pasta_saida": DEFAULT_DOWNLOAD_DIR,
    "autor": "",
    "genero": "",
    "ano": "",
}

_FORMATOS = ("epub", "pdf", "cbz")
_PAGINA_DUPLA = ("Dividir", "Rotacionar", "Manter")
_RESIZE = ("Keep", "Stretch", "Zoom")
_TIPO_LEITURA = ("Automático", "Mangá", "Manhwa")


def caminho_preferencias():
    """Caminho do arquivo de preferências (ao lado do programa/.exe)."""
    return Path(get_root_dir()) / PREFERENCES_FILENAME


def _validar(bruto):
    """Filtra o JSON lido, aceitando só chaves e valores conhecidos e sãos."""
    prefs = dict(PADROES)
    if not isinstance(bruto, dict):
        return prefs
    if bruto.get("preset") in DEVICE_PRESETS:
        prefs["preset"] = bruto["preset"]
    if bruto.get("formato") in _FORMATOS:
        prefs["formato"] = bruto["formato"]
    if bruto.get("pagina_dupla") in _PAGINA_DUPLA:
        prefs["pagina_dupla"] = bruto["pagina_dupla"]
    if bruto.get("resize") in _RESIZE:
        prefs["resize"] = bruto["resize"]
    if bruto.get("tipo_leitura") in _TIPO_LEITURA:
        prefs["tipo_leitura"] = bruto["tipo_leitura"]
    for chave in ("rtl", "autocrop", "grayscale"):
        if isinstance(bruto.get(chave), bool):
            prefs[chave] = bruto[chave]
    for chave in ("largura", "altura"):
        valor = str(bruto.get(chave, "")).strip()
        if valor.isdigit() and 0 < int(valor) <= 10000:
            prefs[chave] = valor
    try:
        contraste = float(bruto.get("contraste", prefs["contraste"]))
        if 1.0 <= contraste <= 2.0:
            prefs["contraste"] = contraste
    except (TypeError, ValueError):
        pass
    try:
        qualidade = int(bruto.get("qualidade", prefs["qualidade"]))
        if 50 <= qualidade <= 100:
            prefs["qualidade"] = qualidade
    except (TypeError, ValueError):
        pass
    pasta = str(bruto.get("pasta_saida", "")).strip()
    if pasta:
        prefs["pasta_saida"] = pasta
    for chave in ("autor", "genero"):
        valor = str(bruto.get(chave, "")).strip()
        prefs[chave] = valor[:200]
    ano = str(bruto.get("ano", "")).strip()
    prefs["ano"] = ano if ano.isdigit() and len(ano) == 4 else ""
    return prefs


def carregar_preferencias(caminho=None):
    """Lê as preferências; qualquer problema devolve os padrões, sem quebrar."""
    caminho = Path(caminho) if caminho else caminho_preferencias()
    try:
        bruto = json.loads(caminho.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return dict(PADROES)
    except (OSError, json.JSONDecodeError) as erro:
        logger.warning("Preferências ilegíveis em %s (%s); usando padrões.",
                       caminho, erro)
        return dict(PADROES)
    return _validar(bruto)


def salvar_preferencias(preferencias, caminho=None):
    """Grava as preferências de forma atômica (temporário + substituição).

    Assim, fechar o programa ou cair a energia no meio da gravação nunca
    deixa um arquivo pela metade. Devolve True se gravou.
    """
    caminho = Path(caminho) if caminho else caminho_preferencias()
    dados = _validar(preferencias)
    try:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        fd, temporario = tempfile.mkstemp(
            dir=str(caminho.parent), prefix=".preferencias-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
                json.dump(dados, arquivo, ensure_ascii=False, indent=2)
                arquivo.write("\n")
            os.replace(temporario, caminho)  # troca atômica no mesmo disco
        except BaseException:
            try:
                os.unlink(temporario)
            except OSError:
                pass
            raise
        return True
    except OSError as erro:
        logger.warning("Não consegui salvar as preferências em %s: %s",
                       caminho, erro)
        return False
