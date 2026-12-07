// Abas de inteligencia: contratos vigentes, precos de referencia e planejamento (PCA).
// Os arquivos de cada UF so sao baixados quando a aba e aberta. Sem dados inventados: o que nao veio da API aparece como "nao informado".
import { fmtInt, fmtBRL, UF_NOME, CATEGORIAS, norm, data, h, urlSegura } from "./util.js";

const cache = new Map();
async function carregar(tipo, uf) {
  const k = `${tipo}/${uf}`;
  if (!cache.has(k)) {
    cache.set(k, fetch(`dados/${tipo}/${uf}.json`, { cache: "no-cache" })
      .then((r) => (r.ok ? r.json() : null)).catch(() => null));
  }
  return cache.get(k);
}
export const carregarPrecos = (uf) => carregar("precos", uf);
export const carregarDet = (uf) => carregar("det", uf).then((j) => j?.det || null);

const tema = (cats) => (cats || []).filter((c) => c !== "orgao_saude").map((c) => CATEGORIAS[c] || c).join(", ") || "Saúde (geral)";
const passaTema = (cats, temas) => !temas.length || (cats || []).some((c) => temas.includes(c));
const celula = (t, cls) => h("td", cls ? { class: cls } : null, t);
const tabela = (cab, linhas, legenda) => h("div", { class: "tabela-rolagem" },
  h("table", { class: "tb" }, h("caption", { class: "sr" }, legenda),
    h("thead", null, h("tr", null, ...cab.map((c) => h("th", { scope: "col" }, c)))),
    h("tbody", null, ...linhas)));

function filtroTexto(l, q) {
  const t = norm(q).split(/\s+/).filter(Boolean);
  return t.every((x) => l._b.includes(x));
}

/** Contratos vigentes de saude: quem comprou, de quem e por quanto. */
export async function contratos({ ufs, temas, q, municipio }) {
  const arqs = await Promise.all(ufs.map((u) => carregar("contratos", u)));
  const todos = arqs.flatMap((j) => j?.contratos || []);
  const lista = todos.filter((c) => passaTema(c.cat, temas) && (!municipio || c.ibge === municipio)).map((c) => {
    c._b ||= norm([c.objeto, c.orgao, c.forn, c.municipio].join(" "));
    return c;
  }).filter((c) => filtroTexto(c, q)).sort((a, b) => (b.assinatura || "").localeCompare(a.assinatura || ""));
  return {
    n: lista.length, semArquivo: arqs.every((j) => !j),
    soma: lista.reduce((s, c) => s + (c.valor || 0), 0),
    render: (limite) => tabela(["Contratante", "Fornecedor", "Objeto", "Valor", "Vigência", "Tema"],
      lista.slice(0, limite).map((c) => h("tr", null,
        celula(h("span", null, c.orgao || "Órgão não informado", h("small", null, `${c.municipio || ""}/${c.uf}`))),
        celula(c.forn || "Não informado"),
        celula(h("span", { class: "obj-curto" }, (c.objeto || "").slice(0, 160) || "Objeto não informado")),
        celula(c.valor != null ? fmtBRL.format(c.valor) : "Não informado", "num"),
        celula(`${data(c.ini)} a ${data(c.fim)}`),
        celula(h("span", null, tema(c.cat), c.link && urlSegura(c.link) && h("a", { href: c.link, target: "_blank", rel: "noopener noreferrer" }, " PNCP ↗"))))),
      "Contratos vigentes de saúde"),
  };
}

/** Preco de referencia: faixa de valores unitarios homologados em compras recentes, por item. */
export async function precos({ ufs, q }) {
  const arqs = await Promise.all(ufs.map((u) => carregar("precos", u)));
  const lista = arqs.flatMap((j, i) => Object.entries(j?.itens || {}).map(([k, v]) => ({ k, uf: ufs[i], ...v, _b: norm(v.d) })))
    .filter((p) => filtroTexto(p, q)).sort((a, b) => b.n - a.n);
  return {
    n: lista.length, semArquivo: arqs.every((j) => !j),
    render: (limite) => tabela(["Item", "Unidade", "Compras", "Menor", "Mediana", "Maior", "UF"],
      lista.slice(0, limite).map((p) => h("tr", null,
        celula(p.d), celula(p.u || "-"), celula(fmtInt.format(p.n), "num"),
        celula(fmtBRL2(p.mn), "num"), celula(fmtBRL2(p.md), "num"), celula(fmtBRL2(p.mx), "num"), celula(p.uf))),
      "Preços unitários homologados por item"),
  };
}
const fmtBRL2 = (v) => (v == null ? "-" : v.toLocaleString("pt-BR", { style: "currency", currency: "BRL" }));

/** Planejamento (PCA): o que os orgaos pretendem comprar e quando. */
export async function pca({ ufs, temas, q, municipio }) {
  const arqs = await Promise.all(ufs.map((u) => carregar("pca", u)));
  const itens = [];
  for (const j of arqs) for (const p of j?.planos || []) {
    if (municipio && p.ibge !== municipio) continue;
    for (const it of p.itens || []) {
      if (!passaTema(it.cat, temas)) continue;
      itens.push({ ...it, orgao: p.orgao, municipio: p.municipio, uf: p.uf, ano: p.ano, _b: norm([it.d, p.orgao, p.municipio].join(" ")) });
    }
  }
  const lista = itens.filter((i) => filtroTexto(i, q)).sort((a, b) => (a.dt || "9").localeCompare(b.dt || "9"));
  return {
    n: lista.length, semArquivo: arqs.every((j) => !j),
    soma: lista.reduce((s, i) => s + (i.vt || 0), 0),
    render: (limite) => tabela(["Item previsto", "Órgão", "Quantidade", "Valor previsto", "Data desejada", "Ano do plano"],
      lista.slice(0, limite).map((i) => h("tr", null,
        celula(i.d), celula(h("span", null, i.orgao, h("small", null, `${i.municipio || ""}/${i.uf}`))),
        celula(i.q != null ? fmtInt.format(i.q) : "-", "num"), celula(i.vt != null ? fmtBRL.format(i.vt) : "Não informado", "num"),
        celula(data(i.dt)), celula(String(i.ano || "-")))),
      "Itens previstos nos planos de contratações"),
  };
}

export { UF_NOME };
