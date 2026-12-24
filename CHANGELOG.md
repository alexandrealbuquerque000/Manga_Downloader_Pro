# Histórico de alterações

Todas as alterações relevantes deste projeto são registradas aqui, seguindo
[Versionamento Semântico](https://semver.org/lang/pt-BR/): `MAIOR.MENOR.CORREÇÃO`.
Cada versão publicada ganha uma **Release** no GitHub com o executável do
Windows anexado.

## [Não publicado]

## [1.4.0] - 2026-12-24

### Corrigido
- **PDF manhwa uniforme e sem gaps no iPad:** o livro inteiro vira uma
  tira contínua de largura canônica única, fatiada em páginas iguais
  (diferença ≤1px, soma exata, sem sobra curta), proporção da tela do
  aparelho, imagem preenchendo 100% da página e rolagem contínua
  (/OneColumn). JPEG embutido sem re-encodar. CBZ/EPUB no mesmo
  pipeline, com ComicInfo e viewport uniformes.
- Extração de páginas (mangaorbit, srcset, lazy-load), limpeza que
  perdia tiras webtoon, imagem truncada aceita como pronta, manifesto
  adulterado, conversão falha reportada como pronta e página obsoleta
  no arquivo final.
- Validação de sites.json, preferências, links e número de capítulo;
  download em fluxo com teto de memória e retry só no que pode melhorar.

### Adicionado
- Estimativa de tempo restante, progresso por página e retomada que
  remapeia páginas pela URL quando o site muda.
- Interface refinada: cabeçalho com estado, progresso animado,
  capítulos com contador, foco/hover e layout responsivo.

### Testes
- Suíte ampliada para 131 testes, incluindo regressão do PDF manhwa
  uniforme/sem gap.

## [1.3.0] - 2026-12-12

### Corrigido
- **Manhwa/webtoon não é mais cortado nem esmagado.** Antes o resize
  para a tela acontecia antes do fatiamento: uma tira longa (ex.:
  800×10000) virava uma imagem estreita e de baixa resolução, e os
  modos Zoom/Stretch cortavam ou distorciam. Agora a leitura vertical
  preserva a largura original (sem ampliar; só reduz se passar da
  largura do aparelho), ignora auto-crop/página dupla/resize e fatia a
  altura em partes legíveis cuja soma reproduz a imagem inteira, na
  ordem — em PDF (páginas de proporção exata), CBZ e EPUB (leitura
  esquerda→direita). Qualidade mínima de 90 no manhwa.

### Adicionado
- **Tipo de leitura Automático/Mangá/Manhwa** na interface (salvo nas
  preferências): o automático detecta manhwa/webtoon pela proporção
  das páginas do capítulo inteiro.

### Alterado
- **Nova identidade visual:** paleta ameixa profunda/coral/menta,
  cabeçalho e selo maiores, seletor de tipo de leitura em destaque e
  cantos/espaçamentos mais generosos, sem remover nenhuma função.

## [1.2.0] - 2026-12-12

### Corrigido
- **Página removida na limpeza não é mais "incompleto".** Quando a
  limpeza manda uma página para a quarentena `_removidas/` de propósito
  (banner, propaganda, ícone), o capítulo termina como
  `Pronto (11 páginas • 1 removida)` e conta como completo. `Incompleto`
  agora significa só falta real: página que não baixou ou não era imagem
  válida. O resumo final ganhou a contagem de páginas removidas na
  limpeza, separada dos incompletos.
- O manifesto do capítulo passou a registrar as páginas removidas: o
  cache reconhece capítulo completo mesmo com quarentena, e a retomada
  não rebaixa nem ressuscita página removida. Manifestos antigos são
  migrados a partir da quarentena já existente no disco.

### Alterado
- **Interface redesenhada de verdade:** tema visual próprio
  (`src/ui/theme.py`) com paleta azul-marinho/violeta/ciano, cabeçalho
  com nome do app e versão, cartões de seção com cantos arredondados,
  tipografia hierárquica, botões com hierarquia clara (primário,
  secundário e perigo), lista de capítulos em linhas-cartão com status
  em pílula colorida por significado (pronto verde, incompleto âmbar,
  cancelado cinza, baixando azul) e rodapé com resumo, barra de
  progresso e ações principais. Nenhuma função foi removida ou mudou de
  comportamento.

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
