# Manga Downloader Pro — versão site

Conversor de mangá/manhwa que roda **100% no navegador**: nenhum arquivo
é enviado a servidor. Publicado no GitHub Pages a partir desta pasta
(`web/`), no mesmo repositório do app desktop.

**Site:** https://alexandrealbuquerque000.github.io/Manga_Downloader_Pro/

## O que faz

- Recebe imagens ou a pasta inteira do capítulo (arrastar e soltar ou
  selecionar), com ordenação natural dos nomes (2 antes de 10) e
  miniaturas das páginas.
- Converte para **PDF** (uma imagem por página, sem corte/distorção),
  **CBZ** e **EPUB** fixed-layout, sem biblioteca externa.
- **Manhwa/webtoon:** imagens longas podem ser fatiadas em páginas
  legíveis (altura até ~1,6× a largura) ou mantidas inteiras, sem
  perder resolução.
- Presets de largura: Original, Kindle Paperwhite, Celular e Tablet;
  qualidade JPEG ajustável e modo preto e branco para e-ink.

## Limite honesto

Baixar capítulo **por link** não funciona de forma confiável no
navegador (os sites bloqueiam via CORS e exigiriam servidor). Isso
continua na [versão local executável para Windows](https://github.com/alexandrealbuquerque000/Manga_Downloader_Pro/releases/latest).
Este site converte os arquivos que você já tem.

## Estrutura

- `index.html`, `css/estilo.css` — página e tema.
- `js/nucleo.js` — ZIP store, PDF, EPUB, fatiamento e ordenação
  (sem dependências, testável em Node).
- `js/app.js` — interface e tratamento de imagem via canvas.
- `tests/nucleo.test.mjs` — testes: `node --test web/tests/`.

## Publicação

O workflow `.github/workflows/deploy-pages.yml` roda os testes do
núcleo e publica esta pasta no GitHub Pages a cada push na `main`
que altere `web/`. Requer Settings → Pages com fonte "GitHub Actions".
O workflow Build Windows (executável) não é afetado.
