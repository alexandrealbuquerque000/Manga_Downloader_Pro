"""Motor do programa: análise de links, download conferido e fila de conversão.

Correções em relação ao projeto original, conforme a auditoria:
- o resultado de cada download é conferido (sucessos/falhas por capítulo);
- toda página é validada como imagem de verdade antes de ser aceita;
- falhas de rede têm retry com backoff e ``raise_for_status()``;
- a limpeza de páginas move suspeitas para quarentena, sem apagar;
- manifesto por capítulo impede reaproveitar capítulo incompleto;
- nomes/caminhos são sanitizados (Windows-safe, sem path traversal);
- sessão HTTP por thread (``requests.Session`` não é thread-safe).

Semântica do status de cada capítulo (v1.2.0): página removida
intencionalmente pela limpeza/quarentena (banner, propaganda, ícone)
**não** torna o capítulo incompleto — ela baixou, foi avaliada e
descartada de propósito. ``Incompleto`` significa só falta real:
página que não baixou ou não era imagem válida.
"""

import concurrent.futures
import json
import os
import re
import shutil
import stat
import threading
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image

from src.converters.manga_converter import MangaConverter
from src.core.config import (
    CONFIG_FILENAME,
    MANIFEST_FILENAME,
    QUARENTENA_DIRNAME,
    get_config_path,
    get_root_dir,
)
from src.core.logger import logger
from src.core.paths import caminho_seguro, nome_saida_padronizado, sanitizar_nome

# Cabeçalhos de navegador, para os sites entregarem a página completa.
_CABECALHOS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "pt-PT,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

# Atributos onde os sites escondem a URL real da imagem (lazy-load).
_ATRIBUTOS_IMAGEM = ("data-src", "data-lazy-src", "data-altsrc", "data-v-image", "src")
_EXTENSOES_PAGINA = (".jpg", ".png", ".webp", ".jpeg")


def normalizar_dominio(chave):
    """Normaliza uma chave do sites.json ou uma URL para o domínio puro.

    ``https://www.mangaorbit.com/cap/1`` e ``mangaorbit.com`` viram ambos
    ``mangaorbit.com`` — o arquivo antigo misturava os dois formatos.
    """
    texto = str(chave or "").strip().lower()
    if "://" in texto:
        texto = urlparse(texto).netloc
    texto = texto.split("/")[0].split(":")[0]
    return texto[4:] if texto.startswith("www.") else texto


def validar_links(linhas):
    """Valida os links colados: só http/https, sem credencial embutida.

    Devolve ``(validos, invalidos, duplicados)``: os links aceitos na
    ordem colada (duplicados removidos), quantas linhas não vazias foram
    rejeitadas e quantas eram repetidas. URL com usuário/senha embutidos
    (``https://user:senha@site/...``) é rejeitada para a credencial não
    vazar para logs, manifesto nem histórico.
    """
    validos, vistos = [], set()
    invalidos = duplicados = 0
    for linha in linhas or []:
        url = str(linha or "").strip()
        if not url:
            continue
        partes = urlparse(url)
        if (partes.scheme not in ("http", "https") or not partes.netloc
                or partes.username or partes.password):
            invalidos += 1
            continue
        if url in vistos:
            duplicados += 1
            continue
        vistos.add(url)
        validos.append(url)
    return validos, invalidos, duplicados


def _metadados_extras(metadata_extra):
    """Só autor/gênero/ano preenchidos e sãos; vazio não vira metadado."""
    extras = {}
    for chave in ("autor", "genero"):
        valor = str((metadata_extra or {}).get(chave, "") or "").strip()
        if valor:
            extras[chave] = valor[:200]
    ano = str((metadata_extra or {}).get("ano", "") or "").strip()
    if ano.isdigit() and len(ano) == 4:
        extras["ano"] = int(ano)
    return extras


def carregar_sites(caminho):
    """Lê o sites.json devolvendo ``{dominio: regras}`` já normalizado."""
    with open(caminho, encoding="utf-8") as arquivo:
        bruto = json.load(arquivo)
    sites = {}
    for chave, regras in bruto.items():
        dominio = normalizar_dominio(chave)
        if dominio and isinstance(regras, dict) and "selectors" in regras:
            sites[dominio] = regras
        else:
            logger.warning("Entrada ignorada no sites.json: %r", chave)
    return sites


