"""Processamento de imagem e geração dos formatos EPUB, PDF e CBZ.

Mantém todas as funções do projeto original (auto-crop, página dupla,
webtoon fatiado, resize, capa, sumários) e adiciona: metadados
``ComicInfo.xml`` completos, escape XML no EPUB, data com fuso horário e
auto-crop vetorizado com Pillow (sem laço pixel a pixel em Python).

Manhwa/webtoon (leitura vertical contínua): o livro inteiro é tratado
como uma tira contínua única — todas as imagens são normalizadas para a
mesma largura e fatiadas em páginas de altura uniforme (diferença de no
máximo 1 px entre fatias, soma das fatias exatamente igual à altura
total, sem sobra curta no fim de cada imagem/capítulo). No PDF, todas as
páginas têm a MESMA caixa (largura e altura em pontos) e a imagem
preenche a página inteira, sem margens: é isso que elimina o "espaço
entre páginas" e a mudança de escala ao rolar no tablet, pois o leitor
não precisa reajustar/centralizar páginas de tamanhos diferentes.
"""

import bisect
import concurrent.futures
import os
import re
import statistics
import uuid
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape as escapar_xml

from cbz.comic import ComicInfo
from cbz.constants import Format, Manga, PageType, YesNo
from cbz.page import PageInfo
from PIL import Image, ImageEnhance, ImageFile, ImageOps
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    StreamObject,
)

from src.core.config import WEBTOON_ASPECT_RATIO_THRESHOLD
from src.core.logger import logger

# Permite abrir imagens truncadas/parcialmente corrompidas sem quebrar tudo.
ImageFile.LOAD_TRUNCATED_IMAGES = True

_EXTENSOES_IMAGEM = (".jpg", ".jpeg", ".png", ".webp")

# Tipos de leitura aceitos (interface usa os nomes com acento).
TIPOS_LEITURA = ("Automático", "Mangá", "Manhwa")


def normalizar_tipo_leitura(valor):
    """Normaliza a escolha manual/automática do tipo de leitura."""
    texto = str(valor or "Automático").strip().lower()
    if texto in ("manhwa", "webtoon", "vertical"):
        return "Manhwa"
    if texto in ("mangá", "manga", "comum"):
        return "Mangá"
    return "Automático"


def detectar_tipo_leitura(dimensoes):
    """Detecta manhwa/webtoon pela proporção das páginas do capítulo.

    Tira longa (altura/largura >= 1,8) em parte relevante do capítulo, ou
    mediana de proporção alta (>= 1,55, acima da página comum ~1,41),
    indica leitura vertical. A decisão é do capítulo inteiro, para não
    misturar tratamentos entre páginas da mesma obra.
    """
    proporcoes = [a / float(l) for l, a in dimensoes if l > 0 and a > 0]
    if not proporcoes:
        return "Mangá"
    longas = sum(1 for r in proporcoes if r >= WEBTOON_ASPECT_RATIO_THRESHOLD)
    if longas / len(proporcoes) >= 0.3:
        return "Manhwa"
    if statistics.median(proporcoes) >= 1.55:
        return "Manhwa"
    return "Mangá"


def tipo_efetivo(options, dimensoes=()):
    """Tipo que vale para o capítulo: manual manda; automático detecta."""
    escolha = normalizar_tipo_leitura((options or {}).get("tipo_leitura"))
    if escolha != "Automático":
        return escolha
    if (options or {}).get("_tipo_detectado") in ("Mangá", "Manhwa"):
        return options["_tipo_detectado"]
    return detectar_tipo_leitura(dimensoes)


# Largura fixa da página do PDF, em pontos (7,5 pol x 72): toda página,
# de mangá ou manhwa, nasce com a mesma largura física; a altura segue a
# proporção da fatia. Escala consistente = o leitor nunca reajusta a
# largura ao rolar, só empilha páginas iguais.
LARGURA_PAGINA_PDF_PT = 540.0


def proporcao_fatia_manhwa(options):
    """Proporção altura/largura alvo de cada fatia da tira vertical.

    Segue a proporção da tela do preset (iPad/Kindle 4:3 = 1,333; tablet
    16:10 = 1,6), limitada a [1,25; 2,5] para não gerar fatia paisagem
    nem tira alta demais. Antes o mínimo era 1,5, então num iPad (1,333)
    toda página era mais alta que a tela e o leitor escalava/centralizava
    cada uma, abrindo espaço entre elas. Sem preset, usa 1,5.
    """
    options = options or {}
    largura = int(options.get("width", 0) or 0)
    altura = int(options.get("height", 0) or 0)
    if largura > 0 and altura > 0:
        return min(2.5, max(1.25, altura / float(largura)))
    return 1.5


def alturas_fatias_uniformes(altura_total, altura_alvo):
    """Particiona ``altura_total`` em fatias de altura (quase) idêntica.

    Devolve a lista de alturas das fatias: soma exatamente
    ``altura_total`` (nada cortado, nada duplicado, sem padding) e a
    diferença entre a maior e a menor é de no máximo 1 px — o resto da
    divisão é redistribuído de 1 em 1 px entre as primeiras fatias, em
    vez de virar uma última página curta (a causa das páginas de
    tamanhos diferentes e do gap ao rolar). O número de fatias é o
    arredondamento de total/alvo, para uma página só um pouco mais alta
    que o alvo não ser partida em duas metades baixas.
    """
    altura_total = int(altura_total)
    if altura_total <= 0:
        return []
    altura_alvo = max(1, int(altura_alvo))
    total_fatias = max(1, round(altura_total / altura_alvo))
    base, resto = divmod(altura_total, total_fatias)
    return [base + 1] * resto + [base] * (total_fatias - resto)


