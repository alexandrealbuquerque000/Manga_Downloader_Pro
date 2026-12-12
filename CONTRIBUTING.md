# Como contribuir / como o projeto é mantido

## Ambiente

```bash
uv sync --group dev   # instala dependências e ferramentas de teste/build
uv run python main.py # abre o programa
uv run pytest         # roda os testes offline
```

## Padrões

- Código completo, comentado e com docstrings em **português**.
- Interface limpa, compacta e funcional, sem botões redundantes.
- Toda alteração de comportamento vem com teste novo ou atualizado.
- Commits curtos e descritivos, em português, dizendo o que mudou e por quê.

## Versionamento e releases

1. Atualize a versão em `pyproject.toml` (SemVer: correção = PATCH,
   função nova compatível = MINOR, quebra de compatibilidade = MAJOR).
2. Registre a alteração no `CHANGELOG.md`, movendo o item de
   “Não publicado” para a nova versão com a data.
3. Rode `uv run pytest` e só publique com tudo verde.
4. Dispare **Actions > Build Windows > Run workflow**: o build testa,
   gera o executável e cria/atualiza a Release `vX.Y.Z` com o
   `Manga_Downloader_Pro-Windows.zip` anexado.
