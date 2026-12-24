"""Sanitização de nomes de arquivo/pasta e proteção contra path traversal.

Título do mangá, nome do volume e nome do capítulo vêm do usuário ou do
site; nenhum deles pode quebrar no Windows (caracteres inválidos, nomes
reservados) nem apontar para fora da pasta de destino (``..``, separadores).
Toda criação/remoção de caminho do programa passa por este módulo.
"""

import math
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

# Caracteres proibidos em nomes de arquivo no Windows, mais os separadores
# e os invisíveis de controle de direção/largura zero (U+200B–U+200F,
# U+202A–U+202E, U+2060, U+FEFF): eles não aparecem na tela, mas geram
# nomes que parecem iguais e não são (colisão/confusão na biblioteca).
_CARACTERES_INVALIDOS = re.compile(
    r'[<>:"/\\|?*\x00-\x1f\u200b-\u200f\u202a-\u202e\u2060\ufeff]')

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

    Normaliza o Unicode (NFC, para o mesmo título não virar duas pastas
    conforme a origem), remove caracteres inválidos/invisíveis e
    separadores, colapsa espaços, corta pontos/espaços das pontas (o
    Windows os ignora e isso gera colisão), protege nomes reservados e
    limita o tamanho. Se nada sobrar, usa ``padrao`` (também sanitizado).
    """
    texto = unicodedata.normalize("NFC", str(nome or ""))
    texto = _CARACTERES_INVALIDOS.sub(" ", texto)
    texto = re.sub(r"\s+", " ", texto).strip(" .")
    if not texto:
        # O padrão também passa pela sanitização: quem chama não precisa
        # garantir que ele já é seguro.
        texto = re.sub(r"\s+", " ",
                       _CARACTERES_INVALIDOS.sub(" ", str(padrao or ""))).strip(" .")
        if not texto:
            texto = "Sem nome"
    if texto.split(".")[0].strip().upper() in _NOMES_RESERVADOS:
        texto = f"{texto}_"
    if len(texto) > _TAMANHO_MAXIMO:
        texto = texto[:_TAMANHO_MAXIMO].rstrip(" .") or "Sem nome"
    return texto


def caminho_seguro(base, *partes):
    """Monta ``base/partes...`` sanitizando cada parte e conferindo o destino.

    Levanta ``ValueError`` se, mesmo após a sanitização, o caminho final
    escapar da pasta ``base`` — defesa em profundidade contra traversal
    (inclusive via link simbólico apontando para fora), importante
    sobretudo antes de apagar pastas recursivamente.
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
    quando conhecidos; número negativo, NaN ou infinito é erro de quem
    chama e levanta ``ValueError`` em vez de gerar nome absurdo
    (``Cap -01``) ou quebrar com exceção obscura de conversão.
    """
    partes = [sanitizar_nome(serie)]
    if volume is not None:
        numero_volume = float(volume)
        if not math.isfinite(numero_volume) or numero_volume < 0:
            raise ValueError(f"Volume inválido: {volume!r}")
        partes.append(f"Vol {int(numero_volume):02d}")
    if capitulo is not None:
        numero = float(capitulo)
        if not math.isfinite(numero) or numero < 0:
            raise ValueError(f"Capítulo inválido: {capitulo!r}")
        texto = f"{numero:03.0f}" if numero == int(numero) else f"{numero:06.2f}".rstrip("0")
        partes.append(f"Cap {texto}")
    return " - ".join(partes)


def abrir_pasta(caminho):
    """Abre a pasta no gerenciador de arquivos do sistema, sem usar shell.

    Windows usa ``os.startfile``; macOS, ``open``; Linux, ``xdg-open`` —
    sempre com a lista de argumentos separada, então um caminho com
    espaços ou caracteres especiais nunca vira comando. A pasta é criada
    se ainda não existir; se o caminho for um arquivo, abre a pasta dele.
    O comando externo tem tempo limite para nunca travar a interface.
    Devolve True se conseguiu abrir.
    """
    pasta = Path(caminho).expanduser()
    try:
        if pasta.is_file():
            pasta = pasta.parent
        pasta.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(str(pasta))  # mecanismo padrão do Windows
        elif sys.platform == "darwin":
            subprocess.run(["open", str(pasta)], check=True, timeout=10)
        else:
            subprocess.run(["xdg-open", str(pasta)], check=True, timeout=10)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
