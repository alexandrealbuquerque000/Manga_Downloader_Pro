# Arquitetura

```
main.py                     ponto de entrada
sites.json                  seletores por site (chave = domínio)
src/
  ui/app_window.py          janela CustomTkinter (só apresentação)
  ui/theme.py               paleta, tipografia e cores de status
  core/engine.py            análise de links, download conferido e fila
  core/preferences.py       preferências persistentes (gravação atômica)
  core/config.py            constantes, presets e localização de arquivos
  core/paths.py             nomes/caminhos seguros e abrir pasta de saída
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
- Cancelamento é cooperativo (`threading.Event`): o motor para entre
  páginas/capítulos, grava manifesto parcial e nunca gera arquivo final
  de volume interrompido; retomar reaproveita as páginas já conferidas.
- Status de capítulo distingue remoção intencional de falta real: página
  em quarentena conta como removida (capítulo completo), `Incompleto` é só
  página que não baixou. O manifesto registra mantidas e removidas, então
  a retomada não rebaixa nem ressuscita página removida.
- Toda cor/fonte da interface vem de `src/ui/theme.py`; a janela não usa
  cores soltas, e o significado do status é mapeado num lugar só
  (`cores_status`).
