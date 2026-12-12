# 📚 Manga Downloader Pro

Aplicativo desktop em **Python 3.13 + CustomTkinter** para baixar capítulos de
mangá e convertê-los para **EPUB, PDF e CBZ**, com presets para e-readers
(Kindle Paperwhite 11) e tablets (Galaxy Tab S10 Lite).

Projeto novo e separado, construído a partir da auditoria do MangaDl: mantém
todas as funções originais e corrige os pontos críticos encontrados —
download com conferência de cada página, validação de imagem, retry com
backoff, quarentena em vez de exclusão de páginas, manifesto de capítulo
para o cache não aceitar capítulo incompleto, nomes de arquivo seguros e
metadados `ComicInfo.xml` mais completos para Jellyfin/Kavita/Komga.

## ✨ Funções

- **Interface** CustomTkinter em modo escuro, presets de dispositivo e
  barras de progresso em tempo real.
- **Download** por regras de seletores no `sites.json`, com três estratégias
  de extração (HTMX, JSON em scripts e varredura clássica de imagens) e
  detecção automática de site conhecido.
- **Confiabilidade:** cada página baixada é validada como imagem de verdade,
  falhas têm retry com backoff e o capítulo só é dado como pronto com a
  contagem de sucessos/falhas reportada na tela e no log.
- **Processamento de imagem:** auto-crop de bordas, página dupla
  (dividir/rotacionar/manter, com ordem RTL), fatiamento de webtoon,
  redimensionamento Keep/Stretch/Zoom, tons de cinza, contraste e qualidade.
- **Volumes e capas:** agrupe capítulos em volumes, atribua capa e gere
  nomes padronizados (`Serie - Vol 01 Cap 001.cbz`).
- **Conversão local:** transforme pastas de imagens já baixadas sem baixar
  nada de novo.
- **Formatos:** EPUB fixed-layout com leitura RTL para Kindle, PDF com
  sumário por capítulo e CBZ com `ComicInfo.xml` (série, volume, número,
  idioma e preto-e-branco refletindo o grayscale).

## 🚀 Como rodar

Requer [uv](https://docs.astral.sh/uv/) instalado. Na pasta do projeto:

```bash
uv sync                  # cria o ambiente e instala as dependências
uv run python main.py    # abre a janela do programa
```

## 🧪 Testes

Os testes rodam offline, com imagens sintéticas (sem acessar nenhum site):

```bash
uv sync --group dev
uv run pytest
```

## 🗂️ Estrutura

```
main.py                     ponto de entrada
sites.json                  seletores por site (chave = domínio)
src/
  ui/app_window.py          janela CustomTkinter
  core/engine.py            análise de links, download e fila
  core/config.py            constantes e presets de dispositivo
  core/paths.py             sanitização de nomes e caminhos seguros
  core/logger.py            logger do programa
  converters/manga_converter.py   processamento de imagem e EPUB/PDF/CBZ
tests/                      testes offline (conversores, nomes, sites, cache)
```

## ⚙️ Adicionar um site

Edite o `sites.json` com o domínio como chave e os seletores CSS do
contêiner de imagens e do título do capítulo:

```json
{
    "exemplo.com": {
        "selectors": {
            "container_imagens": "div.reading-content",
            "nome_capitulo": "h1"
        }
    }
}
```

Chaves com URL completa (`https://www.exemplo.com`) também são aceitas: o
programa normaliza para o domínio ao carregar.

## 📁 Onde ficam os arquivos

Os capítulos baixados e os arquivos convertidos vão para `Downloads_Manga/`.
Cada pasta de capítulo guarda um `_manifesto.json` com as páginas esperadas
— é ele que impede reaproveitar um capítulo baixado pela metade. Páginas
suspeitas na limpeza vão para `_removidas/` dentro do capítulo, nunca são
apagadas de verdade.

## 📦 Versões e releases

O projeto segue [Versionamento Semântico](https://semver.org/lang/pt-BR/) e
registra cada alteração no [CHANGELOG.md](CHANGELOG.md). Cada versão
publicada aparece em **Releases** com o executável do Windows anexado. O
processo completo de manutenção está em [CONTRIBUTING.md](CONTRIBUTING.md) e
a organização do código em [docs/ARQUITETURA.md](docs/ARQUITETURA.md).

## 🪟 Executável para Windows

Não precisa instalar Python para testar: baixe o
`Manga_Downloader_Pro-Windows.zip` na aba **Releases** (ou no artefato do
build em **Actions > Build Windows**), extraia e abra o
`Manga_Downloader_Pro.exe`. O `sites.json` vai ao lado do executável e pode
ser editado sem recompilar; se ele não estiver lá, o programa usa a cópia
embutida no `.exe`.

Para gerar um executável novo: **Actions > Build Windows > Run workflow**
(artefato para download) ou publique uma tag `vX.Y.Z` (cria a Release com o
`.zip`). O build roda os testes antes de empacotar com PyInstaller.
