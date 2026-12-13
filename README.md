<div align="center">

# 📚 Manga Downloader Pro

**Baixe capítulos de mangá e converta para EPUB, PDF e CBZ — otimizados
para Kindle, tablets e bibliotecas como Jellyfin, Kavita e Komga.**

[![Última release](https://img.shields.io/github/v/release/alexandrealbuquerque000/Manga_Downloader_Pro?label=release&color=00a8cc)](https://github.com/alexandrealbuquerque000/Manga_Downloader_Pro/releases/latest)
[![Build Windows](https://img.shields.io/github/actions/workflow/status/alexandrealbuquerque000/Manga_Downloader_Pro/build-windows.yml?label=build%20%2B%20testes)](https://github.com/alexandrealbuquerque000/Manga_Downloader_Pro/actions/workflows/build-windows.yml)
[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green.svg)](LICENSE)

### ⬇️ [Baixar o executável para Windows](https://github.com/alexandrealbuquerque000/Manga_Downloader_Pro/releases/latest)

Baixe o `Manga_Downloader_Pro-Windows.zip` da última release, extraia e abra
o `Manga_Downloader_Pro.exe`. **Não precisa instalar Python nem nada.**

</div>

---

## ✨ Funções

| Área | O que faz |
| --- | --- |
| 📱 **Presets de aparelho** | Kindle Paperwhite 11 (EPUB, RTL, auto-crop, cinza), Galaxy Tab S10 Lite (CBZ) e Custom totalmente editável |
| ⬇️ **Download conferido** | Cada página é validada como imagem de verdade, com retry; o status diz exatamente o que aconteceu (veja a tabela abaixo) |
| ⏸️ **Cancelar e retomar** | Botão Cancelar para com segurança entre páginas/capítulos; o manifesto guarda o progresso e a retomada não rebaixa o que já veio |
| 🔗 **Links validados** | Só http/https, sem senha embutida na URL, duplicados removidos e aviso de quantas linhas foram ignoradas |
| 🖼️ **Processamento de imagem** | **Tipo de leitura Automático/Mangá/Manhwa** (manhwa/webtoon detectado pela proporção, sem corte e sem perder resolução, fatiado em partes legíveis em PDF/CBZ/EPUB), auto-crop, página dupla e resize Keep/Stretch/Zoom no mangá comum, tons de cinza, contraste e qualidade — em paralelo, sem mudar a ordem das páginas |
| 📁 **Volumes e capas** | Agrupe capítulos em volumes, atribua capa e gere nomes padronizados (`Serie - Vol 01 Cap 001.cbz`) |
| 🏷️ **Metadados** | `ComicInfo.xml` completo (série, volume, número, idioma, preto-e-branco) mais autor, gênero e ano opcionais em CBZ, PDF e EPUB |
| 📂 **Conversão local** | Transforme pastas de imagens já baixadas em EPUB/PDF/CBZ sem baixar nada de novo |
| 💾 **Preferências lembradas** | Preset, ajustes, pasta de saída e últimos metadados são restaurados ao abrir (links nunca são salvos) |
| 🛡️ **Segurança dos arquivos** | Páginas suspeitas vão para quarentena `_removidas/` (nada é apagado), nomes seguros para Windows e cache que não aceita capítulo incompleto |
| 🎨 **Interface renovada** | Tema próprio azul-marinho/violeta, cabeçalho com versão, cartões de seção, botões com hierarquia clara e status dos capítulos em pílulas coloridas por significado |

### O que cada status significa

| Status | Significado |
| --- | --- |
| `Pronto (12 páginas)` | Baixou tudo e todas as páginas foram aproveitadas |
| `Pronto (11 páginas • 1 removida)` | Baixou tudo; 1 página foi removida **de propósito** pela limpeza (banner/propaganda) e está na quarentena `_removidas/`. O capítulo está completo — remoção intencional não é erro |
| `Incompleto (10/12)` | Faltaram páginas de verdade: erro de download ou conteúdo que não era imagem. Iniciar de novo retoma só o que falta |
| `Cancelado (5/12)` | Você cancelou no meio; o progresso ficou salvo para retomar |

Formatos gerados:

- **EPUB** fixed-layout (pré-paginado), com leitura RTL e sumário por capítulo — ideal para Kindle.
- **PDF** com sumário clicável por capítulo e metadados de título/autor.
- **CBZ** com `ComicInfo.xml` para Jellyfin, Kavita e Komga agruparem a biblioteca.

## 🚀 Instalação

### Pelo executável (Windows, recomendado)

1. Baixe o `Manga_Downloader_Pro-Windows.zip` na [última release](https://github.com/alexandrealbuquerque000/Manga_Downloader_Pro/releases/latest).
2. Extraia o `.zip` em qualquer pasta.
3. Abra o `Manga_Downloader_Pro.exe`.

> Como o executável não tem assinatura digital, o Windows SmartScreen pode
> mostrar um aviso na primeira abertura: clique em **Mais informações** →
> **Executar assim mesmo**. Cada release traz também o arquivo
> `Manga_Downloader_Pro-Windows.zip.sha256` para conferir a integridade do
> download.

O `sites.json` fica ao lado do executável e pode ser editado sem
recompilar; se ele não estiver lá, o programa usa a cópia embutida.

### Pelo código-fonte

Requer [uv](https://docs.astral.sh/uv/) instalado. Na pasta do projeto:

```bash
uv sync                  # cria o ambiente e instala as dependências
uv run python main.py    # abre a janela do programa
```

## 🧭 Como usar

1. **Escolha o perfil do aparelho** na barra lateral (ou monte o seu em *Custom*).
2. **Digite o título do mangá** e cole os links dos capítulos, um por linha.
3. Clique em **Carregar links** e confira a lista de capítulos encontrada.
4. *(Opcional)* Marque capítulos para **atribuir volume e capa**, e preencha
   autor/gênero/ano para os metadados.
5. Confira a **pasta de saída** (o botão *Abrir pasta* mostra onde os
   arquivos vão parar) e clique em **Iniciar download**.
6. Acompanhe a pílula de status de cada capítulo (verde = pronto, âmbar =
   incompleto por falta real, cinza = cancelado). Se precisar parar, use
   **Cancelar**: o progresso fica salvo e é só iniciar de novo para
   continuar de onde parou. O resumo no rodapé separa capítulos completos,
   incompletos e páginas removidas na limpeza.

Para converter imagens que você já tem no computador, use
**Converter pastas locais** e escolha a pasta principal do mangá (com uma
subpasta por volume/capítulo).

### Adicionar um site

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
programa normaliza para o domínio ao carregar. Sites desconhecidos passam
por detecção automática usando os seletores já conhecidos.

## 🗂️ Estrutura do projeto

```
main.py                     ponto de entrada
sites.json                  seletores por site (chave = domínio)
preferencias.json           ajustes salvos (gerado ao usar o programa)
src/
  ui/app_window.py          janela CustomTkinter (só apresentação)
  ui/theme.py               paleta, tipografia e cores de status da interface
  core/engine.py            análise de links, download conferido e fila
  core/preferences.py       preferências persistentes (gravação atômica)
  core/config.py            constantes, presets e localização de arquivos
  core/paths.py             nomes/caminhos seguros e abrir pasta de saída
  core/logger.py            logger do programa
  converters/manga_converter.py
                            processamento de imagem e EPUB/PDF/CBZ
tests/                      testes offline com imagens sintéticas
docs/ARQUITETURA.md         organização e regras do código
.github/workflows/          build do executável Windows + release
```

Detalhes em [docs/ARQUITETURA.md](docs/ARQUITETURA.md). Os capítulos
baixados ficam em subpastas da pasta de saída, cada um com um
`_manifesto.json` que registra as páginas esperadas, as mantidas e as
removidas na limpeza — é ele que impede reaproveitar capítulo incompleto,
permite retomar após cancelar e evita rebaixar página removida de
propósito. Páginas suspeitas na limpeza vão para `_removidas/`, nunca são
apagadas de verdade.

## 🧪 Testes

Os testes rodam **offline**, com imagens sintéticas e HTTP simulado — nenhum
site é acessado:

```bash
uv sync --group dev
uv run pytest
```

Cobrem os conversores (CBZ/EPUB/PDF válidos e metadados), download
conferido e a semântica dos status (removida na limpeza ≠ incompleto),
cancelamento e retomada, manifesto/cache, quarentena, tema da interface,
preferências, validação de links, sanitização de nomes e o processamento
paralelo preservando a ordem das páginas. O build da release roda a suíte
inteira antes de empacotar o executável.

## 📦 Versionamento e releases

O projeto segue [Versionamento Semântico](https://semver.org/lang/pt-BR/)
(`MAIOR.MENOR.CORREÇÃO`) e registra cada alteração no
[CHANGELOG.md](CHANGELOG.md). Cada versão publicada aparece em
[Releases](https://github.com/alexandrealbuquerque000/Manga_Downloader_Pro/releases)
com tag `vX.Y.Z`, o executável do Windows em `.zip` e o checksum SHA256.
O processo completo de manutenção está em [CONTRIBUTING.md](CONTRIBUTING.md).

## 🔒 Segurança e privacidade

- O programa roda **100% local**: não envia dados para nenhum servidor além
  de baixar as páginas dos links que você colar.
- Preferências salvas são só ajustes da interface — **links nunca são
  gravados**, e links com senha embutida na URL são rejeitados.
- Nenhum arquivo é apagado de verdade durante o uso: páginas suspeitas vão
  para a quarentena `_removidas/`.
- Para relatar uma vulnerabilidade, veja [SECURITY.md](SECURITY.md).

> Use o programa apenas para conteúdo que você tem direito de baixar e
> guardar para uso pessoal, respeitando os termos de cada site.

## 📄 Licença

Distribuído sob a licença [MIT](LICENSE). Copyright (c) 2020 Alexandre
Albuquerque.
