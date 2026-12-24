"""Ponto de entrada do Manga_Downloader_Pro: abre a janela principal.

A importação da interface fica dentro de ``main()`` para importar este
módulo (testes, ferramentas) não exigir biblioteca gráfica instalada.
"""


def main():
    """Abre a janela principal e roda até o usuário fechar."""
    from src.ui.app_window import MangaApp

    app = MangaApp()
    try:
        app.mainloop()
    except KeyboardInterrupt:
        # Ctrl+C no terminal fecha sem despejar traceback na tela.
        pass


if __name__ == "__main__":
    main()
