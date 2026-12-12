# Histórico de alterações

Todas as alterações relevantes deste projeto são registradas aqui, seguindo
[Versionamento Semântico](https://semver.org/lang/pt-BR/): `MAIOR.MENOR.CORREÇÃO`.
Cada versão publicada ganha uma **Release** no GitHub com o executável do
Windows anexado.

## [Não publicado]

## [1.0.0] - 2026-12-12

### Adicionado
- Projeto novo e separado, construído a partir da auditoria do MangaDl,
  mantendo todas as funções originais: presets Kindle Paperwhite 11,
  Galaxy Tab S10 Lite e Custom; EPUB, PDF e CBZ; auto-crop; página dupla
  (dividir/rotacionar/manter, RTL); fatiamento de webtoon; volumes e capas;
  conversão de pastas locais.
- Executável para Windows gerado pelo GitHub Actions (PyInstaller), com
  `sites.json` editável ao lado do `.exe` e cópia embutida de reserva.
- Metadados `ComicInfo.xml` completos (série, volume, número, idioma,
  preto-e-branco) e nomes de saída padronizados.
- Suíte de testes offline (32 testes) e estrutura profissional do
  repositório: changelog, guia de contribuição e modelos de issue/PR.

### Corrigido
- Download com conferência de cada página: validação de imagem, retry com
  backoff e capítulo reportado como completo ou incompleto.
- Limpeza de páginas sem exclusão destrutiva (quarentena `_removidas/`).
- Cache com manifesto por capítulo, sem reaproveitar capítulo incompleto.
- Nomes e caminhos seguros para Windows, escape XML no EPUB e
  normalização das chaves do `sites.json`.

### Alterado
- Python 3.13 com `uv`, dependências fixadas em `uv.lock` e auto-crop
  vetorizado com Pillow.
