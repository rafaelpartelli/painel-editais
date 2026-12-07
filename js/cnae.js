// Ponte entre a atividade da empresa (CNAE) e os temas de edital do painel.
// TABELA INICIAL, a revisar com empresas reais: CNAE descreve a atividade da empresa, nao o objeto da licitacao,
// entao o resultado e uma aproximacao. Busca do mais especifico para o mais geral:
// subclasse (7 digitos) > classe (4) > grupo (3) > divisao (2). Uma lista vazia em EXATO/CLASSE desliga o CNAE.
const EXATO = {
  "4644302": [], "4771704": [],                          // veterinario: fora do escopo de saude humana
  "4618401": ["medicamentos"],                           // representantes: medicamentos
  "4618402": ["material_hospitalar", "equipamentos"],    // representantes: instrumentos odonto-medico-hospitalares
  "8630506": ["servicos_saude"],                         // vacinacao e imunizacao
  "8621601": ["transporte_sanitario", "servicos_saude"], // UTI movel
  "8621602": ["transporte_sanitario", "servicos_saude"], // atendimento movel de urgencia
};
const CLASSE = {
  // medicamentos
  "2121": ["medicamentos"], "2123": ["medicamentos"], "4644": ["medicamentos"], "4771": ["medicamentos"],
  // material hospitalar, equipamentos
  "4645": ["material_hospitalar", "equipamentos"], "4773": ["material_hospitalar"],
  "3250": ["material_hospitalar", "equipamentos"], "2660": ["equipamentos"], "3313": ["equipamentos"],
  "3292": ["material_hospitalar"],                       // EPI
  // servicos de saude
  "8610": ["servicos_saude"], "8630": ["servicos_saude"], "8640": ["servicos_saude"], "8650": ["servicos_saude"],
  "8660": ["servicos_saude", "ti_saude"], "8690": ["servicos_saude"], "8711": ["servicos_saude"], "8720": ["servicos_saude"],
  "2014": ["servicos_saude"],                            // gases industriais (oxigenio medicinal)
  "3812": ["servicos_saude"], "3822": ["servicos_saude"], // residuos perigosos (servicos de saude)
  // transporte sanitario
  "8621": ["transporte_sanitario", "servicos_saude"], "8622": ["transporte_sanitario"],
  "7711": ["transporte_sanitario"], "4923": ["transporte_sanitario"],
  // nutricao
  "5620": ["alimentacao_nutricao"],
  // TI
  "6201": ["ti_saude"], "6202": ["ti_saude"], "6203": ["ti_saude"], "6204": ["ti_saude"], "6209": ["ti_saude"],
  "6311": ["ti_saude"], "6319": ["ti_saude"],
  // engenharia e arquitetura
  "7111": ["obras_saude"], "7112": ["obras_saude"],
};
const DIVISAO = { "41": ["obras_saude"], "42": ["obras_saude"], "43": ["obras_saude"] };

const tem = (o, k) => Object.prototype.hasOwnProperty.call(o, k);

export function temasDoCnae(codigo) {
  const c = String(codigo || "").replace(/\D/g, "").padStart(7, "0");
  if (tem(EXATO, c)) return EXATO[c];
  if (tem(CLASSE, c.slice(0, 4))) return CLASSE[c.slice(0, 4)];
  if (tem(DIVISAO, c.slice(0, 2))) return DIVISAO[c.slice(0, 2)];
  return [];
}

/** Atividade principal e secundarias, sem repeticao, cada uma com os temas de saude que ela liga.
 *  @returns {{codigo:string, descricao:string, principal:boolean, temas:string[], ativo:boolean}[]} */
export function analisarCnaes(emp) {
  const vistos = new Set();
  const lista = [];
  for (const [i, c] of [emp.principal, ...(emp.secundarios || [])].entries()) {
    if (!c || !c.codigo || vistos.has(c.codigo)) continue;
    vistos.add(c.codigo);
    const temas = temasDoCnae(c.codigo);
    lista.push({ codigo: c.codigo, descricao: c.descricao || "", principal: i === 0, temas, ativo: temas.length > 0 });
  }
  return lista;
}

/** Temas das atividades marcadas. */
export const temasAtivos = (cnaes) => [...new Set(cnaes.filter((c) => c.ativo).flatMap((c) => c.temas))];

/** Quais atividades da empresa casam com os temas de um edital (principal vale mais). */
export function aderencia(cnaes, catsDoEdital) {
  const casam = cnaes.filter((c) => c.ativo && c.temas.some((t) => catsDoEdital.includes(t)));
  return { pontos: casam.reduce((s, c) => s + (c.principal ? 100 : 10), 0), casam };
}

export const formatarCnae = (cod) => {
  const c = String(cod || "").replace(/\D/g, "").padStart(7, "0");
  return `${c.slice(0, 4)}-${c.slice(4, 5)}/${c.slice(5)}`;
};
