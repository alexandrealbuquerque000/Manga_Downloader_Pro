# Arquitetura

```
main.py                     ponto de entrada
sites.json                  seletores por site (chave = domínio)
src/
  ui/app_window.py          janela CustomTkinter (só apresentação)
  core/engine.py            análise de links, download conferido e fila
  core/config.py            constantes, presets e localização de arquivos
  core/paths.py             sanitização de nomes e caminhos seguros
  core/logger.py            logger do programa
  converters/manga_converter.py
                            processamento de imagem e EPUB/PDF/CBZ
tests/                      testes offline com imagens sintéticas
.github/workflows/          build do executável Windows + release
```

Regras de organização:

- A interface não baixa nem converte: ela chama o `MangaEngine` em thread
  separada e recebe progresso por callback.
- O conversor não acessa a rede: recebe pastas de imagens e opções.
- Nenhuma página é apagada de verdade; suspeitas vão para `_removidas/`.
- Cada capítulo guarda `_manifesto.json`; cache só é reaproveitado se o
  manifesto conferir arquivo por arquivo.
