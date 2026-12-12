# Histórico de alterações

Todas as alterações relevantes deste projeto são registradas aqui, seguindo
[Versionamento Semântico](https://semver.org/lang/pt-BR/): `MAIOR.MENOR.CORREÇÃO`.
Cada versão publicada ganha uma **Release** no GitHub com o executável do
Windows anexado.

## [Não publicado]

## [1.1.0] - 2026-12-12

### Adicionado
- Preferências persistentes: preset, formato, ajustes visuais, pasta de
  saída e últimos metadados são restaurados ao abrir o programa (gravação
  atômica, arquivo corrompido volta aos padrões, links nunca são salvos).
- Botão **Cancelar** durante download e conversão local, com parada segura
  entre páginas/capítulos e retomada pelo manifesto sem rebaixar o que já
  foi baixado.
- Escolha da pasta de saída pela interface e botão **Abrir pasta de saída**
  (Windows, macOS e Linux, sem shell).
- Metadados opcionais na barra lateral — autor, gênero e ano — gravados no
  `ComicInfo.xml` do CBZ, no PDF e no EPUB; campo vazio não gera metadado.
- README profissional com badges e link de download, licença MIT,
  `SECURITY.md`, Dependabot semanal e checksum SHA256 do pacote na release.

### Melhorado
- Processamento de imagens do conversor em paralelo (máximo de 4
  trabalhadores), preservando exatamente a ordem das páginas.
- Validação de links antes da análise, com aviso de quantas linhas foram
  ignoradas.

### Segurança
- Links com credenciais embutidas na URL (`usuario:senha@`) são rejeitados
  antes de qualquer requisição, para a senha não vazar para logs/manifesto.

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
