"""Constantes do programa e presets de dispositivo."""

import os
import sys


def get_root_dir():
    """Pasta raiz do programa, funcionando também no executável (PyInstaller)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    # src/core/config.py -> sobe três níveis até a raiz do projeto.
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def get_config_path(config_filename="sites.json"):
    """Localiza o arquivo de configuração em qualquer forma de execução.

    Ordem de procura: ao lado do executável (permite editar o sites.json sem
    recompilar), dentro do pacote do PyInstaller (cópia embutida) e na raiz
    do projeto (execução pelo código-fonte). Só o nome do arquivo é usado:
    um caminho com pastas (``../outro.json``) nunca escapa dessas pastas.
    """
    config_filename = os.path.basename(str(config_filename)) or CONFIG_FILENAME
    candidatos = [os.path.join(get_root_dir(), config_filename)]
    pacote = getattr(sys, "_MEIPASS", None)
    if pacote:
        candidatos.append(os.path.join(pacote, config_filename))
    candidatos.append(os.path.join(os.path.dirname(get_root_dir()), config_filename))
    for candidato in candidatos:
        if os.path.exists(candidato):
            return candidato
    return candidatos[0]


# Janela e pastas padrão.
APP_TITLE = "Manga Downloader Pro"
APP_VERSION = "1.4.0"
APP_GEOMETRY = "1180x800"
APP_MIN_SIZE = (1020, 680)
DEFAULT_DOWNLOAD_DIR = "Downloads_Manga"
CONFIG_FILENAME = "sites.json"

# Nome do manifesto gravado em cada pasta de capítulo (controle de cache).
MANIFEST_FILENAME = "_manifesto.json"

# Pasta de quarentena das páginas suspeitas (nada é apagado de verdade).
QUARENTENA_DIRNAME = "_removidas"

# Acima desta proporção altura/largura a página é tratada como webtoon
# (tira longa) e fatiada na proporção da tela do aparelho.
WEBTOON_ASPECT_RATIO_THRESHOLD = 1.8

# Presets de dispositivo: formato, resolução, leitura RTL, auto-crop,
# modo de redimensionamento, tons de cinza, contraste, página dupla e qualidade.
DEVICE_PRESETS = {
    "Kindle Paperwhite 11": {
        "fmt": "epub", "w": "1236", "h": "1648", "rtl": True, "crop": True,
        "resize": "Keep", "gray": True, "contrast_val": 1.2,
        "dp_mode": "Rotacionar", "qual": 85,
    },
    "Galaxy Tab S10 Lite": {
        "fmt": "cbz", "w": "1320", "h": "2112", "rtl": False, "crop": False,
        "resize": "Keep", "gray": False, "contrast_val": 1.0,
        "dp_mode": "Manter", "qual": 100,
    },
    "Custom": {
        "fmt": "pdf", "w": "1200", "h": "1600", "rtl": False, "crop": False,
        "resize": "Keep", "gray": False, "contrast_val": 1.0,
        "dp_mode": "Manter", "qual": 100,
    },
}
