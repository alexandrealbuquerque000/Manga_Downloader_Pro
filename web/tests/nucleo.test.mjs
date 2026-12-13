// Testes do núcleo de conversão — rode com: node --test web/tests/
import { test } from "node:test";
import assert from "node:assert/strict";
import { crc32, criarZip, criarPdf, criarEpub, ordenarNatural, calcularFatias }
  from "../js/nucleo.js";

test("crc32 confere com valor conhecido", () => {
  assert.equal(crc32(new TextEncoder().encode("123456789")), 0xcbf43926);
});

test("zip store tem assinaturas e fim corretos", () => {
  const zip = criarZip([{ nome: "001.jpg", dados: new Uint8Array([1, 2, 3]) }]);
  const visao = new DataView(zip.buffer);
  assert.equal(visao.getUint32(0, true), 0x04034b50);
  assert.equal(visao.getUint32(zip.length - 22, true), 0x06054b50);
});

test("ordenação natural coloca 2 antes de 10", () => {
  assert.deepEqual(ordenarNatural(["10.jpg", "2.jpg", "1.jpg"]),
    ["1.jpg", "2.jpg", "10.jpg"]);
});

test("webtoon longo fatia sem perder altura", () => {
  const fatias = calcularFatias(800, 10000, 1280);
  assert.equal(fatias.reduce((s, f) => s + f.altura, 0), 10000);
  assert.ok(fatias.every((f) => f.altura <= 1280));
  assert.deepEqual(calcularFatias(800, 1000, 1280), [{ y: 0, altura: 1000 }]);
});

test("pdf começa com cabeçalho e termina com EOF", () => {
  const pdf = criarPdf([{ jpeg: new Uint8Array([0xff, 0xd8, 0xff]), largura: 800, altura: 1200 }], "Teste");
  const texto = new TextDecoder("latin1").decode(pdf);
  assert.ok(texto.startsWith("%PDF-1.4"));
  assert.ok(texto.trimEnd().endsWith("%%EOF"));
  assert.ok(texto.includes("/Count 1"));
});

test("epub começa com mimetype", () => {
  const epub = criarEpub([{ nome: "001.jpg", dados: new Uint8Array([1]),
    largura: 800, altura: 1200, tipo: "image/jpeg" }], "Teste");
  const texto = new TextDecoder().decode(epub.slice(0, 200));
  assert.ok(texto.includes("mimetype"));
  assert.ok(texto.includes("application/epub+zip"));
});
