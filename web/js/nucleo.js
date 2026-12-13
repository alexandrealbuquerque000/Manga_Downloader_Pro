// Núcleo de conversão do Manga Downloader Pro (versão site).
// Sem dependências: ZIP "store" (sem compressão) para CBZ/EPUB e PDF
// com JPEG embutido. Funciona no navegador e é testável em Node.

// ---------- CRC32 (exigido pelo formato ZIP) ----------
const TABELA_CRC = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

export function crc32(bytes) {
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) {
    crc = TABELA_CRC[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

// ---------- ZIP sem compressão (método "store") ----------
// Imagens já são comprimidas (JPEG/PNG/WebP); guardar sem recomprimir
// é rápido, sem perda e dispensa biblioteca externa.
export function criarZip(arquivos) {
  // arquivos: [{ nome: string, dados: Uint8Array }]
  const codificador = new TextEncoder();
  const partes = [];
  const diretorio = [];
  let deslocamento = 0;

  for (const { nome, dados } of arquivos) {
    const nomeBytes = codificador.encode(nome);
    const crc = crc32(dados);
    const cabecalho = new DataView(new ArrayBuffer(30));
    cabecalho.setUint32(0, 0x04034b50, true); // assinatura local
    cabecalho.setUint16(4, 20, true); // versão
    cabecalho.setUint16(6, 0x0800, true); // nome em UTF-8
    cabecalho.setUint16(8, 0, true); // método store
    cabecalho.setUint32(14, crc, true);
    cabecalho.setUint32(18, dados.length, true); // tamanho comprimido
    cabecalho.setUint32(22, dados.length, true); // tamanho original
    cabecalho.setUint16(26, nomeBytes.length, true);
    partes.push(new Uint8Array(cabecalho.buffer), nomeBytes, dados);

    const entrada = new DataView(new ArrayBuffer(46));
    entrada.setUint32(0, 0x02014b50, true); // assinatura central
    entrada.setUint16(4, 20, true);
    entrada.setUint16(6, 20, true);
    entrada.setUint16(8, 0x0800, true);
    entrada.setUint32(16, crc, true);
    entrada.setUint32(20, dados.length, true);
    entrada.setUint32(24, dados.length, true);
    entrada.setUint16(28, nomeBytes.length, true);
    entrada.setUint32(42, deslocamento, true);
    diretorio.push(new Uint8Array(entrada.buffer), nomeBytes);

    deslocamento += 30 + nomeBytes.length + dados.length;
  }

  const tamanhoDiretorio = diretorio.reduce((s, p) => s + p.length, 0);
  const fim = new DataView(new ArrayBuffer(22));
  fim.setUint32(0, 0x06054b50, true);
  fim.setUint16(8, arquivos.length, true);
  fim.setUint16(10, arquivos.length, true);
  fim.setUint32(12, tamanhoDiretorio, true);
  fim.setUint32(16, deslocamento, true);

  const todas = [...partes, ...diretorio, new Uint8Array(fim.buffer)];
  const total = todas.reduce((s, p) => s + p.length, 0);
  const saida = new Uint8Array(total);
  let pos = 0;
  for (const p of todas) { saida.set(p, pos); pos += p.length; }
  return saida;
}

// ---------- Ordenação natural (página 2 antes da 10) ----------
export function ordenarNatural(nomes) {
  return [...nomes].sort((a, b) =>
    a.localeCompare(b, "pt-BR", { numeric: true, sensitivity: "base" }));
}

// ---------- Fatiamento de webtoon/manhwa ----------
// Divide uma imagem longa em fatias de altura máxima, sem cortar no
// meio de forma arbitrária demais: fatias iguais, última com o resto.
export function calcularFatias(largura, altura, alturaMaxima) {
  if (altura <= alturaMaxima) return [{ y: 0, altura }];
  const quantidade = Math.ceil(altura / alturaMaxima);
  const base = Math.floor(altura / quantidade);
  const fatias = [];
  let y = 0;
  for (let i = 0; i < quantidade; i++) {
    const h = i === quantidade - 1 ? altura - y : base;
    fatias.push({ y, altura: h });
    y += h;
  }
  return fatias;
}

// ---------- PDF com JPEG embutido (uma imagem por página) ----------
// paginas: [{ jpeg: Uint8Array, largura, altura }] — página do PDF
// acompanha a proporção da imagem, sem corte e sem distorção.
export function criarPdf(paginas, titulo = "Manga") {
  const codificador = new TextEncoder();
  const objetos = []; // { numero, bytes }
  const numeroPaginas = 3;
  const primeiroConteudo = 4;
  // objetos: 1 catálogo, 2 info, 3 páginas, depois imagem+conteúdo+página
  const idsPagina = paginas.map((_, i) => primeiroConteudo + i * 3 + 2);

  objetos.push({ numero: 1, bytes: codificador.encode(
    `<< /Type /Catalog /Pages ${numeroPaginas} 0 R >>`) });
  objetos.push({ numero: 2, bytes: codificador.encode(
    `<< /Title (${titulo.replace(/[()\\]/g, "")}) /Producer (Manga Downloader Pro Web) >>`) });
  objetos.push({ numero: 3, bytes: codificador.encode(
    `<< /Type /Pages /Kids [${idsPagina.map((id) => `${id} 0 R`).join(" ")}] /Count ${paginas.length} >>`) });

  paginas.forEach((pagina, i) => {
    const idImagem = primeiroConteudo + i * 3;
    const idConteudo = idImagem + 1;
    const idPagina = idImagem + 2;
    // Largura da página fixa em 595pt (A4); altura proporcional.
    const larguraPt = 595;
    const alturaPt = Math.round((595 * pagina.altura) / pagina.largura);

    const cabImagem = codificador.encode(
      `<< /Type /XObject /Subtype /Image /Width ${pagina.largura} /Height ${pagina.altura} ` +
      `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${pagina.jpeg.length} >>\nstream\n`);
    const fimStream = codificador.encode("\nendstream");
    const imagem = new Uint8Array(cabImagem.length + pagina.jpeg.length + fimStream.length);
    imagem.set(cabImagem); imagem.set(pagina.jpeg, cabImagem.length);
    imagem.set(fimStream, cabImagem.length + pagina.jpeg.length);
    objetos.push({ numero: idImagem, bytes: imagem });

    const desenho = `q ${larguraPt} 0 0 ${alturaPt} 0 0 cm /Im${i} Do Q`;
    objetos.push({ numero: idConteudo, bytes: codificador.encode(
      `<< /Length ${desenho.length} >>\nstream\n${desenho}\nendstream`) });
    objetos.push({ numero: idPagina, bytes: codificador.encode(
      `<< /Type /Page /Parent ${numeroPaginas} 0 R /MediaBox [0 0 ${larguraPt} ${alturaPt}] ` +
      `/Resources << /XObject << /Im${i} ${idImagem} 0 R >> >> /Contents ${idConteudo} 0 R >>`) });
  });

  // Monta o arquivo com tabela xref de deslocamentos exatos.
  const partes = [codificador.encode("%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")];
  let posicao = partes[0].length;
  const deslocamentos = new Map();
  for (const objeto of objetos.sort((a, b) => a.numero - b.numero)) {
    deslocamentos.set(objeto.numero, posicao);
    const inicio = codificador.encode(`${objeto.numero} 0 obj\n`);
    const fim = codificador.encode("\nendobj\n");
    partes.push(inicio, objeto.bytes, fim);
    posicao += inicio.length + objeto.bytes.length + fim.length;
  }
  const totalObjetos = objetos.length + 1;
  let xref = `xref\n0 ${totalObjetos}\n0000000000 65535 f \n`;
  for (let n = 1; n < totalObjetos; n++) {
    xref += `${String(deslocamentos.get(n)).padStart(10, "0")} 00000 n \n`;
  }
  const trailer = `trailer\n<< /Size ${totalObjetos} /Root 1 0 R /Info 2 0 R >>\nstartxref\n${posicao}\n%%EOF`;
  partes.push(codificador.encode(xref + trailer));

  const total = partes.reduce((s, p) => s + p.length, 0);
  const saida = new Uint8Array(total);
  let pos = 0;
  for (const p of partes) { saida.set(p, pos); pos += p.length; }
  return saida;
}

// ---------- EPUB fixed-layout (página = imagem inteira) ----------
export function escaparXml(texto) {
  return String(texto).replace(/[<>&'"]/g, (c) =>
    ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", "'": "&apos;", '"': "&quot;" }[c]));
}

export function criarEpub(paginas, titulo = "Manga") {
  // paginas: [{ nome, dados: Uint8Array, largura, altura, tipo }]
  const codificador = new TextEncoder();
  const tituloSeguro = escaparXml(titulo);
  const itens = paginas.map((p, i) =>
    `<item id="img${i}" href="imagens/${p.nome}" media-type="${p.tipo}"/>` +
    `<item id="pag${i}" href="paginas/p${i}.xhtml" media-type="application/xhtml+xml"/>`).join("");
  const ordem = paginas.map((_, i) => `<itemref idref="pag${i}"/>`).join("");
  const opf = `<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="id">urn:uuid:${crypto.randomUUID ? crypto.randomUUID() : Date.now()}</dc:identifier>
<dc:title>${tituloSeguro}</dc:title><dc:language>pt-BR</dc:language>
<meta property="rendition:layout">pre-paginated</meta>
<meta property="rendition:orientation">portrait</meta>
</metadata><manifest>${itens}</manifest><spine>${ordem}</spine></package>`;
  const container = `<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>`;

  const arquivos = [
    // mimetype precisa ser o primeiro arquivo do EPUB.
    { nome: "mimetype", dados: codificador.encode("application/epub+zip") },
    { nome: "META-INF/container.xml", dados: codificador.encode(container) },
    { nome: "OEBPS/content.opf", dados: codificador.encode(opf) },
  ];
  paginas.forEach((p, i) => {
    arquivos.push({ nome: `OEBPS/imagens/${p.nome}`, dados: p.dados });
    const xhtml = `<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>${tituloSeguro} — ${i + 1}</title>
<meta name="viewport" content="width=${p.largura}, height=${p.altura}"/></head>
<body style="margin:0"><img src="../imagens/${p.nome}" alt="Página ${i + 1}" style="width:100%"/></body></html>`;
    arquivos.push({ nome: `OEBPS/paginas/p${i}.xhtml`, dados: codificador.encode(xhtml) });
  });
  return criarZip(arquivos);
}
