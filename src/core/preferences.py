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

# Teto de leitura: preferências legítimas têm poucos KB. Arquivo gigante
# é corrupção/engano e não deve ser carregado inteiro para a memória.
_TAMANHO_MAXIMO_BYTES = 1024 * 1024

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


def _texto(valor):
    """Texto limpo de um valor do JSON; não-texto (None, lista...) vira ''.

    Sem isso, ``null`` no arquivo virava a palavra "None" — inclusive como
    pasta de saída, criando uma pasta chamada None.
    """
    if not isinstance(valor, str):
        return ""
    # Remove caracteres de controle (quebra de linha num caminho só gera
    # pasta estranha) e apara as pontas.
    return "".join(c for c in valor if c >= " " and c != "\x7f").strip()


def _numero(valor):
    """Número de verdade do JSON; bool não conta (True não é 1 aqui)."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float, str)):
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _validar(bruto):
    """Filtra o JSON lido, aceitando só chaves e valores conhecidos e sãos.

    Qualquer tipo inesperado (lista onde devia haver texto, null, número
    fora da faixa) cai para o padrão daquela chave — nunca levanta exceção,
    porque arquivo de preferências editado à mão não pode impedir o
    programa de abrir.
    """
    prefs = dict(PADROES)
    if not isinstance(bruto, dict):
        return prefs
    # isinstance antes do "in": lista/dicionário não são hasheáveis e
    # ``["x"] in DEVICE_PRESETS`` levantaria TypeError.
    preset = bruto.get("preset")
    if isinstance(preset, str) and preset in DEVICE_PRESETS:
        prefs["preset"] = preset
    for chave, opcoes in (("formato", _FORMATOS),
                          ("pagina_dupla", _PAGINA_DUPLA),
                          ("resize", _RESIZE),
                          ("tipo_leitura", _TIPO_LEITURA)):
        if bruto.get(chave) in opcoes:
            prefs[chave] = bruto[chave]
    for chave in ("rtl", "autocrop", "grayscale"):
        if isinstance(bruto.get(chave), bool):
            prefs[chave] = bruto[chave]
    for chave in ("largura", "altura"):
        valor = _texto(bruto.get(chave)) or (
            str(bruto[chave]) if isinstance(bruto.get(chave), int)
            and not isinstance(bruto.get(chave), bool) else "")
        if valor.isdigit() and 0 < int(valor) <= 10000:
            prefs[chave] = valor
    contraste = _numero(bruto.get("contraste"))
    if contraste is not None and 1.0 <= contraste <= 2.0:
        prefs["contraste"] = contraste
    qualidade = _numero(bruto.get("qualidade"))
    if qualidade is not None and 50 <= qualidade <= 100:
        prefs["qualidade"] = int(qualidade)
    pasta = _texto(bruto.get("pasta_saida"))
    if pasta:
        prefs["pasta_saida"] = pasta[:1000]
    for chave in ("autor", "genero"):
        prefs[chave] = _texto(bruto.get(chave))[:200]
    ano_bruto = bruto.get("ano")
    ano = _texto(ano_bruto) or (
        str(ano_bruto) if isinstance(ano_bruto, int)
        and not isinstance(ano_bruto, bool) else "")
    prefs["ano"] = ano if ano.isdigit() and len(ano) == 4 else ""
    return prefs


def carregar_preferencias(caminho=None):
    """Lê as preferências; qualquer problema devolve os padrões, sem quebrar."""
    caminho = Path(caminho) if caminho else caminho_preferencias()
    try:
        if caminho.stat().st_size > _TAMANHO_MAXIMO_BYTES:
            logger.warning("Preferências grandes demais em %s; usando padrões.",
                           caminho)
            return dict(PADROES)
        # utf-8-sig aceita arquivo salvo com BOM (Bloco de Notas) sem erro.
        bruto = json.loads(caminho.read_text(encoding="utf-8-sig"))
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
    deixa um arquivo pela metade. O ``fsync`` antes da troca garante que o
    conteúdo já está no disco quando o arquivo novo assume o lugar.
    Devolve True se gravou.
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
                arquivo.flush()
                os.fsync(arquivo.fileno())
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
