"""Sanitização de nomes de arquivo/pasta e proteção contra path traversal.

Título do mangá, nome do volume e nome do capítulo vêm do usuário ou do
site; nenhum deles pode quebrar no Windows (caracteres inválidos, nomes
reservados) nem apontar para fora da pasta de destino (``..``, separadores).
Toda criação/remoção de caminho do programa passa por este módulo.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

# Caracteres proibidos em nomes de arquivo no Windows, mais os separadores.
_CARACTERES_INVALIDOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# Nomes reservados do Windows (valem com ou sem extensão).
_NOMES_RESERVADOS = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# Limite prático para um componente de caminho (o Windows aceita 255).
_TAMANHO_MAXIMO = 120


def sanitizar_nome(nome, padrao="Sem nome"):
    """Devolve um nome seguro para arquivo/pasta, em qualquer sistema.

    Remove caracteres inválidos e separadores, colapsa espaços, corta
    pontos/espaços das pontas (o Windows os ignora e isso gera colisão),
    protege nomes reservados e limita o tamanho. Se nada sobrar, usa
    ``padrao``.
    """
    texto = _CARACTERES_INVALIDOS.sub(" ", str(nome or ""))
    texto = re.sub(r"\s+", " ", texto).strip(" .")
    if not texto:
        texto = padrao
    if texto.split(".")[0].upper() in _NOMES_RESERVADOS:
        texto = f"{texto}_"
    if len(texto) > _TAMANHO_MAXIMO:
        texto = texto[:_TAMANHO_MAXIMO].rstrip(" .") or padrao
    return texto


def caminho_seguro(base, *partes):
    """Monta ``base/partes...`` sanitizando cada parte e conferindo o destino.

    Levanta ``ValueError`` se, mesmo após a sanitização, o caminho final
    escapar da pasta ``base`` — defesa em profundidade contra traversal,
    importante sobretudo antes de apagar pastas recursivamente.
    """
    base_resolvida = Path(base).resolve()
    destino = base_resolvida
    for parte in partes:
        destino = destino / sanitizar_nome(parte)
    destino = destino.resolve()
    if destino != base_resolvida and base_resolvida not in destino.parents:
        raise ValueError(f"Caminho fora da pasta base: {destino}")
    return destino


def nome_saida_padronizado(serie, volume=None, capitulo=None):
    """Nome de saída no padrão ``Serie - Vol 01 Cap 001`` (sem extensão).

    Padronizar o nome ajuda o Jellyfin/Kavita/Komga a agrupar a biblioteca
    mesmo quando os metadados internos faltam. Volume/capítulo só entram
    quando conhecidos.
    """
    partes = [sanitizar_nome(serie)]
    if volume is not None:
        partes.append(f"Vol {int(volume):02d}")
    if capitulo is not None:
        numero = float(capitulo)
        texto = f"{numero:03.0f}" if numero == int(numero) else f"{numero:06.2f}".rstrip("0")
        partes.append(f"Cap {texto}")
    return " - ".join(partes)


def abrir_pasta(caminho):
    """Abre a pasta no gerenciador de arquivos do sistema, sem usar shell.

    Windows usa ``os.startfile``; macOS, ``open``; Linux, ``xdg-open`` —
    sempre com a lista de argumentos separada, então um caminho com
    espaços ou caracteres especiais nunca vira comando. A pasta é criada
    se ainda não existir. Devolve True se conseguiu abrir.
    """
    pasta = Path(caminho).expanduser()
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(str(pasta))  # mecanismo padrão do Windows
        elif sys.platform == "darwin":
            subprocess.run(["open", str(pasta)], check=True)
        else:
            subprocess.run(["xdg-open", str(pasta)], check=True)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