def validar_imagem_bytes(conteudo):
    """True se os bytes são uma imagem decodificável (não HTML de erro etc.)."""
    if not conteudo:
        return False
    try:
        with Image.open(BytesIO(conteudo)) as img:
            img.verify()  # confere a estrutura sem decodificar tudo
        with Image.open(BytesIO(conteudo)) as img:
            return img.format is not None and img.width > 0 and img.height > 0
    except Exception as erro:
        logger.debug("Conteúdo rejeitado por não ser imagem válida: %s", erro)
        return False


def extrair_numero_volume(texto):
    """Extrai o número de textos como 'Vol 01', 'Volume 3' ou 'v2'; senão None."""
    if not texto:
        return None
    achado = re.search(r"(?:vol(?:ume)?\.?|v)\s*(\d+)", str(texto), re.IGNORECASE)
    return int(achado.group(1)) if achado else None


def _registros_de_arquivos(pasta, nomes):
    """Registros {nome, tamanho} dos arquivos que existem em ``pasta``."""
    registros = []
    for nome in sorted(set(nomes or [])):
        caminho = Path(pasta) / nome
        if caminho.is_file():
            registros.append({"nome": nome, "tamanho": caminho.stat().st_size})
    return registros


def gravar_manifesto(pasta_capitulo, urls_esperadas, arquivos_ok,
                     removidas=None, completo=None):
    """Grava o manifesto do capítulo: esperadas, mantidas e removidas.

    ``arquivos_ok`` são as páginas mantidas para conversão e ``removidas``
    as que baixaram mas foram para a quarentena ``_removidas/`` de
    propósito (banner/propaganda). O capítulo é completo quando toda
    página esperada está contabilizada — mantida ou removida — e sobrou
    pelo menos uma página de verdade. ``completo=False`` força o registro
    parcial (cancelamento), mesmo se a contagem fechar por acaso.
    """
    pasta = Path(pasta_capitulo)
    arquivos = _registros_de_arquivos(pasta, arquivos_ok)
    registros_removidas = _registros_de_arquivos(
        pasta / QUARENTENA_DIRNAME, removidas)
    contabilizadas = len(arquivos) + len(registros_removidas)
    if completo is None:
        completo = (len(arquivos) > 0 and len(urls_esperadas) > 0
                    and contabilizadas == len(urls_esperadas))
    manifesto = {
        "urls_esperadas": list(urls_esperadas),
        "arquivos": arquivos,
        "removidas": registros_removidas,
        "paginas_removidas": len(registros_removidas),
        "completo": bool(completo),
    }
    (pasta / MANIFEST_FILENAME).write_text(
        json.dumps(manifesto, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifesto


def manifesto_confere(pasta_capitulo):
    """True só se há manifesto completo e todos os arquivos batem em tamanho.

    Confere as páginas mantidas e também as removidas na quarentena: é
    isso que impede o cache de aceitar capítulo baixado pela metade e de
    rebaixar (ou ressuscitar) página removida de propósito.
    """
    pasta = Path(pasta_capitulo)
    manifesto = _ler_manifesto(pasta)
    if not manifesto or not manifesto.get("completo"):
        return False
    arquivos = manifesto.get("arquivos", [])
    removidas = manifesto.get("removidas", [])
    urls = manifesto.get("urls_esperadas", [])
    if not arquivos:
        return False
    if urls and len(arquivos) + len(removidas) != len(urls):
        return False
    for item in arquivos:
        caminho = pasta / item.get("nome", "")
        if not caminho.is_file() or caminho.stat().st_size != item.get("tamanho"):
            return False
    for item in removidas:
        caminho = pasta / QUARENTENA_DIRNAME / item.get("nome", "")
        if not caminho.is_file() or caminho.stat().st_size != item.get("tamanho"):
            return False
    return True


def _ler_manifesto(pasta_capitulo):
    """Manifesto gravado na pasta, ou None se ausente/ilegível."""
    caminho = Path(pasta_capitulo) / MANIFEST_FILENAME
    if not caminho.is_file():
        return None
    try:
        manifesto = json.loads(caminho.read_text(encoding="utf-8"))
        return manifesto if isinstance(manifesto, dict) else None
    except (OSError, json.JSONDecodeError) as erro:
        logger.warning("Manifesto ilegível em %s: %s", pasta_capitulo, erro)
        return None


class MangaEngine:
    """Analisa links, baixa capítulos com conferência e converte a fila."""

    def __init__(self, config_filename=CONFIG_FILENAME, tentativas=3, espera_base=0.5):
        self.root_dir = get_root_dir()
        # No executável, aceita sites.json ao lado do .exe ou o embutido.
        self.config_path = get_config_path(config_filename)
        try:
            self.sites = carregar_sites(self.config_path)
        except (OSError, json.JSONDecodeError) as erro:
            logger.error("Não consegui carregar %s: %s", self.config_path, erro)
            self.sites = {}

        self.tentativas = max(1, tentativas)
        self.espera_base = espera_base
        # Uma sessão por thread: reaproveita conexões sem compartilhar
        # estado entre threads (Session não é thread-safe).
        self._local = threading.local()
        logger.info("MangaEngine pronto (%s sites configurados).", len(self.sites))

    def _session(self):
        """Sessão HTTP da thread atual, criada na primeira utilização."""
        sessao = getattr(self._local, "sessao", None)
        if sessao is None:
            sessao = requests.Session()
            sessao.headers.update(_CABECALHOS)
            self._local.sessao = sessao
        return sessao

    def _get(self, url, **kwargs):
        """GET com timeout padrão e raise_for_status (erro HTTP vira exceção)."""
        kwargs.setdefault("timeout", 15)
        resposta = self._session().get(url, **kwargs)
        resposta.raise_for_status()
        return resposta

    def get_preview_image(self, url):
        """Baixa uma imagem de prévia; devolve None se não for imagem válida."""
        try:
            resposta = self._get(url, timeout=10)
            if not validar_imagem_bytes(resposta.content):
                logger.warning("Prévia não é imagem válida: %s", url)
                return None
            return Image.open(BytesIO(resposta.content))
        except requests.RequestException as erro:
            logger.warning("Não consegui baixar a prévia %s: %s", url, erro)
            return None

    # ------------------------------------------------------------------
    # Análise dos links colados pelo usuário
    # ------------------------------------------------------------------
    def _regras_do_dominio(self, dominio, url_exemplo, mensagens):
        """Regras do domínio: direto do sites.json ou por detecção automática."""
        if dominio in self.sites:
            return self.sites[dominio]
        # Detecção automática: testa os seletores conhecidos na página real.
        try:
            sopa = BeautifulSoup(self._get(url_exemplo, timeout=10).content, "html.parser")
        except requests.RequestException as erro:
            logger.error("Erro ao detectar o site %s: %s", dominio, erro)
            return None
        for regras in self.sites.values():
            seletores = regras.get("selectors", {})
            container_sel = seletores.get("container_imagens")
            if not container_sel:
                continue
            container = sopa.select_one(container_sel)
            if container and container.select("img"):
                mensagem = f"✅ Site '{dominio}' detectado automaticamente!"
                mensagens.append(mensagem)
                logger.info(mensagem)
                return {"selectors": {
                    "container_imagens": container_sel,
                    "nome_capitulo": seletores.get("nome_capitulo", "title"),
                }}
        return None

    def analyze_links(self, urls, manga_title):
        """Analisa os links e devolve (info, capítulos ordenados, mensagem).

        Links inválidos/duplicados são descartados antes de qualquer
        requisição, e a mensagem final diz quantos foram ignorados.
        """
        info = {"title": manga_title}
        mensagens = []
        urls, invalidos, duplicados = validar_links(urls)
        if invalidos:
            mensagens.append(
                f"{invalidos} linha(s) inválida(s) ignorada(s) "
                "(só links http/https, sem senha na URL). ")
        if duplicados:
            mensagens.append(f"{duplicados} link(s) duplicado(s) ignorado(s). ")
        if not urls:
            return None, None, ("".join(mensagens)
                                or "Nenhum link válido foi encontrado.")

        # Um exemplo de URL por domínio, para resolver as regras uma vez só.
        exemplos = {}
        for url in urls:
            url = url.strip()
            if url:
                exemplos.setdefault(normalizar_dominio(url), url)
        regras_por_dominio = {
            dominio: self._regras_do_dominio(dominio, exemplo, mensagens)
            for dominio, exemplo in exemplos.items()
        }

        def processar(indice, url):
            url = url.strip()
            if not url:
                return None
            regras = regras_por_dominio.get(normalizar_dominio(url))
            if not regras:
                logger.warning("Site sem suporte, link ignorado: %s", url)
                return None
            nome = None
            seletor_nome = regras["selectors"].get("nome_capitulo", "title")
            try:
                sopa = BeautifulSoup(self._get(url, timeout=10).content, "html.parser")
                elemento = sopa.select_one(seletor_nome)
                if elemento:
                    nome = elemento.get_text(strip=True)
            except requests.RequestException as erro:
                logger.warning("Não consegui ler o título de %s: %s", url, erro)
            if not nome:
                achado = re.search(r"(?:capitulo|cap|c|-)[-_/ ]?(\d+(?:\.\d+)?)", url.lower())
                numero = float(achado.group(1)) if achado else float(indice + 1)
                nome = f"Capítulo {numero:g}"
            achado_num = re.search(r"(\d+(?:\.\d+)?)", nome)
            numero = float(achado_num.group(1)) if achado_num else float(indice + 1)
            return {
                "name": nome,
                "folder": sanitizar_nome(f"Cap_{numero:03g}"),
                "url": url,
                "num": numero,
                "rules": regras,
            }

        capitulos = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futuros = [executor.submit(processar, i, url) for i, url in enumerate(urls)]
            for futuro in concurrent.futures.as_completed(futuros):
                resultado = futuro.result()  # erro aqui é bug nosso: não esconder
                if resultado:
                    capitulos.append(resultado)

        if not capitulos:
            logger.warning("Nenhum link de site suportado foi encontrado.")
            return None, None, ("".join(mensagens)
                                + "Nenhum link de site suportado foi encontrado.")
        capitulos.sort(key=lambda capitulo: capitulo["num"])
        return info, capitulos, ("OK" if not mensagens else "".join(mensagens))

    # ------------------------------------------------------------------
    # Limpeza de páginas suspeitas (quarentena, nunca exclusão)
    # ------------------------------------------------------------------
    def clean_chapter_images(self, chapter_path):
        """Move páginas suspeitas para ``_removidas/`` e devolve os nomes movidos.

        Mesma heurística do original (arquivo minúsculo; primeira/última
        página muito diferente das vizinhas), mas nada é apagado: se a
        heurística errar, a página continua recuperável na quarentena.
        """
        pasta = Path(chapter_path)
        if not pasta.is_dir():
            return []
        movidas = []

        def quarentenar(caminho, motivo):
            destino_dir = pasta / QUARENTENA_DIRNAME
            destino_dir.mkdir(exist_ok=True)
            destino = destino_dir / caminho.name
            contador = 1
            while destino.exists():
                destino = destino_dir / f"{caminho.stem}_{contador}{caminho.suffix}"
                contador += 1
            shutil.move(str(caminho), str(destino))
            movidas.append(caminho.name)
            logger.info("Página em quarentena (%s): %s", motivo, caminho.name)

        def listar():
            return sorted(
                f for f in pasta.iterdir()
                if f.is_file() and f.suffix.lower() in _EXTENSOES_PAGINA)

        for arquivo in listar():
            if arquivo.stat().st_size <= 15360:
                quarentenar(arquivo, "arquivo muito pequeno, provável banner/ícone")

        arquivos = listar()
        if len(arquivos) < 5:
            return movidas

        def suspeita(caminho, vizinha):
            """True se a página destoa da vizinha em altura ou riqueza de cores."""
            try:
                with Image.open(caminho) as img, Image.open(vizinha) as viz:
                    cores = len(img.convert("L").getcolors(maxcolors=100000) or [])
                    cores_viz = len(viz.convert("L").getcolors(maxcolors=100000) or [])
                    return img.height != viz.height or cores < cores_viz * 0.4
            except Exception as erro:
                logger.warning("Não consegui avaliar %s na limpeza: %s", caminho, erro)
                return False

        if suspeita(arquivos[0], arquivos[1]):
            quarentenar(arquivos[0], "primeira página destoante, provável propaganda")
        arquivos = listar()
        if len(arquivos) >= 2 and suspeita(arquivos[-1], arquivos[-2]):
            quarentenar(arquivos[-1], "última página destoante, provável propaganda")
        return movidas

    # ------------------------------------------------------------------
    # Download de um capítulo, com conferência página a página
    # ------------------------------------------------------------------
    def _extrair_urls_imagens(self, item):
        """URLs das páginas do capítulo, pelas três estratégias conhecidas."""
        resposta = self._get(item["url"], timeout=15)
        sopa = BeautifulSoup(resposta.content, "html.parser")
        seletor = item["rules"]["selectors"]["container_imagens"]
        container = sopa.select_one(seletor)
        urls = []

        # Estratégia 1: conteúdo dinâmico via HTMX (hx-get / endpoint /images).
        url_dinamica = None
        if container is not None and container.has_attr("hx-get"):
            url_dinamica = urljoin(item["url"], container.get("hx-get"))
        elif "weebcentral.com" in item["url"]:
            url_dinamica = item["url"].rstrip("/") + "/images"
        if url_dinamica:
            try:
                dinamica = self._get(
                    url_dinamica,
                    headers={"HX-Request": "true", "Referer": item["url"]},
                    timeout=15,
                )
                sopa_dinamica = BeautifulSoup(dinamica.content, "html.parser")
                for img in sopa_dinamica.select("img"):
                    for atributo in _ATRIBUTOS_IMAGEM:
                        valor = img.get(atributo)
                        if valor:
                            urls.append(urljoin(item["url"], valor.strip()))
                            break
            except requests.RequestException as erro:
                logger.warning("Estratégia HTMX falhou em %s: %s", item["url"], erro)

        # Estratégia 2: URLs de imagem dentro de scripts JSON da página.
        if not urls:
            for script in sopa.find_all("script"):
                if not script.string:
                    continue
                texto = script.string.replace("\\/", "/")
                urls.extend(re.findall(
                    r"""["'](https?://[^\s<>"']+?\.(?:jpg|jpeg|png|webp))["']""",
                    texto, re.IGNORECASE))

        # Estratégia 3: varredura clássica das tags <img> do contêiner.
        if not urls:
            escopo = container if container is not None else sopa
            for img in escopo.select("img"):
                for atributo in _ATRIBUTOS_IMAGEM:
                    valor = img.get(atributo)
                    if valor and valor.strip().startswith(("http", "//", "/")):
                        urls.append(urljoin(item["url"], valor.strip()))
                        break

        # Deduplica preservando a ordem (URL repetida = página repetida).
        return list(dict.fromkeys(urls))

    def _save_image_file(self, url, path, referer_url=None):
        """Baixa uma página com retry/backoff e validação de imagem.

        Só grava o arquivo se o conteúdo for imagem de verdade; página de
        erro HTML, por exemplo, é rejeitada e conta como falha.
        """
        cabecalhos = {"Referer": referer_url} if referer_url else {}
        ultimo_erro = None
        for tentativa in range(1, self.tentativas + 1):
            try:
                resposta = self._get(url, headers=cabecalhos, timeout=15)
                if not validar_imagem_bytes(resposta.content):
                    raise ValueError("conteúdo baixado não é uma imagem válida")
                Path(path).write_bytes(resposta.content)
                return True
            except (requests.RequestException, ValueError, OSError) as erro:
                ultimo_erro = erro
                if tentativa < self.tentativas:
                    espera = self.espera_base * (2 ** (tentativa - 1))
                    logger.warning(
                        "Falha ao baixar %s (tentativa %s/%s): %s. "
                        "Nova tentativa em %.1fs.",
                        url, tentativa, self.tentativas, erro, espera)
                    time.sleep(espera)
        logger.error("Desisti de baixar %s após %s tentativas: %s",
                     url, self.tentativas, ultimo_erro)
        return False

    def _baixar_capitulo(self, item, pasta_capitulo, cancel_event=None):
        """Baixa o capítulo conferindo cada página e devolve o resultado.

        O retorno distingue o que a interface precisa saber:

        - ``mantidas``: páginas aproveitadas para conversão;
        - ``removidas``: páginas que baixaram, mas a limpeza mandou para a
          quarentena de propósito (banner/propaganda) — não é falha;
        - ``falhas``: páginas que faltaram de verdade (erro de download ou
          conteúdo que não era imagem);
        - ``total``: páginas esperadas.

        Reaproveita o cache se o manifesto conferir por completo. Se uma
        tentativa anterior parou no meio (cancelamento/falha), retoma do
        manifesto: página mantida ou já removida não é baixada de novo.
        Com ``cancel_event`` acionado, para entre páginas, grava o
        manifesto parcial (nunca marca completo) e devolve a contagem do
        que concluiu.
        """
        pasta = Path(pasta_capitulo)
        pasta.mkdir(parents=True, exist_ok=True)

        def resultado(mantidas, removidas, falhas, total):
            return {"mantidas": mantidas, "removidas": removidas,
                    "falhas": falhas, "total": total}

        if manifesto_confere(pasta):
            manifesto = _ler_manifesto(pasta)
            mantidas = len(manifesto.get("arquivos", []))
            removidas = len(manifesto.get("removidas", []))
            total = len(manifesto.get("urls_esperadas", [])) or mantidas + removidas
            logger.info("Capítulo reaproveitado do cache (manifesto confere): %s", pasta.name)
            return resultado(mantidas, removidas, 0, total)

        def cancelado():
            return cancel_event is not None and cancel_event.is_set()

        # Retomada: URLs, páginas mantidas e páginas já removidas da
        # tentativa anterior, se houver. A quarentena também é consultada
        # direto no disco, para migrar manifestos antigos (anteriores à
        # v1.2.0) que não registravam as removidas.
        anterior = _ler_manifesto(pasta) or {}
        urls = list(anterior.get("urls_esperadas") or [])
        ja_mantidas = set()
        for registro in anterior.get("arquivos", []):
            nome = registro.get("nome", "")
            arquivo = pasta / nome
            if nome and arquivo.is_file() and arquivo.stat().st_size == registro.get("tamanho"):
                ja_mantidas.add(nome)
        ja_removidas = set()
        for registro in anterior.get("removidas", []):
            nome = registro.get("nome", "")
            arquivo = pasta / QUARENTENA_DIRNAME / nome
            if nome and arquivo.is_file() and arquivo.stat().st_size == registro.get("tamanho"):
                ja_removidas.add(nome)

        if not urls:
            if cancelado():
                return resultado(0, 0, 0, 0)
            urls = self._extrair_urls_imagens(item)
        if not urls:
            logger.error("Nenhuma imagem encontrada em %s", item["url"])
            gravar_manifesto(pasta, [], [], completo=False)
            return resultado(0, 0, 0, 0)

        nomes = [f"{indice:04d}.jpg" for indice in range(1, len(urls) + 1)]
        ja_mantidas &= set(nomes)
        ja_removidas &= set(nomes)
        # Migração: página esperada que já está na quarentena foi removida
        # de propósito numa tentativa anterior; não rebaixar nem ressuscitar.
        for nome in nomes:
            if nome not in ja_mantidas and (pasta / QUARENTENA_DIRNAME / nome).is_file():
                ja_removidas.add(nome)
        ja_mantidas -= ja_removidas

        resultados = {}
        pendentes = [(url, nome) for url, nome in zip(urls, nomes)
                     if nome not in ja_mantidas and nome not in ja_removidas]

        if pendentes and not cancelado():
            # Baixa em paralelo e CONFERE o resultado de cada future.
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
                futuros = {
                    executor.submit(
                        self._save_image_file, url,
                        str(pasta / nome), item["url"]): nome
                    for url, nome in pendentes
                }
                for futuro in concurrent.futures.as_completed(futuros):
                    nome = futuros[futuro]
                    try:
                        resultados[nome] = bool(futuro.result())
                    except Exception as erro:
                        logger.error("Erro inesperado baixando %s: %s", nome, erro)
                        resultados[nome] = False
                    if cancelado():
                        # Não inicia o que ainda não começou; o que já está
                        # em andamento termina e é conferido normalmente.
                        for outro in futuros:
                            outro.cancel()

        baixadas = sorted(
            ja_mantidas | {nome for nome, ok in resultados.items()
                           if ok and (pasta / nome).is_file()})
        falhas_reais = sum(1 for ok in resultados.values() if not ok)
        contabilizadas = len(baixadas) + len(ja_removidas)

        if cancelado() and contabilizadas < len(urls):
            # Manifesto parcial e honesto: retomar depois continua daqui.
            gravar_manifesto(pasta, urls, baixadas,
                             removidas=sorted(ja_removidas), completo=False)
            logger.info("Capítulo cancelado com %s/%s páginas: %s",
                        contabilizadas, len(urls), pasta.name)
            return resultado(len(baixadas), len(ja_removidas),
                             falhas_reais, len(urls))

        # Limpeza em quarentena só com o download encerrado. O que ela
        # remove é decisão intencional, não falta: sai de "mantidas" e
        # entra em "removidas", sem virar capítulo incompleto.
        movidas = set(self.clean_chapter_images(pasta)) & set(nomes)
        removidas = ja_removidas | movidas
        mantidas = [nome for nome in baixadas
                    if nome not in removidas and (pasta / nome).is_file()]
        falhas = len(urls) - len(mantidas) - len(removidas)
        gravar_manifesto(pasta, urls, mantidas, removidas=sorted(removidas))
        if movidas:
            logger.info(
                "Limpeza removeu %s página(s) de propósito em %s "
                "(quarentena %s/); capítulo segue completo se nada faltou.",
                len(movidas), pasta.name, QUARENTENA_DIRNAME)
        return resultado(len(mantidas), len(removidas), falhas, len(urls))

    # ------------------------------------------------------------------
    # Fila completa: agrupa por volume, baixa e converte
    # ------------------------------------------------------------------
    def download_queue(self, queue, base_path, format_type, status_callback,
                       manga_title, options, cancel_event=None,
                       metadata_extra=None):
        """Processa a fila e devolve o resumo da execução.

        O status de cada capítulo reporta a contagem real de páginas:
        ``Pronto (12 páginas)``, ``Pronto (11 páginas • 1 removida)``,
        ``Incompleto (10/12)`` ou ``Cancelado (5/12)`` — nunca um
        "pronto" genérico escondendo página faltante. Página removida de
        propósito pela limpeza não é incompleto; incompleto é só falta
        real de download. O resumo traz ``paginas_removidas`` com o total
        removido intencionalmente. Com
        ``cancel_event`` acionado, para entre capítulos (e entre páginas,
        dentro do capítulo), não gera arquivo final do volume interrompido
        e o resumo traz quantos capítulos concluíram antes do cancelamento.
        ``metadata_extra`` leva autor/gênero/ano opcionais aos metadados.
        """
        extras = _metadados_extras(metadata_extra)
        manga_path = caminho_seguro(base_path, manga_title)
        manga_path.mkdir(parents=True, exist_ok=True)
        serie = sanitizar_nome(manga_title)

        volumes = {}
        for item in queue:
            chave = item.get("vol") or f"__INDIVIDUAL__{item['folder']}"
            volumes.setdefault(chave, {
                "chapters": [], "cover": item.get("cover"),
                "is_individual": chave.startswith("__INDIVIDUAL__"),
            })
            volumes[chave]["chapters"].append(item)
            if item.get("cover"):
                volumes[chave]["cover"] = item["cover"]

        total_capitulos = len(queue)
        processados = 0
        resumo = {"capitulos": total_capitulos, "completos": 0,
                  "incompletos": 0, "cancelados": 0, "paginas_removidas": 0}

        def cancelado():
            return cancel_event is not None and cancel_event.is_set()

        for chave, dados in volumes.items():
            if cancelado():
                break
            capitulos = dados["chapters"]
            capa_final = (MangaConverter.prepare_cover(dados["cover"], str(manga_path), options)
                          if dados["cover"] else None)
            pastas_processadas = []
            for item in capitulos:
                if cancelado():
                    break
                pasta_capitulo = caminho_seguro(manga_path, item["folder"])
                status_callback(item["gui_id"], "Baixando...",
                                processados / total_capitulos if total_capitulos else 1.0)
                try:
                    resultado = self._baixar_capitulo(
                        item, pasta_capitulo, cancel_event=cancel_event)
                except Exception as erro:
                    logger.error("Erro no capítulo %s: %s", item["url"], erro)
                    resultado = {"mantidas": 0, "removidas": 0,
                                 "falhas": 0, "total": 0}
                processados += 1
                mantidas = resultado["mantidas"]
                removidas = resultado["removidas"]
                falhas = resultado["falhas"]
                total = resultado["total"]
                resumo["paginas_removidas"] += removidas
                completo = total > 0 and mantidas > 0 and falhas == 0
                if cancelado() and not completo:
                    resumo["cancelados"] += 1
                    mensagem = f"Cancelado ({mantidas + removidas}/{total})"
                    logger.info("Capítulo %s %s.", item["name"], mensagem)
                elif completo:
                    # Removida de propósito não é falta: capítulo completo,
                    # com a remoção dita explicitamente no status.
                    resumo["completos"] += 1
                    rotulo = "página" if mantidas == 1 else "páginas"
                    mensagem = f"Pronto ({mantidas} {rotulo}"
                    if removidas:
                        rotulo_removida = "removida" if removidas == 1 else "removidas"
                        mensagem += f" • {removidas} {rotulo_removida}"
                    mensagem += ")"
                else:
                    resumo["incompletos"] += 1
                    mensagem = f"Incompleto ({mantidas}/{total})"
                    if removidas:
                        rotulo_removida = "removida" if removidas == 1 else "removidas"
                        mensagem += f" • {removidas} {rotulo_removida}"
                    logger.warning("Capítulo %s terminou %s.", item["name"], mensagem)
                status_callback(item["gui_id"], mensagem,
                                processados / total_capitulos if total_capitulos else 1.0)
                pastas_processadas.append(str(pasta_capitulo))

            if cancelado():
                # Volume interrompido não vira arquivo final pela metade;
                # o manifesto permite retomar e converter depois.
                break
            # Nome de saída padronizado + metadados para a biblioteca.
            if dados["is_individual"]:
                unico = capitulos[0]
                nome_saida = nome_saida_padronizado(serie, capitulo=unico["num"])
                metadata = {"serie": serie, "capitulo": unico["num"],
                            "titulo": nome_saida, **extras}
            else:
                numero_volume = extrair_numero_volume(chave)
                nome_saida = (nome_saida_padronizado(serie, volume=numero_volume)
                              if numero_volume is not None
                              else sanitizar_nome(f"{serie} - {chave}"))
                metadata = {"serie": serie, "volume": numero_volume,
                            "titulo": nome_saida, **extras}
            destino = str(caminho_seguro(manga_path, nome_saida))
            self._convert_format(format_type, pastas_processadas, destino,
                                 capa_final, options,
                                 cover_source=dados["cover"], metadata=metadata)

        logger.info("Fila concluída: %s", resumo)
        return resumo

    def _convert_format(self, fmt, paths, dest, cover, options,
                        cover_source=None, metadata=None):
        """Despacha para o conversor do formato pedido."""
        conversores = {
            "epub": MangaConverter.create_epub,
            "pdf": MangaConverter.create_pdf,
            "cbz": MangaConverter.create_cbz,
        }
        conversor = conversores.get(fmt)
        if conversor is None:
            logger.error("Formato desconhecido: %s", fmt)
            return False
        return conversor(paths, dest, cover, options,
                         cover_source=cover_source, metadata=metadata)

    def convert_local_volumes(self, manga_path, format_type, status_callback,
                              options, cancel_event=None, metadata_extra=None):
        """Converte pastas locais (volume/capítulo) sem baixar nada.

        Com ``cancel_event`` acionado, para entre volumes sem gerar o
        arquivo do volume interrompido e reporta "Cancelado" com a
        contagem de volumes concluídos.
        """
        extras = _metadados_extras(metadata_extra)
        try:
            base = Path(manga_path)
            volumes = sorted(d for d in base.iterdir() if d.is_dir()
                             and d.name != QUARENTENA_DIRNAME)
            if not volumes:
                status_callback("Nenhuma pasta encontrada.", 1.0)
                return False
            serie = sanitizar_nome(base.name)
            for indice, volume_path in enumerate(volumes):
                if cancel_event is not None and cancel_event.is_set():
                    status_callback(
                        f"Cancelado ({indice}/{len(volumes)} volumes)",
                        indice / len(volumes))
                    return False
                status_callback(f"Convertendo {volume_path.name}...",
                                indice / len(volumes))
                subpastas = sorted(d for d in volume_path.iterdir() if d.is_dir()
                                   and d.name != QUARENTENA_DIRNAME)
                pastas = [str(d) for d in subpastas] or [str(volume_path)]
                capa_local = next(
                    (str(f) for f in volume_path.iterdir()
                     if f.is_file() and f.name.lower().startswith("cover.")
                     and f.suffix.lower() in _EXTENSOES_PAGINA), None)
                capa_final = (MangaConverter.prepare_cover(capa_local, str(base), options)
                              if capa_local else None)
                numero_volume = extrair_numero_volume(volume_path.name)
                nome_saida = (nome_saida_padronizado(serie, volume=numero_volume)
                              if numero_volume is not None
                              else sanitizar_nome(f"{serie} - {volume_path.name}"))
                metadata = {"serie": serie, "volume": numero_volume,
                            "titulo": nome_saida, **extras}
                destino = str(caminho_seguro(base, nome_saida))
                self._convert_format(format_type, pastas, destino, capa_final,
                                     options, cover_source=capa_local,
                                     metadata=metadata)
            status_callback("Pronto", 1.0)
            return True
        except Exception as erro:
            logger.error("Erro na conversão local: %s", erro)
            status_callback("Erro na conversão", 1.0)
            return False

    def clear_cache(self, base_path, manga_title):
        """Apaga só o cache de capítulos/capas, mantendo os arquivos convertidos.

        O caminho passa por ``caminho_seguro``: título malicioso não faz o
        programa apagar nada fora da pasta base.
        """
        try:
            manga_path = caminho_seguro(base_path, manga_title)
        except ValueError as erro:
            logger.error("Limpeza de cache recusada: %s", erro)
            return
        if not manga_path.is_dir():
            return
        for item in manga_path.iterdir():
            try:
                if item.is_dir():
                    shutil.rmtree(item, onexc=self._force_remove)
                elif "cover_" in item.name:
                    item.unlink()
            except OSError as erro:
                logger.warning("Não consegui limpar %s: %s", item, erro)

    @staticmethod
    def _force_remove(func, path, _erro):
        """Remove o atributo somente-leitura e tenta de novo (Windows)."""
        os.chmod(path, stat.S_IWRITE)
        func(path)
