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

Revisão do núcleo pós-v1.3.0 (sem mudar essa semântica): download em
fluxo com teto de tamanho e gravação atômica (``.part``), validação que
rejeita imagem truncada, retry só no que pode melhorar (404 não repete;
429 respeita ``Retry-After``), cancelamento que interrompe também a
espera entre tentativas, ``sites.json`` validado entrada a entrada,
extração que enxerga ``srcset`` e contêiner que é a própria ``<img>``,
limpeza que não quarentena tira de webtoon, retomada que percebe
capítulo alterado no site, estimativa de tempo restante e conversão que
não é mais reportada como pronta quando falha.
"""

import concurrent.futures
import hashlib
import json
import math
import os
import random
import re
import shutil
import stat
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from io import BytesIO
from pathlib import Path
from statistics import median
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageFile
from requests.adapters import HTTPAdapter

from src.converters.manga_converter import MangaConverter
from src.core.config import (
    CONFIG_FILENAME,
    MANIFEST_FILENAME,
    QUARENTENA_DIRNAME,
    WEBTOON_ASPECT_RATIO_THRESHOLD,
    get_config_path,
    get_root_dir,
)
from src.core.logger import logger
from src.core.paths import caminho_seguro, nome_saida_padronizado, sanitizar_nome

# Cabeçalhos de navegador, para os sites entregarem a página completa.
# Sem "image/avif": o Pillow padrão não decodifica AVIF, então anunciar
# suporte fazia alguns CDNs entregarem AVIF e toda página era rejeitada
# na validação (e rebaixada à toa nas tentativas seguintes).
_CABECALHOS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "pt-PT,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

# Atributos onde os sites escondem a URL real da imagem (lazy-load).
_ATRIBUTOS_IMAGEM = (
    "data-src", "data-lazy-src", "data-original", "data-altsrc",
    "data-v-image", "data-cfsrc", "src",
)
_EXTENSOES_PAGINA = (".jpg", ".png", ".webp", ".jpeg")

# Tetos de tamanho: protegem a memória de resposta gigante/infinita sem
# barrar página legítima (tira de webtoon raramente passa de ~30 MB).
_TAMANHO_MAX_PAGINA = 64 * 1024 * 1024
_TAMANHO_MAX_HTML = 16 * 1024 * 1024
_TAMANHO_MAX_PREVIA = 32 * 1024 * 1024
# Acima disso a "imagem" é bomba de descompressão, não página de mangá
# (1000x60000 de webtoon são 60 Mpx; o teto é bem folgado).
_MAX_PIXELS = 300_000_000
_FORMATOS_IMAGEM = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF"}

# Status HTTP em que repetir pode adiantar; 404/403 e afins falham na hora.
_STATUS_REPETIVEIS = {408, 425, 429, 500, 502, 503, 504}
_ESPERA_MAXIMA_RETRY = 20.0  # teto do Retry-After/backoff, p/ não travar

# Manifesto incompleto mais velho que isso é reconferido no site na
# retomada: o capítulo pode ter ganhado/perdido páginas nesse meio-tempo.
_IDADE_MAXIMA_MANIFESTO = timedelta(hours=24)


class _ErroPermanente(ValueError):
    """Falha que repetir não resolve (ex.: página maior que o teto)."""


def normalizar_dominio(chave):
    """Normaliza uma chave do sites.json ou uma URL para o domínio puro.

    ``https://www.mangaorbit.com/cap/1`` e ``mangaorbit.com`` viram ambos
    ``mangaorbit.com`` — o arquivo antigo misturava os dois formatos.
    Credencial embutida, porta e ponto final também saem.
    """
    texto = str(chave or "").strip().lower()
    if "://" in texto:
        texto = urlparse(texto).netloc
    texto = texto.split("/")[0].rsplit("@", 1)[-1]
    if texto.startswith("["):  # IPv6 literal: [::1]:8080 -> ::1
        texto = texto[1:].split("]", 1)[0]
    else:
        texto = texto.split(":")[0]
    texto = texto.rstrip(".")
    return texto[4:] if texto.startswith("www.") else texto


def validar_links(linhas):
    """Valida os links colados: só http/https, sem credencial embutida.

    Devolve ``(validos, invalidos, duplicados)``: os links aceitos na
    ordem colada (duplicados removidos), quantas linhas não vazias foram
    rejeitadas e quantas eram repetidas. URL com usuário/senha embutidos
    (``https://user:senha@site/...``) é rejeitada para a credencial não
    vazar para logs, manifesto nem histórico. Aceita também um texto só
    com um link por linha. Link malformado (IPv6 quebrado, porta fora da
    faixa, espaço no domínio) conta como inválido, nunca levanta exceção.
    """
    if isinstance(linhas, str):
        linhas = linhas.splitlines()
    validos, vistos = [], set()
    invalidos = duplicados = 0
    for linha in linhas or []:
        url = str(linha or "").strip()
        if not url:
            continue
        try:
            partes = urlparse(url)
            # .port levanta ValueError se a porta estiver fora da faixa.
            _porta = partes.port
            dominio = partes.hostname
        except ValueError:
            invalidos += 1
            continue
        if (partes.scheme.lower() not in ("http", "https") or not dominio
                or partes.username or partes.password
                or any(c.isspace() or ord(c) < 0x20 for c in url)):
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


# ----------------------------------------------------------------------
# sites.json: validação entrada a entrada
# ----------------------------------------------------------------------
_DOMINIO_VALIDO = re.compile(
    r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")


def _seletor_valido(seletor):
    """True se o seletor CSS compila (sintaxe conferida de verdade)."""
    if not isinstance(seletor, str) or not seletor.strip():
        return False
    try:
        BeautifulSoup("", "html.parser").select(seletor)
        return True
    except Exception:
        return False


def validar_sites(bruto):
    """Valida o conteúdo do sites.json; devolve ``(sites, problemas)``.

    Entrada quebrada (domínio inválido, ``selectors`` que não é objeto,
    seletor CSS com sintaxe errada, domínio repetido após normalizar) é
    descartada e descrita em ``problemas`` em vez de derrubar o programa
    ou falhar só na hora de baixar. ``nome_capitulo`` inválido/ausente
    não condena o site: cai para ``title``. Nada aqui levanta exceção.
    """
    sites, problemas = {}, []
    if not isinstance(bruto, dict):
        return sites, ["o arquivo não contém um objeto {dominio: regras}"]
    for chave, regras in bruto.items():
        dominio = normalizar_dominio(chave)
        if dominio != "localhost" and not _DOMINIO_VALIDO.match(dominio):
            problemas.append(f"domínio inválido ignorado: {chave!r}")
            continue
        if dominio in sites:
            problemas.append(f"domínio repetido ignorado: {chave!r}")
            continue
        if not isinstance(regras, dict) or not isinstance(
                regras.get("selectors"), dict):
            problemas.append(f"{dominio}: falta o objeto 'selectors'")
            continue
        seletores = regras["selectors"]
        container = seletores.get("container_imagens")
        if not _seletor_valido(container):
            problemas.append(
                f"{dominio}: 'container_imagens' ausente ou inválido: "
                f"{container!r}")
            continue
        nome = seletores.get("nome_capitulo")
        if not _seletor_valido(nome):
            if nome is not None:
                problemas.append(
                    f"{dominio}: 'nome_capitulo' inválido ({nome!r}); "
                    "usando 'title'")
            nome = "title"
        sites[dominio] = {"selectors": {
            "container_imagens": container.strip(),
            "nome_capitulo": nome.strip(),
        }}
    return sites, problemas


def carregar_sites(caminho):
    """Lê o sites.json devolvendo ``{dominio: regras}`` já normalizado.

    Arquivo ausente/JSON quebrado continua levantando (quem chama decide);
    conteúdo estruturalmente errado é filtrado por ``validar_sites`` com
    aviso no log, sem derrubar a abertura do programa.
    """
    with open(caminho, encoding="utf-8-sig") as arquivo:
        bruto = json.load(arquivo)
    sites, problemas = validar_sites(bruto)
    for problema in problemas:
        logger.warning("sites.json: %s", problema)
    return sites


# ----------------------------------------------------------------------
# Validação de imagem (inclusive truncada) sem estourar a memória
# ----------------------------------------------------------------------
# Serializa só a decodificação estrita da validação (ver _imagem_valida).
_TRAVA_CARGA_ESTRITA = threading.Lock()


def _imagem_valida(abrir):
    """True se ``abrir()`` entrega uma imagem íntegra e de tamanho são.

    ``verify()`` sozinho aceita JPEG truncado (só confere a estrutura);
    por isso depois decodificamos de verdade — em modo ``draft`` no JPEG,
    que decodifica reduzido e continua detectando o corte, sem alocar a
    tira de webtoon inteira. PNG/WebP gigantes ficam só no ``verify()``
    (que neles confere CRC/estrutura) para não alocar centenas de MB.
    """
    try:
        with abrir() as img:
            if img.format not in _FORMATOS_IMAGEM:
                return False
            largura, altura = img.size
            if largura <= 0 or altura <= 0:
                return False
            pixels = largura * altura
            if pixels > _MAX_PIXELS:
                logger.warning("Imagem recusada por tamanho absurdo: %sx%s",
                               largura, altura)
                return False
            formato = img.format
            img.verify()
        with abrir() as img:
            if formato == "JPEG" or pixels <= 60_000_000:
                img.draft("RGB", (512, 512))  # só o JPEG reduz de verdade
                # O conversor liga LOAD_TRUNCATED_IMAGES globalmente para
                # aproveitar página danificada na conversão; na validação
                # do download a regra é oposta (truncada não é pronta),
                # então desligamos só durante esta decodificação, com
                # trava para as threads de download não se atropelarem.
                with _TRAVA_CARGA_ESTRITA:
                    anterior = ImageFile.LOAD_TRUNCATED_IMAGES
                    ImageFile.LOAD_TRUNCATED_IMAGES = False
                    try:
                        img.load()
                    finally:
                        ImageFile.LOAD_TRUNCATED_IMAGES = anterior
        return True
    except Exception as erro:
        logger.debug("Conteúdo rejeitado por não ser imagem válida: %s", erro)
        return False


def validar_imagem_bytes(conteudo):
    """True se os bytes são uma imagem íntegra (não HTML de erro, nem truncada)."""
    if not conteudo:
        return False
    return _imagem_valida(lambda: Image.open(BytesIO(conteudo)))


def validar_imagem_arquivo(caminho):
    """Como ``validar_imagem_bytes``, mas lendo do disco (sem carregar tudo)."""
    caminho = Path(caminho)
    if not caminho.is_file() or caminho.stat().st_size == 0:
        return False
    return _imagem_valida(lambda: Image.open(caminho))


def extrair_numero_volume(texto):
    """Extrai o número de textos como 'Vol 01', 'Volume 3' ou 'v2'; senão None."""
    if not texto:
        return None
    achado = re.search(r"(?:vol(?:ume)?\.?|v)\s*(\d+)", str(texto), re.IGNORECASE)
    return int(achado.group(1)) if achado else None


def extrair_numero_capitulo(texto, padrao=None):
    """Número do capítulo de um título/URL, sem confundir ano nem volume.

    ``"Serie 2024 - Vol 2 Capítulo 5"`` é o capítulo 5 (não 2024);
    ``"Capítulo 10,5"`` é 10.5. Sem a palavra capítulo, usa o último
    número que não pareça ano. Sem número algum, devolve ``padrao``.
    """
    texto = str(texto or "")
    achado = re.search(
        r"(?:cap[íi]tulo|cap|chapter|ch|epis[óo]dio|ep)\b\.?\s*[-_ ]?\s*"
        r"(\d+(?:[.,]\d+)?)",
        texto, re.IGNORECASE)
    if achado:
        return float(achado.group(1).replace(",", "."))
    numeros = [float(n.replace(",", "."))
               for n in re.findall(r"\d+(?:[.,]\d+)?", texto)]
    if not numeros:
        return padrao
    sem_ano = [n for n in numeros if not (1900 <= n <= 2099 and n == int(n))]
    return (sem_ano or numeros)[-1]


def formatar_duracao(segundos):
    """Duração legível para a interface: ``45s``, ``2min 05s``, ``1h 03min``."""
    try:
        total = max(0, int(round(float(segundos))))
    except (TypeError, ValueError):
        return "?"
    if total < 60:
        return f"{total}s"
    minutos, resto = divmod(total, 60)
    if minutos < 60:
        return f"{minutos}min {resto:02d}s"
    horas, minutos = divmod(minutos, 60)
    return f"{horas}h {minutos:02d}min"


def estimar_tempo_restante(concluidos, total, decorrido):
    """Segundos estimados para terminar, pelo ritmo médio até aqui.

    Devolve None quando ainda não há base para estimar (nada concluído)
    e 0 quando já terminou. É estimativa de interface, não promessa:
    capítulo em cache e capítulo grande distorcem a média.
    """
    if total <= 0 or concluidos >= total:
        return 0.0 if total > 0 else None
    if concluidos <= 0 or decorrido <= 0:
        return None
    return decorrido / concluidos * (total - concluidos)


# ----------------------------------------------------------------------
# Manifesto do capítulo (cache/retomada conferidos)
# ----------------------------------------------------------------------
def _nome_registro_valido(nome):
    """Nome de página aceitável num manifesto: só o nome, sem caminho.

    Manifesto adulterado/corrompido com ``../fora.jpg`` não pode fazer o
    cache conferir (nem a retomada mexer) em arquivo fora da pasta.
    """
    return (isinstance(nome, str) and bool(nome)
            and nome == Path(nome).name
            and "/" not in nome and "\\" not in nome
            and nome not in (MANIFEST_FILENAME, QUARENTENA_DIRNAME, ".", ".."))


def _registros_de_arquivos(pasta, nomes):
    """Registros {nome, tamanho} dos arquivos que existem em ``pasta``."""
    registros = []
    for nome in sorted(set(nomes or [])):
        if not _nome_registro_valido(nome):
            continue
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

    A gravação é atômica (temporário + substituição): cair no meio nunca
    deixa manifesto pela metade. ``atualizado_em`` permite à retomada
    saber se vale reconferir o capítulo no site.
    """
    pasta = Path(pasta_capitulo)
    pasta.mkdir(parents=True, exist_ok=True)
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
        "atualizado_em": datetime.now(timezone.utc).isoformat(),
    }
    fd, temporario = tempfile.mkstemp(
        dir=str(pasta), prefix=".manifesto-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
            json.dump(manifesto, arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, pasta / MANIFEST_FILENAME)
    except BaseException:
        try:
            os.unlink(temporario)
        except OSError:
            pass
        raise
    return manifesto


def manifesto_confere(pasta_capitulo):
    """True só se há manifesto completo e todos os arquivos batem em tamanho.

    Confere as páginas mantidas e também as removidas na quarentena: é
    isso que impede o cache de aceitar capítulo baixado pela metade e de
    rebaixar (ou ressuscitar) página removida de propósito. Registro
    duplicado ou página contada como mantida e removida ao mesmo tempo
    não confere (contagem inflada não vira capítulo completo).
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
    nomes = [item["nome"] for item in arquivos]
    nomes_removidas = [item["nome"] for item in removidas]
    if len(set(nomes)) != len(nomes) or len(set(nomes_removidas)) != len(nomes_removidas):
        return False
    if set(nomes) & set(nomes_removidas):
        return False
    if urls and len(arquivos) + len(removidas) != len(urls):
        return False
    for item in arquivos:
        caminho = pasta / item["nome"]
        if not caminho.is_file() or caminho.stat().st_size != item["tamanho"]:
            return False
    for item in removidas:
        caminho = pasta / QUARENTENA_DIRNAME / item["nome"]
        if not caminho.is_file() or caminho.stat().st_size != item["tamanho"]:
            return False
    return True


def _ler_manifesto(pasta_capitulo):
    """Manifesto gravado na pasta, já saneado, ou None se ausente/ilegível.

    Estrutura inesperada (item que não é objeto, nome com caminho,
    tamanho que não é número) é descartada item a item: manifesto
    corrompido vira "sem cache", nunca exceção nem caminho para fora.
    """
    caminho = Path(pasta_capitulo) / MANIFEST_FILENAME
    if not caminho.is_file():
        return None
    try:
        bruto = json.loads(caminho.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as erro:
        logger.warning("Manifesto ilegível em %s: %s", pasta_capitulo, erro)
        return None
    if not isinstance(bruto, dict):
        return None

    def registros(chave):
        saida, vistos = [], set()
        for item in bruto.get(chave) or []:
            if not isinstance(item, dict):
                continue
            nome, tamanho = item.get("nome"), item.get("tamanho")
            if (not _nome_registro_valido(nome) or nome in vistos
                    or not isinstance(tamanho, int)
                    or isinstance(tamanho, bool) or tamanho < 0):
                continue
            vistos.add(nome)
            saida.append({"nome": nome, "tamanho": tamanho})
        return saida

    urls = [u for u in (bruto.get("urls_esperadas") or [])
            if isinstance(u, str) and u]
    return {
        "urls_esperadas": urls,
        "arquivos": registros("arquivos"),
        "removidas": registros("removidas"),
        "completo": bruto.get("completo") is True,
        "atualizado_em": bruto.get("atualizado_em"),
    }


def _manifesto_desatualizado(manifesto):
    """True se o manifesto incompleto é velho o bastante p/ reconferir o site.

    Manifesto antigo (sem ``atualizado_em``) não é reconferido: mantém o
    comportamento de sempre para cache já existente.
    """
    bruto = (manifesto or {}).get("atualizado_em")
    if not isinstance(bruto, str):
        return False
    try:
        gravado = datetime.fromisoformat(bruto)
    except ValueError:
        return False
    if gravado.tzinfo is None:
        gravado = gravado.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - gravado > _IDADE_MAXIMA_MANIFESTO


class MangaEngine:
    """Analisa links, baixa capítulos com conferência e converte a fila."""

    def __init__(self, config_filename=CONFIG_FILENAME, tentativas=3,
                 espera_base=0.5, trabalhadores_download=8,
                 trabalhadores_analise=10,
                 tamanho_max_pagina=_TAMANHO_MAX_PAGINA):
        self.root_dir = get_root_dir()
        # No executável, aceita sites.json ao lado do .exe ou o embutido.
        self.config_path = get_config_path(config_filename)
        try:
            self.sites = carregar_sites(self.config_path)
        except (OSError, json.JSONDecodeError) as erro:
            logger.error("Não consegui carregar %s: %s", self.config_path, erro)
            self.sites = {}

        self.tentativas = max(1, tentativas)
        self.espera_base = max(0.0, espera_base)
        # Paralelismo com teto: página demais ao mesmo tempo no mesmo
        # site vira bloqueio/429, não velocidade.
        self.trabalhadores_download = max(1, min(16, trabalhadores_download))
        self.trabalhadores_analise = max(1, min(20, trabalhadores_analise))
        self.tamanho_max_pagina = max(1024 * 1024, tamanho_max_pagina)
        # Uma sessão por thread: reaproveita conexões sem compartilhar
        # estado entre threads (Session não é thread-safe). O registro
        # permite fechar todas de uma vez (fechar_sessoes).
        self._local = threading.local()
        self._sessoes = set()
        self._sessoes_lock = threading.Lock()
        logger.info("MangaEngine pronto (%s sites configurados).", len(self.sites))

    # getattr com padrão nos parâmetros: testes e código antigo montam o
    # engine sem passar pelo __init__ completo.
    def _param(self, nome, padrao):
        return getattr(self, nome, padrao)

    def _session(self):
        """Sessão HTTP da thread atual, criada na primeira utilização."""
        if not hasattr(self, "_local"):
            self._local = threading.local()
        sessao = getattr(self._local, "sessao", None)
        if sessao is None:
            sessao = requests.Session()
            sessao.headers.update(_CABECALHOS)
            # Pool dimensionado para o paralelismo usado; retry é nosso
            # (com validação e cancelamento), não do adaptador.
            adaptador = HTTPAdapter(pool_connections=4, pool_maxsize=16,
                                    max_retries=0)
            sessao.mount("http://", adaptador)
            sessao.mount("https://", adaptador)
            self._local.sessao = sessao
            if not hasattr(self, "_sessoes_lock"):
                self._sessoes_lock = threading.Lock()
                self._sessoes = set()
            with self._sessoes_lock:
                self._sessoes.add(sessao)
        return sessao

    def fechar_sessoes(self):
        """Fecha todas as sessões HTTP abertas (conexões devolvidas)."""
        if not hasattr(self, "_sessoes_lock"):
            self._sessoes_lock = threading.Lock()
            self._sessoes = set()
        with self._sessoes_lock:
            sessoes = list(self._sessoes)
            self._sessoes.clear()
        for sessao in sessoes:
            try:
                sessao.close()
            except Exception as erro:  # fechar nunca pode derrubar quem chama
                logger.debug("Erro ao fechar sessão HTTP: %s", erro)
        if hasattr(self, "_local"):
            self._local.sessao = None

    # Compatibilidade/uso com "with MangaEngine() as engine:".
    close = fechar_sessoes

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.fechar_sessoes()
        return False

    def _get(self, url, **kwargs):
        """GET com timeout padrão e raise_for_status (erro HTTP vira exceção).

        Quem chama é dono da resposta e deve fechá-la (``with``); no erro
        HTTP ela já sai fechada daqui, para a conexão voltar ao pool em
        vez de ficar pendurada até o coletor de lixo passar.
        """
        kwargs.setdefault("timeout", 15)
        resposta = self._session().get(url, **kwargs)
        try:
            resposta.raise_for_status()
        except BaseException:
            resposta.close()
            raise
        return resposta

    def _baixar_bytes(self, url, limite, **kwargs):
        """Baixa o corpo inteiro com teto de tamanho (HTML, prévia).

        Em fluxo, abortando ao passar do limite: página de erro gigante
        ou resposta infinita não estoura a memória do programa.
        """
        kwargs.setdefault("stream", True)
        with self._get(url, **kwargs) as resposta:
            declarado = resposta.headers.get("Content-Length")
            if declarado and declarado.isdigit() and int(declarado) > limite:
                raise _ErroPermanente(
                    f"resposta de {declarado} bytes acima do limite de {limite}")
            partes, total = [], 0
            for pedaco in resposta.iter_content(chunk_size=64 * 1024):
                if not pedaco:
                    continue
                total += len(pedaco)
                if total > limite:
                    raise _ErroPermanente(
                        f"resposta acima do limite de {limite} bytes")
                partes.append(pedaco)
            return b"".join(partes)

    def get_preview_image(self, url):
        """Baixa uma imagem de prévia; devolve None se não for imagem válida.

        A imagem devolvida já vem decodificada e destacada do buffer de
        rede: quem recebe pode usá-la e fechá-la sem depender de arquivo
        ou conexão abertos.
        """
        try:
            conteudo = self._baixar_bytes(url, _TAMANHO_MAX_PREVIA, timeout=10)
        except (requests.RequestException, ValueError) as erro:
            logger.warning("Não consegui baixar a prévia %s: %s", url, erro)
            return None
        if not validar_imagem_bytes(conteudo):
            logger.warning("Prévia não é imagem válida: %s", url)
            return None
        with Image.open(BytesIO(conteudo)) as img:
            img.load()
            return img.copy()

    # ------------------------------------------------------------------
    # Análise dos links colados pelo usuário
    # ------------------------------------------------------------------
    @staticmethod
    def _imagens_do_seletor(sopa, seletor):
        """Tags <img> do seletor, incluindo quando ele aponta para a <img>.

        Há site configurado cujo contêiner é a própria imagem
        (``img.lazyloaded``): procurar <img> *dentro* dela não acha nada
        e o capítulo vinha vazio. Aqui cada elemento casado contribui com
        ele mesmo (se for imagem) ou com as imagens descendentes, sem
        repetir elemento.
        """
        imagens, vistos = [], set()
        try:
            elementos = sopa.select(seletor)
        except Exception as erro:  # seletor já validado; defesa extra
            logger.warning("Seletor inválido %r: %s", seletor, erro)
            return imagens
        for elemento in elementos:
            candidatas = [elemento] if elemento.name == "img" \
                else elemento.select("img")
            for img in candidatas:
                if id(img) not in vistos:
                    vistos.add(id(img))
                    imagens.append(img)
        return imagens

    def _regras_do_dominio(self, dominio, url_exemplo, mensagens,
                           cache_html=None):
        """Regras do domínio: direto do sites.json ou por detecção automática."""
        if dominio in self.sites:
            return self.sites[dominio]
        # Detecção automática: testa os seletores conhecidos na página real.
        try:
            conteudo = self._baixar_bytes(url_exemplo, _TAMANHO_MAX_HTML,
                                          timeout=10)
        except (requests.RequestException, ValueError) as erro:
            logger.error("Erro ao detectar o site %s: %s", dominio, erro)
            return None
        if cache_html is not None:
            # A página de exemplo não é baixada de novo na análise dela.
            cache_html[url_exemplo] = conteudo
        sopa = BeautifulSoup(conteudo, "html.parser")
        for regras in self.sites.values():
            seletores = regras.get("selectors", {})
            container_sel = seletores.get("container_imagens")
            if not container_sel:
                continue
            if self._imagens_do_seletor(sopa, container_sel):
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
        requisição, e a mensagem final diz quantos foram ignorados. Um
        link que falha no meio não derruba a análise dos outros, e
        capítulos com o mesmo número ganham pastas distintas
        (``Cap_005``, ``Cap_005_2``) em vez de um sobrescrever o outro.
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
        exemplos, cache_html = {}, {}
        for url in urls:
            exemplos.setdefault(normalizar_dominio(url), url)
        # Domínio desconhecido exige baixar a página de exemplo; com
        # vários domínios isso vai em paralelo, não um timeout por vez.
        regras_por_dominio = {}
        if len(exemplos) == 1:
            dominio, exemplo = next(iter(exemplos.items()))
            regras_por_dominio[dominio] = self._regras_do_dominio(
                dominio, exemplo, mensagens, cache_html)
        elif exemplos:
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(10, len(exemplos))) as executor:
                futuros = {
                    executor.submit(self._regras_do_dominio, dominio,
                                    exemplo, mensagens, cache_html): dominio
                    for dominio, exemplo in exemplos.items()
                }
                for futuro in concurrent.futures.as_completed(futuros):
                    try:
                        regras_por_dominio[futuros[futuro]] = futuro.result()
                    except Exception as erro:
                        logger.exception("Erro detectando site: %s", erro)
                        regras_por_dominio[futuros[futuro]] = None

        def processar(indice, url):
            regras = regras_por_dominio.get(normalizar_dominio(url))
            if not regras:
                logger.warning("Site sem suporte, link ignorado: %s", url)
                return None
            nome = None
            seletor_nome = regras["selectors"].get("nome_capitulo", "title")
            try:
                conteudo = cache_html.get(url)
                if conteudo is None:
                    conteudo = self._baixar_bytes(
                        url, _TAMANHO_MAX_HTML, timeout=10)
                sopa = BeautifulSoup(conteudo, "html.parser")
                elemento = sopa.select_one(seletor_nome)
                if elemento:
                    nome = re.sub(r"\s+", " ",
                                  elemento.get_text(" ", strip=True)).strip()
            except (requests.RequestException, ValueError) as erro:
                logger.warning("Não consegui ler o título de %s: %s", url, erro)
            numero = extrair_numero_capitulo(nome) if nome else None
            if numero is None:
                numero = extrair_numero_capitulo(url, padrao=float(indice + 1))
            if not nome:
                nome = f"Capítulo {numero:g}"
            return {
                "name": nome[:200],
                "folder": sanitizar_nome(
                    f"Cap_{numero:03.0f}" if numero == int(numero)
                    else f"Cap_{numero:06.2f}".rstrip("0")),
                "url": url,
                "num": numero,
                "rules": regras,
            }

        capitulos, falhas = [], 0
        trabalhadores = max(1, min(
            self._param("trabalhadores_analise", 10), len(urls)))
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=trabalhadores) as executor:
            futuros = [executor.submit(processar, i, url)
                       for i, url in enumerate(urls)]
            for futuro in concurrent.futures.as_completed(futuros):
                try:
                    resultado = futuro.result()
                except Exception as erro:
                    # Um link problemático não pode derrubar os demais;
                    # o erro fica no log e contado na mensagem final.
                    falhas += 1
                    logger.exception("Erro analisando link: %s", erro)
                    continue
                if resultado:
                    capitulos.append(resultado)
        if falhas:
            mensagens.append(f"{falhas} link(s) com erro ignorado(s). ")

        if not capitulos:
            logger.warning("Nenhum link de site suportado foi encontrado.")
            return None, None, ("".join(mensagens)
                                + "Nenhum link de site suportado foi encontrado.")
        capitulos.sort(key=lambda capitulo: capitulo["num"])
        # Pastas únicas: mesmo número (espelho, republicação) não pode
        # fazer dois capítulos dividirem pasta/manifesto.
        usadas = set()
        for capitulo in capitulos:
            pasta, contador = capitulo["folder"], 2
            while pasta in usadas:
                pasta = f"{capitulo['folder']}_{contador}"
                contador += 1
            capitulo["folder"] = pasta
            usadas.add(pasta)
        return info, capitulos, ("OK" if not mensagens else "".join(mensagens))

    # ------------------------------------------------------------------
    # Limpeza de páginas suspeitas (quarentena, nunca exclusão)
    # ------------------------------------------------------------------
    def clean_chapter_images(self, chapter_path):
        """Move páginas suspeitas para ``_removidas/`` e devolve os nomes movidos.

        Mesma heurística do original (arquivo minúsculo; primeira/última
        página muito diferente das vizinhas), mas nada é apagado: se a
        heurística errar, a página continua recuperável na quarentena.
        Diferença de altura só conta quando é grande (>15%): 1 pixel de
        diferença entre scans não é propaganda. Em capítulo de webtoon
        (tiras longas de alturas variadas por natureza) a heurística de
        primeira/última é desligada — ela quarentenava página de verdade.
        """
        pasta = Path(chapter_path)
        if not pasta.is_dir():
            return []
        movidas = []

        def mesmo_conteudo(a, b):
            try:
                if a.stat().st_size != b.stat().st_size:
                    return False
                def resumo(caminho):
                    digest = hashlib.sha256()
                    with open(caminho, "rb") as arquivo:
                        for pedaco in iter(lambda: arquivo.read(256 * 1024), b""):
                            digest.update(pedaco)
                    return digest.digest()
                return resumo(a) == resumo(b)
            except OSError:
                return False

        def quarentenar(caminho, motivo):
            destino_dir = pasta / QUARENTENA_DIRNAME
            try:
                destino_dir.mkdir(exist_ok=True)
                destino = destino_dir / caminho.name
                if destino.exists() and mesmo_conteudo(caminho, destino):
                    # Cópia idêntica já está na quarentena: remover a
                    # duplicata não perde conteúdo nenhum.
                    caminho.unlink()
                    movidas.append(caminho.name)
                    logger.info("Página já estava na quarentena (%s): %s",
                                motivo, caminho.name)
                    return
                contador = 1
                while destino.exists():
                    destino = destino_dir / f"{caminho.stem}_{contador}{caminho.suffix}"
                    contador += 1
                shutil.move(str(caminho), str(destino))
            except OSError as erro:
                logger.warning("Não consegui quarentenar %s: %s", caminho, erro)
                return
            movidas.append(destino.name)
            logger.info("Página em quarentena (%s): %s", motivo, destino.name)

        def listar():
            try:
                return sorted(
                    f for f in pasta.iterdir()
                    if f.is_file() and f.suffix.lower() in _EXTENSOES_PAGINA)
            except OSError:
                return []

        for arquivo in listar():
            try:
                tamanho = arquivo.stat().st_size
            except OSError:
                continue
            if tamanho <= 15360:
                quarentenar(arquivo, "arquivo muito pequeno, provável banner/ícone")

        arquivos = listar()
        if len(arquivos) < 5:
            return movidas

        # Webtoon: proporção mediana de tira longa desliga a heurística
        # de altura/cores (as tiras variam de altura naturalmente).
        proporcoes = []
        for arquivo in arquivos:
            try:
                with Image.open(arquivo) as img:
                    if img.width:
                        proporcoes.append(img.height / img.width)
            except Exception:
                continue
        if proporcoes and median(proporcoes) >= WEBTOON_ASPECT_RATIO_THRESHOLD:
            logger.debug("Capítulo webtoon: limpeza só por arquivo minúsculo.")
            return movidas

        def riqueza_de_cores(caminho):
            """Quantidade de tons numa miniatura (barato e comparável)."""
            with Image.open(caminho) as img:
                img.draft("L", (160, 160))
                miniatura = img.convert("L")
                miniatura.thumbnail((160, 160))
                return len(miniatura.getcolors(maxcolors=100000) or [])

        def suspeita(caminho, vizinha):
            """True se a página destoa da vizinha em altura ou riqueza de cores."""
            try:
                with Image.open(caminho) as img, Image.open(vizinha) as viz:
                    altura, altura_viz = img.height, viz.height
                if altura_viz and abs(altura - altura_viz) / altura_viz > 0.15:
                    return True
                cores = riqueza_de_cores(caminho)
                cores_viz = riqueza_de_cores(vizinha)
                return cores_viz > 0 and cores < cores_viz * 0.4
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
    @staticmethod
    def _url_da_imagem(img, base_url):
        """URL real de uma <img>: lazy-load, srcset (maior) ou src comum."""
        for atributo in _ATRIBUTOS_IMAGEM:
            valor = img.get(atributo)
            if valor and valor.strip() and not valor.strip().lower().startswith(
                    ("data:", "blob:", "javascript:")):
                return urljoin(base_url, valor.strip())
        # srcset: escolhe a maior largura declarada (melhor resolução).
        for atributo in ("data-srcset", "srcset"):
            valor = img.get(atributo)
            if not valor:
                continue
            melhor, maior = None, -1.0
            for candidato in valor.split(","):
                partes = candidato.strip().split()
                if not partes or partes[0].lower().startswith("data:"):
                    continue
                largura = 0.0
                if len(partes) > 1:
                    descritor = partes[1].lower()
                    try:
                        largura = float(descritor.rstrip("wx"))
                    except ValueError:
                        largura = 0.0
                if largura >= maior:
                    melhor, maior = partes[0], largura
            if melhor:
                return urljoin(base_url, melhor)
        return None

    def _urls_das_imagens(self, imagens, base_url):
        urls = []
        for img in imagens:
            url = self._url_da_imagem(img, base_url)
            if url:
                urls.append(url)
        return urls

    def _extrair_urls_imagens(self, item):
        """URLs das páginas do capítulo, pelas três estratégias conhecidas.

        Ordem: conteúdo dinâmico HTMX; imagens do contêiner configurado
        (inclusive ``srcset`` e contêiner que é a própria ``<img>``); e,
        só se o contêiner render quase nada, URLs de imagem dentro de
        scripts JSON. URL final precisa ser http/https sem credencial —
        é ela que vai para o manifesto.
        """
        conteudo = self._baixar_bytes(item["url"], _TAMANHO_MAX_HTML,
                                      timeout=15)
        sopa = BeautifulSoup(conteudo, "html.parser")
        seletor = item["rules"]["selectors"]["container_imagens"]
        try:
            container = sopa.select_one(seletor)
        except Exception:
            container = None
        urls = []

        # Estratégia 1: conteúdo dinâmico via HTMX (hx-get / endpoint /images).
        url_dinamica = None
        if container is not None and container.has_attr("hx-get"):
            url_dinamica = urljoin(item["url"], container.get("hx-get"))
        elif "weebcentral.com" in item["url"]:
            url_dinamica = item["url"].rstrip("/") + "/images"
        if url_dinamica:
            try:
                dinamica = self._baixar_bytes(
                    url_dinamica, _TAMANHO_MAX_HTML,
                    headers={"HX-Request": "true", "Referer": item["url"]},
                    timeout=15)
                sopa_dinamica = BeautifulSoup(dinamica, "html.parser")
                urls = self._urls_das_imagens(
                    sopa_dinamica.select("img"), item["url"])
            except (requests.RequestException, ValueError) as erro:
                logger.warning("Estratégia HTMX falhou em %s: %s", item["url"], erro)

        # Estratégia 2: varredura das tags <img> do contêiner configurado.
        if not urls:
            urls = self._urls_das_imagens(
                self._imagens_do_seletor(sopa, seletor), item["url"])

        # Estratégia 3: URLs de imagem dentro de scripts JSON da página.
        # Só entra se o contêiner rendeu menos de 2 páginas e o script
        # rende mais (script também traz capa/recomendação, por isso não
        # passa na frente do contêiner).
        if len(urls) < 2:
            do_script = []
            for script in sopa.find_all("script"):
                if not script.string or len(script.string) > 4 * 1024 * 1024:
                    continue
                texto = script.string.replace("\\/", "/")
                do_script.extend(re.findall(
                    r"""["'](https?://[^\s<>"']+?\.(?:jpg|jpeg|png|webp|gif|avif)(?:\?[^\s<>"']*)?)["']""",
                    texto, re.IGNORECASE))
            if len(do_script) > len(urls):
                urls = do_script

        # Filtra e deduplica preservando a ordem (URL repetida = página
        # repetida). Credencial embutida não entra: iria para o manifesto.
        limpas, vistas = [], set()
        for url in urls:
            try:
                partes = urlparse(url)
            except ValueError:
                continue
            if (partes.scheme.lower() not in ("http", "https")
                    or not partes.hostname or partes.username
                    or partes.password or url in vistas):
                continue
            vistas.add(url)
            limpas.append(url)
        return limpas

    def _espera_retry(self, tentativa, erro):
        """Segundos até a próxima tentativa: Retry-After ou backoff+jitter."""
        resposta = getattr(erro, "response", None)
        cabecalho = None
        if resposta is not None:
            try:
                cabecalho = resposta.headers.get("Retry-After")
            except Exception:
                cabecalho = None
        if cabecalho:
            try:
                return min(_ESPERA_MAXIMA_RETRY, max(0.0, float(cabecalho)))
            except ValueError:
                try:
                    quando = parsedate_to_datetime(cabecalho)
                    if quando is not None:
                        if quando.tzinfo is None:
                            quando = quando.replace(tzinfo=timezone.utc)
                        segundos = (quando - datetime.now(timezone.utc)).total_seconds()
                        return min(_ESPERA_MAXIMA_RETRY, max(0.0, segundos))
                except (TypeError, ValueError):
                    pass
        base = self._param("espera_base", 0.5) * (2 ** (tentativa - 1))
        # Jitter evita as 8 threads voltarem todas no mesmo instante
        # contra um site que acabou de limitar (429).
        return min(_ESPERA_MAXIMA_RETRY, base + random.uniform(0, base * 0.25))

    def _save_image_file(self, url, path, referer_url=None, cancel_event=None):
        """Baixa uma página com retry/backoff e validação de imagem.

        Baixa em fluxo para ``<destino>.part`` com teto de tamanho (a
        página nunca mora inteira na memória, e capítulo grande não
        multiplica o consumo pelas threads), valida o arquivo em disco e
        só então o promove ao nome final com troca atômica: cancelar ou
        cair no meio nunca deixa página truncada com nome de pronta.
        Erro que repetir não resolve (404, página acima do teto) falha na
        hora; 429/5xx repetem respeitando ``Retry-After``. O
        cancelamento interrompe a transferência e a espera do retry.
        """
        destino = Path(path)
        parcial = destino.with_name(destino.name + ".part")
        cabecalhos = {"Referer": referer_url} if referer_url else {}
        limite = self._param("tamanho_max_pagina", _TAMANHO_MAX_PAGINA)
        tentativas = max(1, self._param("tentativas", 3))
        ultimo_erro = None

        def cancelado():
            return cancel_event is not None and cancel_event.is_set()

        for tentativa in range(1, tentativas + 1):
            if cancelado():
                return False
            promovido = False
            try:
                destino.parent.mkdir(parents=True, exist_ok=True)
                with self._get(url, headers=cabecalhos, timeout=15,
                               stream=True) as resposta:
                    declarado = resposta.headers.get("Content-Length")
                    if (declarado and declarado.isdigit()
                            and int(declarado) > limite):
                        raise _ErroPermanente(
                            f"página de {declarado} bytes acima do limite "
                            f"de {limite}")
                    total = 0
                    with open(parcial, "wb") as arquivo:
                        for pedaco in resposta.iter_content(
                                chunk_size=256 * 1024):
                            if cancelado():
                                raise _ErroPermanente("download cancelado")
                            if not pedaco:
                                continue
                            total += len(pedaco)
                            if total > limite:
                                raise _ErroPermanente(
                                    f"página acima do limite de {limite} bytes")
                            arquivo.write(pedaco)
                if not validar_imagem_arquivo(parcial):
                    raise ValueError("conteúdo baixado não é uma imagem válida")
                os.replace(parcial, destino)
                promovido = True
                return True
            except _ErroPermanente as erro:
                ultimo_erro = erro
                break  # repetir não adianta (ou foi cancelamento)
            except requests.HTTPError as erro:
                ultimo_erro = erro
                status = getattr(getattr(erro, "response", None),
                                 "status_code", None)
                if status is not None and status not in _STATUS_REPETIVEIS:
                    break
            except (requests.RequestException, ValueError, OSError) as erro:
                ultimo_erro = erro
            finally:
                # .part de tentativa que não virou página não fica para trás.
                if not promovido:
                    try:
                        parcial.unlink(missing_ok=True)
                    except OSError:
                        pass
            if tentativa < tentativas and not cancelado():
                espera = self._espera_retry(tentativa, ultimo_erro)
                logger.warning(
                    "Falha ao baixar %s (tentativa %s/%s): %s. "
                    "Nova tentativa em %.1fs.",
                    url, tentativa, tentativas, ultimo_erro, espera)
                if cancel_event is not None:
                    if cancel_event.wait(espera):
                        return False
                elif espera > 0:
                    time.sleep(espera)
        if not cancelado():
            logger.error("Desisti de baixar %s após %s tentativas: %s",
                         url, tentativas, ultimo_erro)
        return False

    def _reconciliar_urls(self, item, pasta, urls_antigas,
                          ja_mantidas, ja_removidas):
        """Reconferência do capítulo no site para manifesto velho/incompleto.

        Se a lista de páginas mudou desde a tentativa anterior, as
        páginas já em disco são remapeadas **pela URL** (não pela
        posição): página que mudou de lugar é renomeada, página nova
        entra como pendente e página que sumiu do site deixa de contar.
        Qualquer falha na reconferência mantém a lista antiga.
        Devolve ``(urls, ja_mantidas, ja_removidas)``.
        """
        try:
            novas = self._extrair_urls_imagens(item)
        except Exception as erro:
            logger.warning("Reconferência do capítulo falhou (%s); "
                           "retomando pelo manifesto.", erro)
            return urls_antigas, ja_mantidas, ja_removidas
        if not novas or novas == urls_antigas:
            return urls_antigas, ja_mantidas, ja_removidas
        logger.info("Capítulo mudou no site (%s -> %s páginas); "
                    "remapeando o que já estava baixado.",
                    len(urls_antigas), len(novas))
        nome_antigo = {url: f"{i:04d}.jpg"
                       for i, url in enumerate(urls_antigas, 1)}
        movimentos = []  # (pasta_origem, nome_velho, nome_novo)
        novas_mantidas, novas_removidas = set(), set()
        for indice, url in enumerate(novas, 1):
            nome_novo = f"{indice:04d}.jpg"
            nome_velho = nome_antigo.get(url)
            if nome_velho in ja_mantidas:
                movimentos.append((pasta, nome_velho, nome_novo))
                novas_mantidas.add(nome_novo)
            elif nome_velho in ja_removidas:
                movimentos.append((pasta / QUARENTENA_DIRNAME,
                                   nome_velho, nome_novo))
                novas_removidas.add(nome_novo)
        # Renomeação em duas fases: o destino de um movimento pode ser a
        # origem de outro (páginas trocaram de lugar).
        temporarios = []
        try:
            for diretorio, velho, novo in movimentos:
                if velho == novo:
                    continue
                temporario = diretorio / f".remap-{novo}"
                os.replace(diretorio / velho, temporario)
                temporarios.append((diretorio, temporario, novo))
            for diretorio, temporario, novo in temporarios:
                os.replace(temporario, diretorio / novo)
        except OSError as erro:
            logger.warning("Remapeamento falhou (%s); retomando pelo "
                           "manifesto antigo.", erro)
            # Tenta desfazer o que já foi para o temporário.
            for diretorio, temporario, novo in temporarios:
                try:
                    if temporario.exists() and not (diretorio / novo).exists():
                        os.replace(temporario, diretorio / novo)
                except OSError:
                    pass
            return urls_antigas, ja_mantidas, ja_removidas
        return novas, novas_mantidas, novas_removidas

    @staticmethod
    def _quarentenar_obsoletas(pasta, nomes_esperados):
        """Tira da pasta página numerada que não é mais do capítulo.

        Capítulo que encolheu no site (ou tentativa antiga mais longa)
        deixava ``0007.jpg`` esquecido, e o conversor — que lê a pasta
        inteira — incluía a página fantasma no arquivo final. Obsoleta
        vai para a quarentena (nada é apagado); resto ``.part`` de
        download interrompido é removido.
        """
        esperados = set(nomes_esperados)
        try:
            arquivos = list(pasta.iterdir())
        except OSError:
            return
        for arquivo in arquivos:
            try:
                if arquivo.is_file() and arquivo.name.endswith(".part"):
                    arquivo.unlink()
                elif (arquivo.is_file()
                      and re.fullmatch(r"\d{4}\.jpg", arquivo.name)
                      and arquivo.name not in esperados):
                    destino_dir = pasta / QUARENTENA_DIRNAME
                    destino_dir.mkdir(exist_ok=True)
                    destino = destino_dir / arquivo.name
                    contador = 1
                    while destino.exists():
                        destino = destino_dir / f"{arquivo.stem}_antiga{contador}.jpg"
                        contador += 1
                    shutil.move(str(arquivo), str(destino))
                    logger.info("Página obsoleta em quarentena: %s/%s",
                                pasta.name, arquivo.name)
            except OSError as erro:
                logger.warning("Não consegui limpar obsoleta %s: %s",
                               arquivo, erro)

    def _baixar_capitulo(self, item, pasta_capitulo, cancel_event=None,
                         progresso_callback=None):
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
        Manifesto incompleto e velho (>24h) é reconferido no site, para
        capítulo que mudou não retomar com a lista errada. Com
        ``cancel_event`` acionado, para entre páginas (e dentro da página
        em andamento), grava o manifesto parcial (nunca marca completo) e
        devolve a contagem do que concluiu. ``progresso_callback`` recebe
        ``(concluidas, total)`` a cada página, para a interface mostrar
        andamento/estimativa sem esperar o capítulo inteiro.
        """
        pasta = Path(pasta_capitulo)
        pasta.mkdir(parents=True, exist_ok=True)

        def resultado(mantidas, removidas, falhas, total):
            return {"mantidas": mantidas, "removidas": removidas,
                    "falhas": falhas, "total": total}

        def avisar_progresso(concluidas, total):
            if progresso_callback is None:
                return
            try:
                progresso_callback(concluidas, total)
            except Exception as erro:  # interface fechada não para o download
                logger.debug("progresso_callback falhou: %s", erro)

        if manifesto_confere(pasta):
            manifesto = _ler_manifesto(pasta)
            mantidas = len(manifesto.get("arquivos", []))
            removidas = len(manifesto.get("removidas", []))
            total = len(manifesto.get("urls_esperadas", [])) or mantidas + removidas
            self._quarentenar_obsoletas(
                pasta, [f"{i:04d}.jpg" for i in range(1, total + 1)])
            logger.info("Capítulo reaproveitado do cache (manifesto confere): %s", pasta.name)
            avisar_progresso(total, total)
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
            nome = registro["nome"]
            arquivo = pasta / nome
            if arquivo.is_file() and arquivo.stat().st_size == registro["tamanho"]:
                ja_mantidas.add(nome)
        ja_removidas = set()
        for registro in anterior.get("removidas", []):
            nome = registro["nome"]
            arquivo = pasta / QUARENTENA_DIRNAME / nome
            if arquivo.is_file() and arquivo.stat().st_size == registro["tamanho"]:
                ja_removidas.add(nome)

        if urls and _manifesto_desatualizado(anterior) and not cancelado():
            urls, ja_mantidas, ja_removidas = self._reconciliar_urls(
                item, pasta, urls, ja_mantidas, ja_removidas)

        if not urls:
            if cancelado():
                return resultado(0, 0, 0, 0)
            try:
                urls = self._extrair_urls_imagens(item)
            except Exception as erro:
                logger.error("Não consegui ler as páginas de %s: %s",
                             item.get("url"), erro)
                return resultado(0, 0, 0, 0)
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
        concluidas = len(urls) - len(pendentes)
        avisar_progresso(concluidas, len(urls))

        if pendentes and not cancelado():
            # Baixa em paralelo e CONFERE o resultado de cada future.
            trabalhadores = max(1, min(
                self._param("trabalhadores_download", 8), len(pendentes)))
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=trabalhadores) as executor:
                futuros = {
                    executor.submit(
                        self._save_image_file, url,
                        str(pasta / nome), item["url"],
                        cancel_event=cancel_event): nome
                    for url, nome in pendentes
                }
                for futuro in concurrent.futures.as_completed(futuros):
                    nome = futuros[futuro]
                    try:
                        resultados[nome] = bool(futuro.result())
                    except Exception as erro:
                        logger.error("Erro inesperado baixando %s: %s", nome, erro)
                        resultados[nome] = False
                    concluidas += 1
                    avisar_progresso(concluidas, len(urls))
                    if cancelado():
                        # Não inicia o que ainda não começou; o que já está
                        # em andamento percebe o cancelamento e para.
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
        # entra em "removidas", sem virar capítulo incompleto. Só conta
        # página que faz parte deste download (arquivo velho esquecido na
        # pasta, quarentenado junto, não infla a contagem).
        self._quarentenar_obsoletas(pasta, nomes)
        try:
            movidas_brutas = self.clean_chapter_images(pasta)
        except Exception as erro:
            logger.warning("Limpeza de páginas falhou em %s: %s", pasta.name, erro)
            movidas_brutas = []
        movidas = set()
        for nome_movido in movidas_brutas:
            if nome_movido in baixadas:
                movidas.add(nome_movido)
            else:
                # Quarentena já tinha o nome e a cópia nova ganhou
                # sufixo (0001_1.jpg): a página original é a 0001.jpg.
                achado = re.match(r"(.+)_\d+(\.[^.]+)$", nome_movido)
                if achado:
                    original = achado.group(1) + achado.group(2)
                    if original in baixadas:
                        movidas.add(original)
        removidas = ja_removidas | movidas
        mantidas = [nome for nome in baixadas
                    if nome not in removidas and (pasta / nome).is_file()]
        falhas = max(0, len(urls) - len(mantidas) - len(removidas))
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
    @staticmethod
    def _normalizar_fila(queue):
        """Itens da fila com os campos mínimos garantidos; inválidos fora.

        Item sem URL não tem o que baixar e é ignorado com aviso; pasta,
        número, nome e id da interface ganham padrão derivado em vez de
        derrubar a fila inteira com KeyError no meio do lote.
        """
        itens, ignorados = [], 0
        for indice, item in enumerate(queue or []):
            if not isinstance(item, dict) or not item.get("url"):
                ignorados += 1
                logger.warning("Item da fila ignorado (sem URL): %r", item)
                continue
            item = dict(item)
            numero = item.get("num")
            if not isinstance(numero, (int, float)) or isinstance(numero, bool) \
                    or not math.isfinite(numero) or numero < 0:
                numero = extrair_numero_capitulo(
                    item.get("name") or item["url"], padrao=float(indice + 1))
            item["num"] = float(numero)
            item["name"] = str(item.get("name") or f"Capítulo {numero:g}")
            item["folder"] = sanitizar_nome(
                item.get("folder") or f"Cap_{numero:03g}")
            item.setdefault("gui_id", indice)
            item.setdefault("vol", None)
            item.setdefault("cover", None)
            item.setdefault("rules", {"selectors": {}})
            itens.append(item)
        return itens, ignorados

    def download_queue(self, queue, base_path, format_type, status_callback,
                       manga_title, options, cancel_event=None,
                       metadata_extra=None, progresso_callback=None):
        """Processa a fila e devolve o resumo da execução.

        O status de cada capítulo reporta a contagem real de páginas:
        ``Pronto (12 páginas)``, ``Pronto (11 páginas • 1 removida)``,
        ``Incompleto (10/12)`` ou ``Cancelado (5/12)`` — nunca um
        "pronto" genérico escondendo página faltante. Página removida de
        propósito pela limpeza não é incompleto; incompleto é só falta
        real de download. O resumo traz ``paginas_removidas`` com o total
        removido intencionalmente, ``arquivos_gerados``/
        ``conversoes_falhas`` (conversão que falha não passa por pronta)
        e ``tempo_segundos``. Durante o lote, o status de "Baixando..."
        carrega a estimativa de tempo restante quando já há ritmo médio.
        Com ``cancel_event`` acionado, para entre capítulos (e entre
        páginas, dentro do capítulo), não gera arquivo final do volume
        interrompido e o resumo traz quantos capítulos concluíram antes
        do cancelamento. ``metadata_extra`` leva autor/gênero/ano
        opcionais aos metadados. ``progresso_callback`` (opcional) recebe
        ``(item, concluidas, total)`` a cada página baixada.
        """
        inicio = time.monotonic()
        extras = _metadados_extras(metadata_extra)
        fila, ignorados = self._normalizar_fila(queue)
        resumo = {"capitulos": len(fila), "completos": 0,
                  "incompletos": 0, "cancelados": 0, "paginas_removidas": 0,
                  "arquivos_gerados": 0, "conversoes_falhas": 0,
                  "ignorados": ignorados, "tempo_segundos": 0.0}

        def avisar(item, mensagem, progresso):
            try:
                status_callback(item["gui_id"], mensagem, progresso)
            except Exception as erro:  # interface fechada não para o lote
                logger.debug("status_callback falhou: %s", erro)

        try:
            manga_path = caminho_seguro(base_path, manga_title)
            manga_path.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError) as erro:
            logger.error("Pasta de destino inacessível (%s): %s", base_path, erro)
            resumo["erro"] = str(erro)
            resumo["tempo_segundos"] = round(time.monotonic() - inicio, 1)
            return resumo
        serie = sanitizar_nome(manga_title)

        volumes = {}
        for item in fila:
            chave = item.get("vol") or f"__INDIVIDUAL__{item['folder']}"
            volumes.setdefault(chave, {
                "chapters": [], "cover": item.get("cover"),
                "is_individual": chave.startswith("__INDIVIDUAL__"),
            })
            volumes[chave]["chapters"].append(item)
            if item.get("cover"):
                volumes[chave]["cover"] = item["cover"]

        total_capitulos = len(fila)
        processados = 0
        destinos_usados = set()

        def cancelado():
            return cancel_event is not None and cancel_event.is_set()

        for chave, dados in volumes.items():
            if cancelado():
                break
            capitulos = dados["chapters"]
            capa_final = None
            if dados["cover"]:
                try:
                    capa_final = MangaConverter.prepare_cover(
                        dados["cover"], str(manga_path), options)
                except Exception as erro:
                    logger.warning("Capa ignorada (%s): %s", dados["cover"], erro)
            pastas_processadas = []
            for item in capitulos:
                if cancelado():
                    break
                pasta_capitulo = caminho_seguro(manga_path, item["folder"])
                eta = estimar_tempo_restante(
                    processados, total_capitulos, time.monotonic() - inicio)
                mensagem = "Baixando..."
                if eta:
                    mensagem = f"Baixando... (restam ~{formatar_duracao(eta)})"
                avisar(item, mensagem,
                       processados / total_capitulos if total_capitulos else 1.0)
                try:
                    resultado = self._baixar_capitulo(
                        item, pasta_capitulo, cancel_event=cancel_event,
                        progresso_callback=(
                            (lambda concluidas, total, _item=item:
                             progresso_callback(_item, concluidas, total))
                            if progresso_callback is not None else None))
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
                avisar(item, mensagem,
                       processados / total_capitulos if total_capitulos else 1.0)
                pastas_processadas.append(str(pasta_capitulo))

            if cancelado():
                # Volume interrompido não vira arquivo final pela metade;
                # o manifesto permite retomar e converter depois.
                break
            if not pastas_processadas:
                continue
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
            # Dois volumes/capítulos com o mesmo nome de saída não se
            # sobrescrevem: o segundo ganha sufixo.
            nome_final, contador = nome_saida, 2
            while nome_final.lower() in destinos_usados:
                nome_final = f"{nome_saida} ({contador})"
                contador += 1
            destinos_usados.add(nome_final.lower())
            destino = str(caminho_seguro(manga_path, nome_final))
            try:
                gerou = self._convert_format(
                    format_type, pastas_processadas, destino,
                    capa_final, options,
                    cover_source=dados["cover"], metadata=metadata)
            except Exception as erro:
                logger.error("Conversão de %s falhou: %s", nome_final, erro)
                gerou = False
            if gerou:
                resumo["arquivos_gerados"] += 1
            else:
                resumo["conversoes_falhas"] += 1
                logger.error("Arquivo final NÃO gerado: %s (%s)",
                             nome_final, format_type)

        resumo["tempo_segundos"] = round(time.monotonic() - inicio, 1)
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

        Aceita a pasta da série com subpastas de volume/capítulo e também
        a pasta de um volume só, com as páginas direto dentro dela. Com
        ``cancel_event`` acionado, para entre volumes sem gerar o arquivo
        do volume interrompido e reporta "Cancelado" com a contagem de
        volumes concluídos. Conversão que falha é dita no status final e
        no retorno (True só se todos os volumes converteram).
        """
        extras = _metadados_extras(metadata_extra)

        def avisar(mensagem, progresso):
            try:
                status_callback(mensagem, progresso)
            except Exception as erro:
                logger.debug("status_callback falhou: %s", erro)

        base = Path(manga_path)
        if not base.is_dir():
            avisar("Pasta não encontrada.", 1.0)
            return False
        try:
            volumes = sorted(d for d in base.iterdir() if d.is_dir()
                             and d.name != QUARENTENA_DIRNAME)
            if not volumes:
                # Páginas direto na pasta escolhida: ela é o volume.
                tem_paginas = any(
                    f.is_file() and f.suffix.lower() in _EXTENSOES_PAGINA
                    for f in base.iterdir())
                if not tem_paginas:
                    avisar("Nenhuma pasta encontrada.", 1.0)
                    return False
                volumes = [base]
            serie = sanitizar_nome(base.name)
            gerados = falhas = 0
            destinos_usados = set()
            for indice, volume_path in enumerate(volumes):
                if cancel_event is not None and cancel_event.is_set():
                    avisar(f"Cancelado ({indice}/{len(volumes)} volumes)",
                           indice / len(volumes))
                    return False
                avisar(f"Convertendo {volume_path.name}...",
                       indice / len(volumes))
                if volume_path == base:
                    pastas = [str(base)]
                else:
                    subpastas = sorted(
                        d for d in volume_path.iterdir() if d.is_dir()
                        and d.name != QUARENTENA_DIRNAME)
                    pastas = [str(d) for d in subpastas] or [str(volume_path)]
                capas = sorted(
                    f for f in volume_path.iterdir()
                    if f.is_file() and f.name.lower().startswith("cover.")
                    and f.suffix.lower() in _EXTENSOES_PAGINA)
                capa_local = str(capas[0]) if capas else None
                capa_final = None
                if capa_local:
                    try:
                        capa_final = MangaConverter.prepare_cover(
                            capa_local, str(base), options)
                    except Exception as erro:
                        logger.warning("Capa ignorada (%s): %s", capa_local, erro)
                numero_volume = extrair_numero_volume(volume_path.name)
                if volume_path == base and numero_volume is None:
                    nome_saida = serie
                else:
                    nome_saida = (nome_saida_padronizado(serie, volume=numero_volume)
                                  if numero_volume is not None
                                  else sanitizar_nome(f"{serie} - {volume_path.name}"))
                metadata = {"serie": serie, "volume": numero_volume,
                            "titulo": nome_saida, **extras}
                nome_final, contador = nome_saida, 2
                while nome_final.lower() in destinos_usados:
                    nome_final = f"{nome_saida} ({contador})"
                    contador += 1
                destinos_usados.add(nome_final.lower())
                destino = str(caminho_seguro(base, nome_final))
                try:
                    gerou = self._convert_format(
                        format_type, pastas, destino, capa_final,
                        options, cover_source=capa_local, metadata=metadata)
                except Exception as erro:
                    logger.error("Conversão de %s falhou: %s",
                                 volume_path.name, erro)
                    gerou = False
                if gerou:
                    gerados += 1
                else:
                    falhas += 1
            if falhas and not gerados:
                avisar(f"Erro na conversão (0/{len(volumes)} volumes)", 1.0)
                return False
            if falhas:
                avisar(f"Pronto ({gerados}/{len(volumes)} volumes • "
                       f"{falhas} falha(s))", 1.0)
                return False
            avisar("Pronto", 1.0)
            return True
        except Exception as erro:
            logger.error("Erro na conversão local: %s", erro)
            avisar("Erro na conversão", 1.0)
            return False

    def clear_cache(self, base_path, manga_title):
        """Apaga só o cache de capítulos/capas, mantendo os arquivos convertidos.

        O caminho passa por ``caminho_seguro``: título malicioso não faz o
        programa apagar nada fora da pasta base. Arquivo convertido e
        arquivo qualquer do usuário ficam; saem as pastas de capítulo, as
        capas preparadas (``cover_*``) e restos ``.part`` de download
        interrompido. Devolve quantos itens foram removidos.
        """
        try:
            manga_path = caminho_seguro(base_path, manga_title)
        except ValueError as erro:
            logger.error("Limpeza de cache recusada: %s", erro)
            return 0
        if not manga_path.is_dir():
            return 0
        removidos = 0
        for item in manga_path.iterdir():
            try:
                if item.is_dir() and not item.is_symlink():
                    shutil.rmtree(item, onexc=self._force_remove)
                    removidos += 1
                elif item.is_file() and (
                        item.name.lower().startswith("cover_")
                        or item.name.lower().endswith(".part")):
                    item.unlink()
                    removidos += 1
            except OSError as erro:
                logger.warning("Não consegui limpar %s: %s", item, erro)
        return removidos

    @staticmethod
    def _force_remove(func, path, _erro):
        """Remove o atributo somente-leitura e tenta de novo (Windows)."""
        os.chmod(path, stat.S_IWRITE)
        func(path)
