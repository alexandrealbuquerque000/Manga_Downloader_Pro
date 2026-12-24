"""Logger único do programa, só no console (não cria arquivos de log)."""

import logging


def setup_logger(name="MangaDownloaderPro"):
    """Configura e devolve o logger, sem duplicar handlers em reimportações.

    Se outro código já tiver posto um handler neste logger, ele é
    respeitado (não empilhamos outro), mas nível e propagação são sempre
    garantidos — sem isso, mensagens somem ou aparecem duplicadas pelo
    logger raiz conforme a ordem de importação.
    """
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    # Evita duplicar mensagens pelo logger raiz.
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter("[%(levelname)s]: %(message)s"))
        logger.addHandler(handler)
    return logger


logger = setup_logger()