def largura_canonica_manhwa(larguras, options):
    """Largura única para normalizar todas as imagens da tira.

    Usa a mediana das larguras (robusta contra uma página estreita de
    crédito/banner, que com o mínimo derrubaria a resolução do livro
    inteiro, e contra uma larga isolada, que com o máximo forçaria
    upscale de tudo), sem passar da largura do aparelho quando o preset
    a informa. Imagens fora da mediana são reescaladas só na largura,
    com a altura acompanhando a mesma proporção (sem distorção).
    """
    if not larguras:
        return 0
    canonica = int(round(statistics.median(larguras)))
    largura_aparelho = int((options or {}).get("width", 0) or 0)
    if largura_aparelho > 0:
        canonica = min(canonica, largura_aparelho)
    return max(1, canonica)


class MangaConverter:
    """Pré-processa páginas e monta o arquivo final no formato pedido."""

    @staticmethod
    def natural_keys(texto):
        """Chave de ordenação natural: pagina2 vem antes de pagina10."""
        return [(int(c) if c.isdigit() else c) for c in re.split(r"(\d+)", texto)]

    @staticmethod
    def _listar_paginas(pasta):
        """Páginas originais da pasta, sem os temporários _opt/_part gerados."""
        return sorted(
            (f for f in os.listdir(pasta)
             if f.lower().endswith(_EXTENSOES_IMAGEM)
             and "_opt" not in f.lower() and "_part" not in f.lower()),
            key=MangaConverter.natural_keys,
        )

    @staticmethod
    def _cleanup_temp_images(folders, temp_cover=None):
        """Apaga os temporários _opt/_part e a capa temporária, com log de falha."""
        for folder in folders:
            if not os.path.exists(folder):
                continue
            for nome in os.listdir(folder):
                if "_opt" in nome.lower() or "_part" in nome.lower():
                    try:
                        os.remove(os.path.join(folder, nome))
                    except OSError as erro:
                        logger.warning("Não consegui apagar o temporário %s: %s", nome, erro)
        if temp_cover and os.path.exists(temp_cover):
            try:
                os.remove(temp_cover)
            except OSError as erro:
                logger.warning("Não consegui apagar a capa temporária %s: %s", temp_cover, erro)

    @staticmethod
    def auto_crop_image(img):
        """Remove bordas brancas/cinza claras ao redor da página.

        Versão eficiente: limiariza a imagem em tons de cinza e usa o
        ``getbbox`` do Pillow (código nativo) em vez de varrer pixel a
        pixel em Python — mesma heurística, ordens de magnitude mais rápida
        em páginas grandes.
        """
        largura, altura = img.size
        cinza = img.convert("L")
        # Conteúdo = pixel escuro (< 240). Inverte para o getbbox achar a caixa.
        mascara = cinza.point(lambda pixel: 255 if pixel < 240 else 0)
        caixa = mascara.getbbox()
        if caixa is None:
            return img  # página toda clara: nada para cortar

        margem = 4
        esquerda = max(0, caixa[0] - margem)
        topo = max(0, caixa[1] - margem)
        direita = min(largura, caixa[2] + margem)
        baixo = min(altura, caixa[3] + margem)

        # Só corta se sobrar uma área razoável (protege páginas atípicas).
        if (direita - esquerda) > largura * 0.4 and (baixo - topo) > altura * 0.4:
            return img.crop((esquerda, topo, direita, baixo))
        return img

    @staticmethod
    def convert_grayscale(img):
        """Converte a página para tons de cinza."""
        return img.convert("L")

    @staticmethod
    def adjust_contrast(img, factor=1.2):
        """Ajusta o contraste pelo fator informado (1.0 = original)."""
        return ImageEnhance.Contrast(img).enhance(factor)

    @staticmethod
    def resize_image(img, resize_mode, target_width, target_height):
        """Redimensiona no modo Keep (cabe), Stretch (estica) ou Zoom (preenche)."""
        if not target_width or not target_height:
            return img
        filtro = Image.Resampling.LANCZOS
        if resize_mode == "Keep":
            img.thumbnail((target_width, target_height), filtro)
            return img
        if resize_mode == "Stretch":
            return img.resize((target_width, target_height), filtro)
        # Zoom: preenche a tela cortando o excesso, sem distorcer.
        return ImageOps.fit(img, (target_width, target_height), method=filtro)

    @staticmethod
    def _salvar_jpeg(img, destino, qualidade, manhwa=False):
        """Salva JPEG sem cópia desnecessária de conversão de modo.

        No manhwa colorido usa subamostragem de croma 4:2:2 em vez do
        padrão 4:2:0: os balões/letras coloridos sobre fundo claro ficam
        bem menos borrados, por um aumento pequeno de tamanho. Sem
        ``optimize=True`` (segunda passada de Huffman): o ganho de
        tamanho é mínimo e o custo de CPU é real em centenas de fatias.
        """
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        parametros = {"format": "JPEG", "quality": int(qualidade)}
        if manhwa and img.mode == "RGB":
            parametros["subsampling"] = 1  # 4:2:2, croma mais fiel
        img.save(destino, **parametros)
        return destino

    @staticmethod
    def _process_and_save_image(img, base_path, fmt, options=None, is_cover=False):
        """Aplica os ajustes e salva os JPEGs, sem cortar manhwa/webtoon.

        Correção da v1.3.0: antes o resize para a tela acontecia ANTES do
        fatiamento, então uma tira de 800x10000 virava ~116x1648 no preset
        Kindle (largura esmagada, resolução destruída) e os modos Zoom/
        Stretch cortavam ou distorciam. Agora, em leitura vertical
        (manhwa), nunca cortamos nem esticamos: preservamos a largura
        original (só reduzimos se ela passar da largura do aparelho, sem
        ampliar) e fatiamos a altura em partes legíveis que, somadas,
        reproduzem a imagem inteira, na ordem.
        """
        options = options or {}
        largura_alvo = int(options.get("width", 0))
        altura_alvo = int(options.get("height", 0))
        qualidade = int(options.get("quality", 85))
        eh_manhwa = (not is_cover
                     and tipo_efetivo(options, [(img.width, img.height)]) == "Manhwa")

        # Auto-crop só no mangá comum: na tira vertical ele pode comer
        # respiros e balões encostados na borda.
        if options.get("autocrop", False) and not eh_manhwa:
            img = MangaConverter.auto_crop_image(img)

        # Página dupla: bem mais larga que alta (nunca em manhwa/capa).
        imagens = [img]
        if not is_cover and not eh_manhwa and img.width > img.height * 1.15:
            modo = options.get("double_page_mode", "Dividir")
            if modo == "Dividir":
                metade = img.width // 2
                esquerda = img.crop((0, 0, metade, img.height))
                direita = img.crop((metade, 0, img.width, img.height))
                imagens = [direita, esquerda] if options.get("rtl", True) else [esquerda, direita]
            elif modo == "Rotacionar":
                imagens = [img.rotate(-90, expand=True)]

        caminhos = []
        for indice, sub_img in enumerate(imagens):
            if options.get("grayscale", False):
                sub_img = MangaConverter.convert_grayscale(sub_img)
            if options.get("contrast", False):
                sub_img = MangaConverter.adjust_contrast(
                    sub_img, factor=options.get("contrast_factor", 1.2))
            sub_base = f"{base_path}_{indice}" if len(imagens) > 1 else base_path

            if eh_manhwa:
                # Largura: original, no máximo a do aparelho (sem ampliar).
                if largura_alvo > 0 and sub_img.width > largura_alvo:
                    nova_altura = max(1, round(sub_img.height * largura_alvo / sub_img.width))
                    sub_img = sub_img.resize(
                        (largura_alvo, nova_altura), Image.Resampling.LANCZOS)
                # Fatias de altura uniforme (diferença <= 1 px), na
                # proporção da tela: partição exata, sem sobreposição,
                # sem buraco e SEM última fatia curta — era ela que
                # gerava página de tamanho diferente e gap ao rolar.
                # (No livro inteiro, quem fatia é a tira contínua de
                # _processar_tira_manhwa; aqui é o caminho de imagem
                # avulsa/capítulo misto, com a mesma regra.)
                altura_pedaco = max(
                    1, int(round(sub_img.width * proporcao_fatia_manhwa(options))))
                qualidade_manhwa = max(qualidade, 90)
                alturas = alturas_fatias_uniformes(sub_img.height, altura_pedaco)
                topo = 0
                for parte, altura_fatia in enumerate(alturas):
                    pedaco = sub_img.crop(
                        (0, topo, sub_img.width, topo + altura_fatia))
                    topo += altura_fatia
                    destino = (f"{sub_base}_part{parte}.jpg" if len(alturas) > 1
                               else f"{sub_base}_opt.jpg")
                    MangaConverter._salvar_jpeg(
                        pedaco, destino, qualidade_manhwa, manhwa=True)
                    caminhos.append(destino)
                continue

            if largura_alvo > 0 and altura_alvo > 0:
                sub_img = MangaConverter.resize_image(
                    sub_img, options.get("resize_mode", "Keep"),
                    largura_alvo, altura_alvo)
            destino = f"{sub_base}_opt.jpg"
            MangaConverter._salvar_jpeg(sub_img, destino, qualidade)
            caminhos.append(destino)
        return caminhos

    @staticmethod
    def prepare_cover(original_path, destination_folder, options=None):
        """Processa a capa escolhida e devolve o caminho temporário dela."""
        if not original_path or not os.path.exists(original_path):
            return None
        try:
            destino = os.path.join(destination_folder, f"cover_{uuid.uuid4().hex[:6]}")
            with Image.open(original_path) as aberta:
                img = aberta.convert("RGB")
            resultados = MangaConverter._process_and_save_image(
                img, destino, fmt="", options=options, is_cover=True)
            return resultados[0] if resultados else None
        except Exception as erro:
            logger.error("Erro ao preparar a capa %s: %s", original_path, erro)
            return None

    @staticmethod
    def check_image(full_path, fmt, options=None, is_cover=False):
        """Valida e processa uma página; imagem inválida/pequena devolve []."""
        try:
            with Image.open(full_path) as aberta:
                img = aberta.convert("RGB")
        except Exception as erro:
            logger.warning("Página inválida ignorada (%s): %s", full_path, erro)
            return []
        if img.width < 100 or img.height < 100:
            logger.warning("Página pequena demais ignorada: %s (%sx%s)",
                           full_path, img.width, img.height)
            return []
        base_path, _ = os.path.splitext(full_path)
        return MangaConverter._process_and_save_image(
            img, base_path, fmt, options=options, is_cover=is_cover)

    # Limite conservador de trabalhadores: imagem é trabalho de CPU/disco,
    # e mais que isso só disputa memória sem acelerar de verdade.
    MAX_TRABALHADORES = 4

    @staticmethod
    def _processar_em_paralelo(tarefas):
        """Processa páginas em paralelo devolvendo os resultados NA ORDEM.

        ``tarefas`` é uma lista de (caminho, fmt, options, eh_capa). O
        ``executor.map`` entrega os resultados na ordem de entrada, então
        a ordem das páginas no arquivo final é idêntica à do processamento
        sequencial — só o tempo de espera diminui.
        """
        if len(tarefas) <= 1:
            return [MangaConverter.check_image(c, f, o, is_cover=capa)
                    for c, f, o, capa in tarefas]
        trabalhadores = min(MangaConverter.MAX_TRABALHADORES, len(tarefas))
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=trabalhadores) as executor:
            return list(executor.map(
                lambda tarefa: MangaConverter.check_image(
                    tarefa[0], tarefa[1], tarefa[2], is_cover=tarefa[3]),
                tarefas))

    @staticmethod
    def _origens_por_pasta(folders, cover_source):
        """[(pasta, [caminhos originais])] na ordem de leitura.

        Só entram imagens da raiz da pasta: o ``_manifesto.json``, a
        subpasta de quarentena ``_removidas`` e temporários ``_opt``/
        ``_part`` de conversões anteriores ficam de fora, e a imagem
        usada como capa não se repete como página.
        """
        capa_abs = (os.path.abspath(cover_source)
                    if cover_source and os.path.exists(cover_source) else None)
        origens = []
        for folder in folders:
            caminhos = []
            for nome in MangaConverter._listar_paginas(folder):
                caminho = os.path.join(folder, nome)
                if capa_abs and os.path.abspath(caminho) == capa_abs:
                    continue
                caminhos.append(caminho)
            origens.append((folder, caminhos))
        return origens

    @staticmethod
    def _analisar_pastas(origens, options):
        """Tipo de leitura e páginas válidas de cada pasta.

        Lê só o cabeçalho de cada imagem (barato). Página inválida ou
        pequena demais (< 100 px, mesmo critério de ``check_image``) é
        descartada com log e não entra nem na tira nem na detecção de
        largura — mas a detecção do tipo usa todas as dimensões legíveis,
        como antes.
        """
        analise = []
        for folder, caminhos in origens:
            dimensoes = []
            validas = []  # (caminho, largura, altura)
            for caminho in caminhos:
                try:
                    with Image.open(caminho) as aberta:
                        largura, altura = aberta.size
                except Exception as erro:
                    logger.warning("Página inválida ignorada (%s): %s",
                                   caminho, erro)
                    continue
                dimensoes.append((largura, altura))
                if largura < 100 or altura < 100:
                    logger.warning(
                        "Página pequena demais ignorada: %s (%sx%s)",
                        caminho, largura, altura)
                    continue
                validas.append((caminho, largura, altura))
            analise.append({
                "pasta": folder,
                "tipo": tipo_efetivo(options, dimensoes),
                "validas": validas,
            })
        return analise

    @staticmethod
    def _processar_pasta(pasta_info, fmt, options):
        """Processa um capítulo pelo caminho clássico (mangá ou misto)."""
        opcoes_capitulo = dict(options or {})
        opcoes_capitulo["_tipo_detectado"] = pasta_info["tipo"]
        tarefas = [(caminho, fmt, opcoes_capitulo, False)
                   for caminho, _l, _a in pasta_info["validas"]]
        caminhos = []
        for gerados in MangaConverter._processar_em_paralelo(tarefas):
            caminhos.extend(gerados)
        return caminhos

    @staticmethod
    def _processar_tira_manhwa(analise, options):
        """Fatia o livro inteiro como UMA tira vertical contínua.

        Todas as imagens (de todos os capítulos) são normalizadas para a
        largura canônica e empilhadas logicamente; a altura total é
        particionada em fatias uniformes (diferença <= 1 px, soma exata).
        Assim não existe página curta no fim de imagem/capítulo, nem
        largura diferente entre páginas — as duas causas do gap e da
        mudança de escala ao rolar. A montagem é em fluxo (uma imagem de
        origem + uma fatia por vez na memória, nunca a tira inteira) e a
        codificação JPEG das fatias roda em paralelo com fila limitada.

        Devolve (caminhos, marcos, info): ``marcos`` é [(título do
        capítulo, índice da fatia onde ele começa)] e ``info`` traz a
        geometria uniforme para PDF/EPUB forçarem a mesma caixa.
        """
        options = options or {}
        qualidade = max(int(options.get("quality", 85)), 90)
        tons_de_cinza = bool(options.get("grayscale", False))
        modo = "L" if tons_de_cinza else "RGB"

        larguras = [l for info in analise for _c, l, _a in info["validas"]]
        canonica = largura_canonica_manhwa(larguras, options)
        altura_alvo = max(1, int(round(
            canonica * proporcao_fatia_manhwa(options))))

        # Altura de cada imagem já na largura canônica (proporção exata)
        # e deslocamento de cada capítulo dentro da tira.
        capitulos = []  # (pasta, [(caminho, altura_escalada)], deslocamento)
        altura_total = 0
        for info in analise:
            imagens = []
            for caminho, largura, altura in info["validas"]:
                escalada = max(1, round(altura * canonica / largura))
                imagens.append((caminho, escalada))
            capitulos.append((info["pasta"], imagens, altura_total))
            altura_total += sum(a for _c, a in imagens)

        alturas = alturas_fatias_uniformes(altura_total, altura_alvo)
        # Prefixos para achar a fatia de cada capítulo (busca binária).
        prefixos = []
        acumulado = 0
        for altura_fatia in alturas:
            prefixos.append(acumulado)
            acumulado += altura_fatia
        marcos = []
        for pasta, imagens, deslocamento in capitulos:
            if not imagens:
                continue
            indice = bisect.bisect_right(prefixos, deslocamento) - 1
            marcos.append((os.path.basename(pasta).replace("_", " "),
                           max(0, indice)))

        # Fatias temporárias na primeira pasta com páginas; o "_part" no
        # nome garante exclusão das listagens e a limpeza no finally.
        pasta_destino = next(info["pasta"] for info in analise if info["validas"])
        token = uuid.uuid4().hex[:8]
        caminhos = [None] * len(alturas)

        def codificar(indice, fatia):
            destino = os.path.join(
                pasta_destino, f"_manhwa_{token}_part{indice:05d}.jpg")
            MangaConverter._salvar_jpeg(fatia, destino, qualidade, manhwa=True)
            fatia.close()
            return indice, destino

        indice_fatia = 0
        tela = Image.new(modo, (canonica, alturas[0]))
        preenchido = 0
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=MangaConverter.MAX_TRABALHADORES) as executor:
            pendentes = []

            def despachar_fatia():
                nonlocal indice_fatia, tela, preenchido
                pendentes.append(executor.submit(codificar, indice_fatia, tela))
                # Fila limitada: no máximo 2x trabalhadores fatias em
                # memória esperando codificação.
                while len(pendentes) >= MangaConverter.MAX_TRABALHADORES * 2:
                    indice, destino = pendentes.pop(0).result()
                    caminhos[indice] = destino
                indice_fatia += 1
                if indice_fatia < len(alturas):
                    tela = Image.new(modo, (canonica, alturas[indice_fatia]))
                preenchido = 0

            for _pasta, imagens, _deslocamento in capitulos:
                for caminho, altura_escalada in imagens:
                    try:
                        with Image.open(caminho) as aberta:
                            img = aberta.convert(modo)
                    except Exception as erro:
                        # Cabeçalho era legível, corpo não: preenche o
                        # trecho com branco para a geometria não quebrar
                        # (a soma das fatias continua exata) e avisa.
                        logger.warning(
                            "Página ilegível na tira, trecho em branco "
                            "(%s): %s", caminho, erro)
                        img = Image.new(modo, (canonica, altura_escalada),
                                        255 if modo == "L" else (255, 255, 255))
                    if options.get("contrast", False):
                        img = MangaConverter.adjust_contrast(
                            img, factor=options.get("contrast_factor", 1.2))
                    if img.size != (canonica, altura_escalada):
                        img = img.resize((canonica, altura_escalada),
                                         Image.Resampling.LANCZOS)
                    posicao = 0
                    while posicao < altura_escalada:
                        trecho = min(alturas[indice_fatia] - preenchido,
                                     altura_escalada - posicao)
                        tela.paste(
                            img.crop((0, posicao, canonica, posicao + trecho)),
                            (0, preenchido))
                        preenchido += trecho
                        posicao += trecho
                        if preenchido == alturas[indice_fatia]:
                            despachar_fatia()
                    img.close()
            if preenchido:
                # Não deveria acontecer (a partição é exata); se acontecer
                # por arredondamento, corta a sobra em vez de deixar faixa
                # em branco no fim da última página.
                tela = tela.crop((0, 0, canonica, preenchido))
                despachar_fatia()
            for futuro in pendentes:
                indice, destino = futuro.result()
                caminhos[indice] = destino

        info = {
            "tem_manhwa": True,
            "todos_manhwa": True,
            "uniforme": True,
            "largura_px": canonica,
            # Altura média da fatia: a caixa do PDF/EPUB usa este valor
            # para TODAS as páginas (o desvio real é <= 1 px).
            "altura_px": altura_total / len(alturas),
        }
        return caminhos, marcos, info

    @staticmethod
    def _preparar_paginas(folders, cover_source, fmt, options):
        """Páginas processadas do livro: (caminhos, marcos, info).

        Livro todo manhwa (manual ou detectado em todos os capítulos com
        páginas) vira tira contínua uniforme. Mangá comum e livro misto
        seguem o caminho clássico por capítulo, sem regressão: tipo por
        capítulo, página dupla, auto-crop e resize como antes.
        """
        options = options or {}
        analise = MangaConverter._analisar_pastas(
            MangaConverter._origens_por_pasta(folders, cover_source), options)
        com_paginas = [info for info in analise if info["validas"]]
        if com_paginas and all(info["tipo"] == "Manhwa"
                               for info in com_paginas):
            return MangaConverter._processar_tira_manhwa(analise, options)

        caminhos = []
        marcos = []
        for info in analise:
            inicio = len(caminhos)
            caminhos.extend(MangaConverter._processar_pasta(info, fmt, options))
            if len(caminhos) > inicio:
                marcos.append((
                    os.path.basename(info["pasta"]).replace("_", " "), inicio))
        info_livro = {
            "tem_manhwa": any(info["tipo"] == "Manhwa" for info in com_paginas),
            "todos_manhwa": False,
            "uniforme": False,
            "largura_px": None,
            "altura_px": None,
        }
        return caminhos, marcos, info_livro

    @staticmethod
    def _paginas_processadas(folders, cover, cover_source, fmt, options):
        """Compatibilidade: gera (pasta, [caminhos]) capítulo a capítulo."""
        analise = MangaConverter._analisar_pastas(
            MangaConverter._origens_por_pasta(folders, cover_source), options)
        for info in analise:
            yield info["pasta"], MangaConverter._processar_pasta(
                info, fmt, options)

    @staticmethod
    def create_cbz(folders, destination, cover=None, options=None,
                   cover_source=None, metadata=None):
        """Monta o CBZ com ComicInfo.xml completo (série/volume/número/idioma).

        ``metadata`` aceita: serie, volume, capitulo, titulo, idioma,
        autor, editora, resumo, genero e ano. O campo preto-e-branco
        reflete a opção de tons de cinza em vez de ficar fixo.
        """
        options = options or {}
        metadata = metadata or {}
        try:
            if not destination.endswith(".cbz"):
                destination += ".cbz"
            titulo = metadata.get("titulo") or os.path.basename(destination)[:-4]

            caminhos, _marcos, info = MangaConverter._preparar_paginas(
                folders, cover_source, ".cbz", options)
            pages = []
            if cover and os.path.exists(cover):
                pages.append(PageInfo.load(path=cover, type=PageType.FRONT_COVER))
            for caminho in caminhos:
                pages.append(PageInfo.load(path=caminho, type=PageType.STORY))
            if not pages:
                logger.error("CBZ sem nenhuma página válida: %s", destination)
                return False

            campos = {
                "title": titulo,
                "series": metadata.get("serie") or titulo,
                "language_iso": metadata.get("idioma", "pt"),
                "format": Format.WEB_COMIC,
                "black_white": YesNo.YES if options.get("grayscale") else YesNo.NO,
                # Manhwa (manual ou detectado) não é mangá RTL: antes o
                # automático caía em "Yes" porque a detecção não era
                # consultada aqui.
                "manga": Manga.NO if info["tem_manhwa"] else Manga.YES,
            }
            # Só preenche o que é conhecido, para não gravar campo vazio/errado.
            if metadata.get("volume") is not None:
                campos["volume"] = int(metadata["volume"])
            if metadata.get("capitulo") is not None:
                campos["number"] = str(metadata["capitulo"])
            for chave_meta, campo in (("autor", "writer"), ("editora", "publisher"),
                                      ("resumo", "summary"), ("genero", "genre")):
                if metadata.get(chave_meta):
                    campos[campo] = str(metadata[chave_meta])
            if metadata.get("ano"):
                campos["year"] = int(metadata["ano"])

            comic = ComicInfo.from_pages(pages=pages, **campos)
            with open(destination, "wb") as arquivo:
                arquivo.write(comic.pack())
            logger.info("CBZ criado: %s (%s páginas)", destination, len(pages))
            return True
        except Exception as erro:
            logger.error("Erro ao criar o CBZ %s: %s", destination, erro)
            return False
        finally:
            MangaConverter._cleanup_temp_images(folders, cover)

    @staticmethod
    def _adicionar_pagina_pdf(writer, caminho_img, caixa=None, preencher=True):
        """Adiciona uma página de imagem ao PDF, sem margens.

        ``caixa`` é (largura_pt, altura_pt) da página; sem ela, a largura
        é sempre ``LARGURA_PAGINA_PDF_PT`` e a altura segue a proporção da
        imagem (escala consistente, inclusive para imagem estreita —
        antes um piso de 72 DPI encolhia a página de imagens < 540 px).
        Com ``preencher=True`` a imagem ocupa a caixa inteira (fatia de
        manhwa: o desvio é <= 1 px, invisível); com ``False`` ela é
        encaixada inteira e centralizada (capa, sem distorcer).

        JPEG (tudo que o processamento gera) é embutido byte a byte como
        DCTDecode, sem re-codificar: mais rápido e sem a perda de
        qualidade da conversão via Pillow (que re-encodava em ~75).
        Formato não-JPEG cai para o caminho do Pillow, mesma geometria.
        """
        with Image.open(caminho_img) as img:
            largura_px, altura_px = img.size
            formato, modo = img.format, img.mode
        if caixa is None:
            caixa = (LARGURA_PAGINA_PDF_PT,
                     round(LARGURA_PAGINA_PDF_PT * altura_px / largura_px, 2))
        largura_pt, altura_pt = caixa

        if preencher:
            retangulo = (0.0, 0.0, largura_pt, altura_pt)
        else:
            escala = min(largura_pt / largura_px, altura_pt / altura_px)
            largura_img = round(largura_px * escala, 2)
            altura_img = round(altura_px * escala, 2)
            retangulo = (round((largura_pt - largura_img) / 2, 2),
                         round((altura_pt - altura_img) / 2, 2),
                         largura_img, altura_img)

        if formato == "JPEG" and modo in ("RGB", "L"):
            with open(caminho_img, "rb") as arquivo:
                bytes_jpeg = arquivo.read()
            imagem = StreamObject()
            imagem.set_data(bytes_jpeg)
            imagem.update({
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(largura_px),
                NameObject("/Height"): NumberObject(altura_px),
                NameObject("/ColorSpace"): NameObject(
                    "/DeviceGray" if modo == "L" else "/DeviceRGB"),
                NameObject("/BitsPerComponent"): NumberObject(8),
                NameObject("/Filter"): NameObject("/DCTDecode"),
            })
            x, y, largura_img, altura_img = retangulo
            conteudo = DecodedStreamObject()
            conteudo.set_data(
                f"q {largura_img:.2f} 0 0 {altura_img:.2f} "
                f"{x:.2f} {y:.2f} cm /Im0 Do Q".encode("ascii"))
            # Objetos primeiro, página por último: se algo falhar antes,
            # nenhuma página pela metade entra no documento e o caminho
            # reserva (Pillow, abaixo) assume com a mesma geometria.
            try:
                referencia_imagem = writer._add_object(imagem)
                referencia_conteudo = writer._add_object(conteudo)
            except Exception as erro:
                logger.warning("Embed direto de JPEG indisponível (%s); "
                               "usando conversão via Pillow.", erro)
            else:
                pagina = writer.add_blank_page(width=largura_pt,
                                               height=altura_pt)
                xobjects = DictionaryObject()
                xobjects[NameObject("/Im0")] = referencia_imagem
                recursos = DictionaryObject()
                recursos[NameObject("/XObject")] = xobjects
                pagina[NameObject("/Resources")] = recursos
                pagina[NameObject("/Contents")] = referencia_conteudo
                return

        # Reserva para imagem não-JPEG: Pillow com DPI exato para a caixa
        # pedida (largura_px / dpi * 72 = largura_pt), qualidade alta.
        buffer = BytesIO()
        with Image.open(caminho_img) as img:
            img = img.convert("RGB")
            if preencher:
                # Ajusta a altura à proporção exata da caixa (desvio de
                # no máximo 1 px nas fatias) para a página sair uniforme.
                altura_caixa = max(1, round(largura_px * altura_pt / largura_pt))
                if img.height != altura_caixa:
                    img = img.resize((largura_px, altura_caixa),
                                     Image.Resampling.LANCZOS)
            else:
                # Tela na proporção exata da caixa, imagem encaixada no
                # centro: a página sai com a mesma caixa das demais.
                altura_tela = max(1, round(largura_px * altura_pt / largura_pt))
                tela = Image.new("RGB", (largura_px, altura_tela), "white")
                encaixe = img.copy()
                encaixe.thumbnail((largura_px, altura_tela),
                                  Image.Resampling.LANCZOS)
                tela.paste(encaixe, ((largura_px - encaixe.width) // 2,
                                     (altura_tela - encaixe.height) // 2))
                img = tela
            img.save(buffer, format="PDF",
                     resolution=img.width * 72.0 / largura_pt, quality=95)
        buffer.seek(0)
        writer.append(buffer)

    @staticmethod
    def create_pdf(folders, destination, cover=None, options=None,
                   cover_source=None, metadata=None):
        """Monta o PDF com sumário (outline) por capítulo.

        Manhwa: todas as páginas (capa incluída) com a MESMA caixa em
        pontos e imagem preenchendo a página, mais layout de rolagem
        contínua (``/OneColumn``) — sem página curta, sem margem e sem
        mudança de escala ao rolar. Mangá: largura de página fixa e
        altura proporcional à página original, como sempre.
        """
        options = options or {}
        metadata = metadata or {}
        try:
            if not destination.endswith(".pdf"):
                destination += ".pdf"
            caminhos, marcos, info = MangaConverter._preparar_paginas(
                folders, cover_source, ".pdf", options)
            tem_capa = bool(cover and os.path.exists(cover))
            if not caminhos and not tem_capa:
                logger.error("PDF sem nenhuma página válida: %s", destination)
                return False

            writer = PdfWriter()
            caixa_uniforme = None
            if info["uniforme"]:
                caixa_uniforme = (
                    LARGURA_PAGINA_PDF_PT,
                    round(LARGURA_PAGINA_PDF_PT
                          * info["altura_px"] / info["largura_px"], 2))
                # Abre já em rolagem contínua nos leitores que respeitam
                # o layout gravado no documento.
                writer.set_page_layout("/OneColumn")

            pagina_atual = 0
            if tem_capa:
                # Capa na mesma caixa das fatias (encaixada, sem distorcer)
                # para nem a primeira virada mudar o tamanho da página.
                MangaConverter._adicionar_pagina_pdf(
                    writer, cover, caixa=caixa_uniforme, preencher=False)
                writer.add_outline_item(title="Capa", page_number=0)
                pagina_atual += 1
            for caminho in caminhos:
                MangaConverter._adicionar_pagina_pdf(
                    writer, caminho, caixa=caixa_uniforme, preencher=True)
                pagina_atual += 1
            for titulo_capitulo, indice in marcos:
                writer.add_outline_item(
                    title=titulo_capitulo,
                    page_number=indice + (1 if tem_capa else 0))

            titulo = metadata.get("titulo") or os.path.basename(destination)[:-4]
            # Só metadado preenchido entra; campo vazio não é gravado.
            metadados_pdf = {"/Title": titulo}
            if metadata.get("autor"):
                metadados_pdf["/Author"] = str(metadata["autor"])
            if metadata.get("serie"):
                metadados_pdf["/Subject"] = str(metadata["serie"])
            if metadata.get("genero"):
                metadados_pdf["/Keywords"] = str(metadata["genero"])
            writer.add_metadata(metadados_pdf)
            with open(destination, "wb") as arquivo:
                writer.write(arquivo)
            logger.info("PDF criado: %s (%s páginas)", destination, pagina_atual)
            return True
        except Exception as erro:
            logger.error("Erro ao criar o PDF %s: %s", destination, erro)
            return False
        finally:
            MangaConverter._cleanup_temp_images(folders, cover)

    @staticmethod
    def create_epub(folders, destination, cover=None, options=None,
                    cover_source=None, metadata=None):
        """Monta o EPUB fixed-layout (pré-paginado), com RTL e sumário por capítulo.

        Título e nomes de capítulo passam por escape XML, e a data de
        modificação usa fuso horário (``datetime.now(timezone.utc)``).
        """
        options = options or {}
        metadata = metadata or {}
        try:
            if not destination.endswith(".epub"):
                destination += ".epub"
            titulo = metadata.get("titulo") or os.path.basename(destination)[:-5]
            titulo_xml = escapar_xml(titulo)
            idioma = metadata.get("idioma", "pt")
            unique_id = str(uuid.uuid4())
            # Mesmo pipeline do CBZ/PDF: livro manhwa vira tira contínua
            # de fatias uniformes; mangá segue por capítulo. (Antes o
            # EPUB tinha coleta própria e detectava o tipo pelo livro
            # inteiro, divergindo dos outros formatos.)
            caminhos, marcos, info = MangaConverter._preparar_paginas(
                folders, cover_source, ".epub", options)
            rtl = options.get("rtl", True)
            if info["tem_manhwa"]:
                # Leitura vertical é sempre esquerda->direita, de cima p/ baixo.
                rtl = False
            direcao = "rtl" if rtl else "ltr"
            modo_escrita = "horizontal-rl" if rtl else "horizontal-lr"

            # Coleta capa + páginas processadas antes de abrir o zip.
            paginas = []  # (caminho, largura, altura, eh_capa, nome_capitulo ou None)
            if cover and os.path.exists(cover):
                with Image.open(cover) as img:
                    paginas.append((cover, img.width, img.height, True, "Capa"))
            capitulo_por_indice = {indice: titulo_cap
                                   for titulo_cap, indice in marcos}
            for indice, caminho in enumerate(caminhos):
                if info["uniforme"]:
                    # Viewport idêntico em toda página de história: o
                    # leitor fixed-layout não muda escala nem abre
                    # espaço entre fatias ao rolar (desvio real <= 1 px).
                    largura = info["largura_px"]
                    altura = int(round(info["altura_px"]))
                else:
                    with Image.open(caminho) as img:
                        largura, altura = img.size
                # Sem capa própria, a primeira página é a capa do livro.
                eh_capa = not paginas
                paginas.append((caminho, largura, altura, eh_capa,
                                capitulo_por_indice.get(indice)))
            if not paginas:
                logger.error("EPUB sem nenhuma página válida: %s", destination)
                return False

            manifest_items = [
                '<item id="style" href="stylesheet.css" media-type="text/css"/>',
                '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                '<item id="toc" href="toc.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
            ]
            spine_refs = []
            navpoints = []
            toc_lis = []
            for indice, (_caminho, largura, altura, eh_capa, capitulo) in enumerate(paginas, 1):
                img_id = f"img_{indice}"
                page_id = f"page_{indice}"
                propriedades = ' properties="cover-image"' if eh_capa else ""
                manifest_items.append(
                    f'<item id="{img_id}" href="images/image_{indice:04d}.jpg" '
                    f'media-type="image/jpeg"{propriedades}/>')
                manifest_items.append(
                    f'<item id="{page_id}" href="page_{indice:04d}.xhtml" '
                    f'media-type="application/xhtml+xml"/>')
                spine_refs.append(f'<itemref idref="{page_id}"/>')
                if capitulo:
                    ordem = len(navpoints) + 1
                    navpoints.append(
                        f'<navPoint id="nav_{ordem}" playOrder="{ordem}">'
                        f'<navLabel><text>{escapar_xml(capitulo)}</text></navLabel>'
                        f'<content src="page_{indice:04d}.xhtml"/></navPoint>')
                    toc_lis.append(
                        f'<li><a href="page_{indice:04d}.xhtml">'
                        f'{escapar_xml(capitulo)}</a></li>')

            agora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            # Autor/gênero/ano só entram se preenchidos (nada de tag vazia).
            extras_xml = ""
            if metadata.get("autor"):
                extras_xml += (f"\n    <dc:creator>"
                               f"{escapar_xml(str(metadata['autor']))}</dc:creator>")
            if metadata.get("genero"):
                extras_xml += (f"\n    <dc:subject>"
                               f"{escapar_xml(str(metadata['genero']))}</dc:subject>")
            if metadata.get("ano"):
                extras_xml += f"\n    <dc:date>{int(metadata['ano'])}</dc:date>"
            opf = f'''<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="BookID">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="BookID">urn:uuid:{unique_id}</dc:identifier>
    <dc:title>{titulo_xml}</dc:title>
    <dc:language>{escapar_xml(idioma)}</dc:language>{extras_xml}
    <meta property="dcterms:modified">{agora}</meta>
    <meta property="rendition:layout">pre-paginated</meta>
    <meta property="rendition:orientation">auto</meta>
    <meta property="rendition:spread">none</meta>
  </metadata>
  <manifest>
    {chr(10).join(manifest_items)}
  </manifest>
  <spine toc="ncx" page-progression-direction="{direcao}">
    {chr(10).join(spine_refs)}
  </spine>
</package>'''

            ncx = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                f'<head><meta name="dtb:uid" content="urn:uuid:{unique_id}"/></head>'
                f'<docTitle><text>{titulo_xml}</text></docTitle>'
                f'<navMap>{"".join(navpoints)}</navMap></ncx>'
            )
            toc = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<html xmlns="http://www.w3.org/1999/xhtml" '
                'xmlns:epub="http://www.idpf.org/2007/ops">'
                f'<head><title>Sumário</title></head><body>'
                f'<nav epub:type="toc" id="toc"><ol>{"".join(toc_lis)}</ol></nav>'
                '</body></html>'
            )
            container = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<container version="1.0" '
                'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="content.opf" '
                'media-type="application/oebps-package+xml"/></rootfiles></container>'
            )
            css = (
                '@charset "utf-8"; body { margin: 0; padding: 0; '
                'background-color: #000000; text-align: center; } '
                'div { margin: 0; padding: 0; display: block; } '
                # Sem margem/padding e imagem ocupando a página inteira;
                # object-fit evita distorção se a proporção da imagem
                # diferir 1 px do viewport uniforme do manhwa.
                'img { width: 100%; height: 100%; display: block; '
                'margin: 0; padding: 0; object-fit: contain; }'
            )

            with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as zf:
                # O mimetype precisa ser o primeiro arquivo e sem compressão.
                zf.writestr("mimetype", "application/epub+zip",
                            compress_type=zipfile.ZIP_STORED)
                zf.writestr("META-INF/container.xml", container)
                zf.writestr("stylesheet.css", css)
                for indice, (caminho, largura, altura, _capa, _cap) in enumerate(paginas, 1):
                    zf.write(caminho, f"images/image_{indice:04d}.jpg")
                    pagina_xhtml = f'''<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head>
<title>{titulo_xml}</title>
<meta name="viewport" content="width={largura}, height={altura}"/>
<link rel="stylesheet" type="text/css" href="stylesheet.css"/>
</head>
<body style="writing-mode: {modo_escrita};">
<div><img src="images/image_{indice:04d}.jpg" alt="Página {indice}"/></div>
</body>
</html>'''
                    zf.writestr(f"page_{indice:04d}.xhtml", pagina_xhtml)
                zf.writestr("toc.ncx", ncx)
                zf.writestr("toc.xhtml", toc)
                zf.writestr("content.opf", opf)

            logger.info("EPUB criado: %s (%s páginas)", destination, len(paginas))
            return True
        except Exception as erro:
            logger.error("Erro ao criar o EPUB %s: %s", destination, erro)
            return False
        finally:
            MangaConverter._cleanup_temp_images(folders, cover)
