// Interface do conversor web: recebe imagens locais, trata (preset,
// webtoon, preto e branco) e gera PDF/CBZ/EPUB sem sair do navegador.
import { criarZip, criarPdf, criarEpub, ordenarNatural, calcularFatias } from "./nucleo.js";

const $ = (id) => document.getElementById(id);
const zona = $("zona"), painel = $("painel"), miniaturas = $("miniaturas");
let arquivos = []; // File[] já ordenados

const PRESETS = { original: 0, kindle: 1072, celular: 1080, tablet: 1600 };

function ehImagem(arquivo) {
  return arquivo.type.startsWith("image/") ||
    /\.(jpe?g|png|webp|gif|avif|bmp)$/i.test(arquivo.name);
}

async function receber(lista) {
  const imagens = [...lista].filter(ehImagem);
  if (!imagens.length) { alert("Nenhuma imagem encontrada na seleção."); return; }
  const ordem = ordenarNatural(imagens.map((f) => f.webkitRelativePath || f.name));
  arquivos = ordem.map((nome) =>
    imagens.find((f) => (f.webkitRelativePath || f.name) === nome));
  painel.hidden = false;
  $("resumo").textContent = `${arquivos.length} página(s) selecionada(s)`;
  miniaturas.innerHTML = "";
  for (const arquivo of arquivos.slice(0, 120)) {
    const figura = document.createElement("figure");
    const img = document.createElement("img");
    img.src = URL.createObjectURL(arquivo);
    img.alt = arquivo.name;
    const legenda = document.createElement("figcaption");
    legenda.textContent = arquivo.name;
    figura.append(img, legenda);
    miniaturas.append(figura);
  }
  if (!$("titulo").value && arquivos[0].webkitRelativePath) {
    $("titulo").value = arquivos[0].webkitRelativePath.split("/")[0];
  }
}

$("arquivos").addEventListener("change", (e) => receber(e.target.files));
$("pasta").addEventListener("change", (e) => receber(e.target.files));
["dragover", "dragenter"].forEach((ev) =>
  zona.addEventListener(ev, (e) => { e.preventDefault(); zona.classList.add("sobre"); }));
["dragleave", "drop"].forEach((ev) =>
  zona.addEventListener(ev, (e) => { e.preventDefault(); zona.classList.remove("sobre"); }));
zona.addEventListener("drop", async (e) => {
  // Suporta soltar pasta inteira (webkitGetAsEntry) além de arquivos.
  const itens = [...e.dataTransfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
  if (!itens.length) return receber(e.dataTransfer.files);
  const coletados = [];
  async function percorrer(entrada) {
    if (entrada.isFile) {
      await new Promise((ok) => entrada.file((f) => { coletados.push(f); ok(); }));
    } else if (entrada.isDirectory) {
      const leitor = entrada.createReader();
      const filhos = await new Promise((ok) => leitor.readEntries(ok));
      for (const filho of filhos) await percorrer(filho);
    }
  }
  for (const item of itens) await percorrer(item);
  receber(coletados);
});

$("limpar").addEventListener("click", () => {
  arquivos = []; painel.hidden = true; $("status").textContent = "";
});

// Desenha a imagem (ou fatia dela) num canvas e devolve JPEG em bytes.
async function renderizar(bitmap, fatia, larguraAlvo, qualidade, cinza) {
  const escala = larguraAlvo && bitmap.width > larguraAlvo
    ? larguraAlvo / bitmap.width : 1;
  const largura = Math.max(1, Math.round(bitmap.width * escala));
  const altura = Math.max(1, Math.round(fatia.altura * escala));
  const canvas = document.createElement("canvas");
  canvas.width = largura; canvas.height = altura;
  const ctx = canvas.getContext("2d");
  if (cinza) ctx.filter = "grayscale(1) contrast(1.05)";
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, largura, altura);
  ctx.drawImage(bitmap, 0, fatia.y, bitmap.width, fatia.altura, 0, 0, largura, altura);
  const blob = await new Promise((ok) => canvas.toBlob(ok, "image/jpeg", qualidade));
  return { jpeg: new Uint8Array(await blob.arrayBuffer()), largura, altura };
}

$("converter").addEventListener("click", async () => {
  if (!arquivos.length) return;
  const botao = $("converter"), progresso = $("progresso"), status = $("status");
  botao.disabled = true; progresso.hidden = false; progresso.value = 0;
  try {
    const formato = $("formato").value;
    const larguraAlvo = PRESETS[$("preset").value];
    const fatiar = $("webtoon").value === "fatiar";
    const qualidade = Number($("qualidade").value) / 100;
    const cinza = $("cinza").checked;
    const titulo = $("titulo").value.trim() || "Capítulo";
    const paginas = [];

    for (let i = 0; i < arquivos.length; i++) {
      status.textContent = `Processando página ${i + 1} de ${arquivos.length}…`;
      progresso.value = Math.round((i / arquivos.length) * 100);
      const bitmap = await createImageBitmap(arquivos[i]);
      // Webtoon: imagem muito alta é fatiada em páginas de proporção
      // legível (altura até ~1,6× a largura) sem perder resolução.
      const alturaMaxima = Math.round(bitmap.width * 1.6);
      const fatias = fatiar && bitmap.height > alturaMaxima
        ? calcularFatias(bitmap.width, bitmap.height, alturaMaxima)
        : [{ y: 0, altura: bitmap.height }];
      for (const fatia of fatias) {
        paginas.push(await renderizar(bitmap, fatia, larguraAlvo, qualidade, cinza));
      }
      bitmap.close();
    }

    status.textContent = "Montando o arquivo…";
    let bytes, extensao;
    if (formato === "pdf") {
      bytes = criarPdf(paginas, titulo); extensao = "pdf";
    } else if (formato === "cbz") {
      const digitos = String(paginas.length).length;
      bytes = criarZip(paginas.map((p, i) => ({
        nome: `${String(i + 1).padStart(digitos, "0")}.jpg`, dados: p.jpeg,
      })));
      extensao = "cbz";
    } else {
      const digitos = String(paginas.length).length;
      bytes = criarEpub(paginas.map((p, i) => ({
        nome: `${String(i + 1).padStart(digitos, "0")}.jpg`,
        dados: p.jpeg, largura: p.largura, altura: p.altura, tipo: "image/jpeg",
      })), titulo);
      extensao = "epub";
    }

    const nomeSeguro = titulo.replace(/[\\/:*?"<>|]/g, "").trim() || "Capitulo";
    const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    const link = document.createElement("a");
    link.href = url; link.download = `${nomeSeguro}.${extensao}`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    progresso.value = 100;
    status.textContent = `Pronto: ${nomeSeguro}.${extensao} com ${paginas.length} página(s), gerado localmente.`;
  } catch (erro) {
    status.textContent = `Erro ao converter: ${erro.message}`;
  } finally {
    botao.disabled = false;
  }
});
