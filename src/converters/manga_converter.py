"""Processamento de imagem e geração dos formatos EPUB, PDF e CBZ.

Mantém todas as funções do projeto original (auto-crop, página dupla,
webtoon fatiado, resize, capa, sumários) e adiciona: metadados
``ComicInfo.xml`` completos, escape XML no EPUB, data com fuso horário e
auto-crop vetorizado com Pillow (sem laço pixel a pixel em Python).
"""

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
                # Fatia em partes de proporção legível (1,5 a 2,5 x largura),
                # partição exata: sem sobreposição, sem buraco, sem corte.
                proporcao_tela = (altura_alvo / float(largura_alvo)
                                  if largura_alvo > 0 and altura_alvo > 0 else 2.0)
                proporcao_fatia = min(2.5, max(1.5, proporcao_tela))
                altura_pedaco = max(1, int(round(sub_img.width * proporcao_fatia)))
                qualidade_manhwa = max(qualidade, 90)
                total = (sub_img.height + altura_pedaco - 1) // altura_pedaco
                for parte in range(total):
                    topo = parte * altura_pedaco
                    pedaco = sub_img.crop(
                        (0, topo, sub_img.width,
                         min(topo + altura_pedaco, sub_img.height)))
                    destino = (f"{sub_base}_part{parte}.jpg" if total > 1
                               else f"{sub_base}_opt.jpg")
                    pedaco.convert("RGB").save(
                        destino, format="JPEG", quality=qualidade_manhwa,
                        optimize=True)
                    caminhos.append(destino)
                continue

            if largura_alvo > 0 and altura_alvo > 0:
                sub_img = MangaConverter.resize_image(
                    sub_img, options.get("resize_mode", "Keep"),
                    largura_alvo, altura_alvo)
            destino = f"{sub_base}_opt.jpg"
            sub_img.convert("RGB").save(
                destino, format="JPEG", quality=qualidade, optimize=True)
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
    def _paginas_processadas(folders, cover, cover_source, fmt, options):
        """Gera (pasta, [caminhos]) com as páginas processadas de cada capítulo."""
        capa_abs = (os.path.abspath(cover_source)
                    if cover_source and os.path.exists(cover_source) else None)
        for folder in folders:
            nomes = [n for n in MangaConverter._listar_paginas(folder)
                     if not (capa_abs and os.path.abspath(
                         os.path.join(folder, n)) == capa_abs)]
            # Detecta o tipo pelo capítulo inteiro antes de processar.
            dimensoes = []
            for nome in nomes:
                try:
                    with Image.open(os.path.join(folder, nome)) as aberta:
                        dimensoes.append(aberta.size)
                except Exception:
                    pass  # página inválida é descartada no processamento
            opcoes_capitulo = dict(options or {})
            opcoes_capitulo["_tipo_detectado"] = tipo_efetivo(options, dimensoes)
            tarefas = [(os.path.join(folder, nome), fmt, opcoes_capitulo, False)
                       for nome in nomes]
            caminhos = []
            for gerados in MangaConverter._processar_em_paralelo(tarefas):
                caminhos.extend(gerados)
            yield folder, caminhos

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

            pages = []
            if cover and os.path.exists(cover):
                pages.append(PageInfo.load(path=cover, type=PageType.FRONT_COVER))
            for _folder, caminhos in MangaConverter._paginas_processadas(
                    folders, cover, cover_source, ".cbz", options):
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
                "manga": (Manga.NO if tipo_efetivo(options) == "Manhwa"
                          else Manga.YES),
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
    def create_pdf(folders, destination, cover=None, options=None,
                   cover_source=None, metadata=None):
        """Monta o PDF com sumário (outline) por capítulo, sem arquivos temporários."""
        options = options or {}
        metadata = metadata or {}
        try:
            if not destination.endswith(".pdf"):
                destination += ".pdf"
            writer = PdfWriter()
            pagina_atual = 0

            def adicionar_pagina(caminho_img):
                # Converte a imagem para PDF em memória, sem sujar a pasta atual.
                buffer = BytesIO()
                with Image.open(caminho_img) as img:
                    # DPI proporcional à largura: a página do PDF mantém a
                    # proporção exata da imagem (tira longa vira página
                    # alta, nunca cortada nem esmagada).
                    dpi = max(72.0, img.width / 7.5)
                    img.convert("RGB").save(buffer, format="PDF",
                                            resolution=dpi)
                buffer.seek(0)
                writer.append(buffer)

            if cover and os.path.exists(cover):
                adicionar_pagina(cover)
                writer.add_outline_item(title="Capa", page_number=0)
                pagina_atual += 1

            for folder, caminhos in MangaConverter._paginas_processadas(
                    folders, cover, cover_source, ".pdf", options):
                inicio_capitulo = pagina_atual
                for caminho in caminhos:
                    adicionar_pagina(caminho)
                    pagina_atual += 1
                if caminhos:
                    writer.add_outline_item(
                        title=os.path.basename(folder).replace("_", " "),
                        page_number=inicio_capitulo)

            if pagina_atual == 0:
                logger.error("PDF sem nenhuma página válida: %s", destination)
                return False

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
            rtl = options.get("rtl", True)
            direcao = "rtl" if rtl else "ltr"
            modo_escrita = "horizontal-rl" if rtl else "horizontal-lr"

            # Coleta capa + páginas processadas antes de abrir o zip.
            paginas = []  # (caminho, largura, altura, eh_capa, nome_capitulo ou None)
            if cover and os.path.exists(cover):
                with Image.open(cover) as img:
                    paginas.append((cover, img.width, img.height, True, "Capa"))
            capa_abs = (os.path.abspath(cover_source)
                        if cover_source and os.path.exists(cover_source) else None)
            # Monta as tarefas na ordem de leitura e processa em paralelo;
            # a primeira página do livro (sem capa própria) é marcada como
            # capa antes, para não ser dividida/fatiada como página comum.
            tarefas = []  # (caminho, nome_capitulo)
            for folder in folders:
                nome_capitulo = os.path.basename(folder).replace("_", " ")
                for nome in MangaConverter._listar_paginas(folder):
                    caminho = os.path.join(folder, nome)
                    if capa_abs and os.path.abspath(caminho) == capa_abs:
                        continue
                    tarefas.append((caminho, nome_capitulo))
            dimensoes = []
            for caminho, _cap in tarefas:
                try:
                    with Image.open(caminho) as aberta:
                        dimensoes.append(aberta.size)
                except Exception:
                    pass
            opcoes_epub = dict(options)
            opcoes_epub["_tipo_detectado"] = tipo_efetivo(options, dimensoes)
            if opcoes_epub["_tipo_detectado"] == "Manhwa":
                # Leitura vertical é sempre esquerda->direita, de cima p/ baixo.
                rtl = False
                direcao = "ltr"
                modo_escrita = "horizontal-lr"
            trabalhos = [
                (caminho, ".epub", opcoes_epub, False)  # 1ª página não é capa: manhwa não pode ser cortado
                for indice, (caminho, _cap) in enumerate(tarefas)
            ]
            resultados = MangaConverter._processar_em_paralelo(trabalhos)
            capitulo_anterior = None
            for (_caminho, nome_capitulo), processadas in zip(tarefas, resultados):
                primeira_do_capitulo = nome_capitulo != capitulo_anterior
                for processada in processadas:
                    with Image.open(processada) as img:
                        largura, altura = img.size
                    eh_capa = not paginas
                    paginas.append((
                        processada, largura, altura, eh_capa,
                        nome_capitulo if primeira_do_capitulo else None,
                    ))
                    primeira_do_capitulo = False
                if processadas:
                    capitulo_anterior = nome_capitulo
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
                'img { width: 100%; height: 100%; display: block; '
                'margin: 0; padding: 0; }'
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
