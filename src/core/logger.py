"""Logger único do programa, só no console (não cria arquivos de log)."""

import logging


def setup_logger(name="MangaDownloaderPro"):
    """Configura e devolve o logger, sem duplicar handlers em reimportações."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler()
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("[%(levelname)s]: %(message)s"))
    logger.addHandler(handler)
    # Evita duplicar mensagens pelo logger raiz.
    logger.propagate = False
    return logger


logger = setup_logger()
