#!/usr/bin/env python3
"""Servidor de TESTE que imita as APIs de Consulta e de Integracao do PNCP (formato conforme o Swagger oficial).
Todos os registros sao sinteticos e marcados com [DEMONSTRACAO]; servem apenas para testar o robo e o painel
sem rede. Nunca publique a saida deste servidor.

Endpoints: /api/consulta/v1/{contratacoes/proposta, contratacoes/atualizacao, contratos/atualizacao, pca/atualizacao}
           /api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/{itens, arquivos, historico, itens/{n}/resultados}
Rodadas: GET /mock/rodada/2 simula o dia seguinte (novos editais, revogados, suspensos, valor alterado).

Uso: python3 tests/mock_pncp.py 8765
"""
import hashlib
import json
import os
import random
import re
import sys
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FUSO = timezone(timedelta(hours=-3))
RODADA = {"n": 1}

# (descricao, unidade, tema, preco base)
ITENS_SAUDE = [
    ("Dipirona sódica 500 mg comprimido", "COMPRIMIDO", 0.12), ("Luva de procedimento látex tamanho M", "CAIXA", 38.0),
    ("Seringa descartável 10 ml sem agulha", "UNIDADE", 0.55), ("Máscara cirúrgica descartável tripla camada", "CAIXA", 14.5),
    ("Monitor multiparamétrico 12 polegadas", "UNIDADE", 9800.0), ("Oxigênio medicinal gasoso cilindro 10 m3", "CILINDRO", 95.0),
    ("Cateter venoso periférico 20G", "UNIDADE", 1.9), ("Gaze estéril 7,5 x 7,5 cm pacote com 10", "PACOTE", 1.4),
    ("Álcool etílico 70% solução 1 litro", "LITRO", 7.2), ("Insulina humana NPH 100 UI/ml frasco 10 ml", "FRASCO", 28.0),
    ("Ultrassom portátil com transdutor convexo", "UNIDADE", 42000.0), ("Fralda geriátrica descartável tamanho G", "PACOTE", 29.0),
]
ITENS_GERAIS = [("Papel sulfite A4 75 g resma", "RESMA", 24.0), ("Caneta esferográfica azul", "UNIDADE", 0.9)]
OBJETOS = [
    ("[DEMONSTRAÇÃO] Registro de preços para aquisição de medicamentos da atenção básica", "saude"),
    ("[DEMONSTRAÇÃO] Aquisição de material médico-hospitalar e insumos hospitalares", "saude"),
    ("[DEMONSTRAÇÃO] Contratação de empresa para serviços de plantão médico em pronto atendimento", "saude"),
    ("[DEMONSTRAÇÃO] Aquisição de equipamentos médicos: monitor multiparâmetro e desfibrilador", "saude"),
    ("[DEMONSTRAÇÃO] Reforma e ampliação de Unidade Básica de Saúde", "obra"),
    ("[DEMONSTRAÇÃO] Serviço de transporte sanitário e ambulância para o município", "saude"),
    ("[DEMONSTRAÇÃO] Fornecimento de gases medicinais e oxigênio hospitalar", "saude"),
    ("[DEMONSTRAÇÃO] Sistema de prontuário eletrônico e gestão em saúde", "ti"),
    ("[DEMONSTRAÇÃO] Aquisição de material de escritório para a prefeitura", "geral"),
    ("[DEMONSTRAÇÃO] Contratação de exames laboratoriais e reagentes", "saude"),
    ("[DEMONSTRAÇÃO] Registro de preços para aquisição de materiais diversos", "generico_saude"),   # so itens revelam o tema
    ("[DEMONSTRAÇÃO] Registro de preços para aquisição de materiais diversos", "generico_pref"),   # prefeitura, itens de saude
]
MODS = [(6, "Pregão eletrônico"), (4, "Concorrência eletrônica"), (8, "Dispensa"), (12, "Credenciamento"), (9, "Inexigibilidade")]
ESF = ["M", "M", "M", "E", "F"]
COD = {"RO": 11, "AC": 12, "AM": 13, "RR": 14, "PA": 15, "AP": 16, "TO": 17, "MA": 21, "PI": 22, "CE": 23, "RN": 24, "PB": 25,
       "PE": 26, "AL": 27, "SE": 28, "BA": 29, "MG": 31, "ES": 32, "RJ": 33, "SP": 35, "PR": 41, "SC": 42, "RS": 43,
       "MS": 50, "MT": 51, "GO": 52, "DF": 53}


def municipios(uf):
    arq = os.path.join(RAIZ, "mapas", "uf", f"{uf}.json")
    with open(arq, encoding="utf-8") as fp:
        return [(m["id"], m["nome"]) for m in json.load(fp)["municipios"]]


def agora():
    # ancora fixa no dia (08:00), para os dados serem estaveis entre chamadas, como em uma API real
    return datetime.now(FUSO).replace(hour=8, minute=0, second=0, microsecond=0)


def h(s):
    return int(hashlib.md5(s.encode()).hexdigest()[:8], 16)


def _compra(uf, i, rnd, muns, ag, homologada=False, rodada_extra=0):
    ibge, nome = rnd.choice(muns)
    mod = rnd.choice(MODS)
    esf = rnd.choice(ESF)
    objeto, tipo = rnd.choice(OBJETOS)
    cnpj = str(10_000_000_000_000 + (h(f"{uf}{ibge}{esf}") % 9_000_000_000_000))
    seq, ano = (rnd.randint(1, 900) if not rodada_extra else 9000 + i), 2026
    pub = ag - timedelta(days=rnd.randint(0, 9), hours=rnd.randint(0, 20))
    enc = ag + timedelta(days=rnd.randint(1, 25), hours=rnd.randint(0, 8))
    if homologada:
        pub, enc = ag - timedelta(days=rnd.randint(20, 60)), ag - timedelta(days=rnd.randint(5, 15))
    if tipo == "generico_pref":
        razao, unidade = f"[DEMO] Prefeitura Municipal de {nome}", "Prefeitura (demonstração)"
    elif esf == "M":
        razao, unidade = f"[DEMO] Fundo Municipal de Saúde de {nome}", "Unidade demonstração"
    else:
        razao, unidade = f"[DEMO] Secretaria de Estado da Saúde {uf}", "Unidade demonstração"
    sorteio = rnd.random()
    situ = "Revogada" if sorteio < 0.04 else "Suspensa" if sorteio < 0.14 else "Divulgada no PNCP"
    valor = None if rnd.random() < 0.08 else round(rnd.uniform(15_000, 4_500_000), 2)
    return {
        "numeroControlePNCP": f"DEMO-{cnpj}-1-{seq:06d}/{ano}", "anoCompra": ano, "sequencialCompra": seq,
        "numeroCompra": f"{rnd.randint(1, 300)}/{ano}", "processo": f"{rnd.randint(1, 900)}/{ano}", "objetoCompra": objeto,
        "valorTotalEstimado": valor, "valorTotalHomologado": (round((valor or 100000) * 0.9, 2) if homologada else None),
        "modalidadeId": mod[0], "modalidadeNome": mod[1], "modoDisputaNome": "Aberto", "srp": rnd.random() < 0.4,
        "situacaoCompraId": 1, "situacaoCompraNome": "Divulgada no PNCP" if homologada else situ,
        "dataPublicacaoPncp": pub.isoformat(timespec="seconds"),
        "dataAberturaProposta": (pub + timedelta(days=1)).isoformat(timespec="seconds"),
        "dataEncerramentoProposta": enc.isoformat(timespec="seconds"),
        "dataAtualizacaoGlobal": (pub + timedelta(hours=3)).isoformat(timespec="seconds"),
        "linkSistemaOrigem": "https://exemplo.invalid/demo",
        "orgaoEntidade": {"cnpj": cnpj, "razaoSocial": razao, "esferaId": esf},
        "unidadeOrgao": {"ufSigla": uf, "municipioNome": nome, "codigoIbge": ibge, "nomeUnidade": unidade},
        "_tipo": tipo,
    }


def gerar(uf, homologadas=False):
    rnd = random.Random(uf + ("h" if homologadas else ""))
    muns = municipios(uf)
    n = max(8, int(len(muns) * 0.9)) if not homologadas else max(6, len(muns) // 3)
    ag = agora()
    base = [_compra(uf, i, rnd, muns, ag, homologada=homologadas) for i in range(n)]
    ids = set()
    base = [c for c in base if not (c["numeroControlePNCP"] in ids or ids.add(c["numeroControlePNCP"]))]
    if RODADA["n"] >= 2 and not homologadas:
        # dia seguinte: 2 revogados, 2 suspensos com nova data de atualizacao, 1 com valor alterado, 3 novos
        for k, c in enumerate(base[:5]):
            c["dataAtualizacaoGlobal"] = ag.isoformat(timespec="seconds")
            if k < 2:
                c["situacaoCompraNome"] = "Revogada"
            elif k < 4:
                c["situacaoCompraNome"] = "Suspensa"
            else:
                c["valorTotalEstimado"] = 123456.78
        r2 = random.Random(uf + "novos")
        for i in range(3):
            c = _compra(uf, i, r2, muns, ag, rodada_extra=1)
            c["dataAtualizacaoGlobal"] = ag.isoformat(timespec="seconds")
            c["situacaoCompraNome"] = "Divulgada no PNCP"
            c["dataPublicacaoPncp"] = ag.isoformat(timespec="seconds")
            base.append(c)
    return base


def itens_da_compra(cnpj, ano, seq, homologada=None):
    rnd = random.Random(f"{cnpj}{ano}{seq}")
    objeto_tipo = None
    k = rnd.randint(2, 6)
    pool = ITENS_SAUDE if rnd.random() < 0.9 else ITENS_GERAIS
    escolhidos = rnd.sample(pool, min(k, len(pool)))
    out = []
    for n, (desc, un, preco) in enumerate(escolhidos, 1):
        qtd = rnd.randint(10, 5000)
        vu = round(preco * rnd.uniform(0.9, 1.25), 2)
        cod = str(100000 + h(desc) % 899999) if rnd.random() < 0.7 else None
        out.append({"numeroItem": n, "descricao": desc, "materialOuServicoNome": "Material", "quantidade": qtd, "unidadeMedida": un,
                    "valorUnitarioEstimado": vu, "valorTotal": round(vu * qtd, 2), "situacaoCompraItemNome": "Em andamento",
                    "temResultado": bool(homologada), "ncmNbsDescricao": None,
                    "catalogo": {"id": 1, "nome": "CATMAT"} if cod else None, "catalogoCodigoItem": cod})
    return out


def eh_homologada(ano_seq_texto):
    return False


class H(BaseHTTPRequestHandler):
    def _json(self, obj, status=200):
        corpo = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(corpo)

    def _pagina(self, todos, q, tam_padrao=50):
        pag, tam = int(q.get("pagina", ["1"])[0]), int(q.get("tamanhoPagina", [str(tam_padrao)])[0])
        fatia = todos[(pag - 1) * tam: pag * tam]
        self._json({"data": fatia, "totalRegistros": len(todos), "totalPaginas": max(1, -(-len(todos) // tam)) if todos else 0,
                    "numeroPagina": pag, "paginasRestantes": 0, "empty": not fatia})

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path
        ag = agora()
        m = re.match(r"/mock/rodada/(\d+)", p)
        if m:
            RODADA["n"] = int(m.group(1))
            return self._json({"rodada": RODADA["n"]})
        if p.endswith("/contratacoes/proposta"):
            uf = q.get("uf", [""])[0]
            todos = [{k: v for k, v in c.items() if k != "_tipo"} for c in gerar(uf)]
            todos = [c for c in todos if c["situacaoCompraNome"] != "Revogada" or RODADA["n"] < 2] if RODADA["n"] < 2 else \
                    [c for c in todos if c["situacaoCompraNome"] != "Revogada"]
            return self._pagina(todos, q)
        if p.endswith("/contratacoes/atualizacao"):
            mod = int(q.get("codigoModalidadeContratacao", ["0"])[0])
            ufs = [q["uf"][0]] if "uf" in q else list(COD)
            lote = []
            for uf in ufs:
                if uf not in COD:
                    continue
                regs = gerar(uf) + gerar(uf, homologadas=True)
                if RODADA["n"] >= 2:
                    regs = [c for c in regs if (c.get("valorTotalHomologado") or datetime.fromisoformat(c["dataAtualizacaoGlobal"]) > ag - timedelta(days=1))]
                lote += [c for c in regs if c["modalidadeId"] == mod]
            return self._pagina([{k: v for k, v in c.items() if k != "_tipo"} for c in lote], q)
        m = re.match(r"/api/pncp/v1/orgaos/(\d+)/compras/(\d+)/(\d+)/(itens|arquivos|historico)$", p)
        if m:
            cnpj, ano, seq, recurso = m.groups()
            if recurso == "itens":
                hom = int(seq) % 2 == 0   # metade das compras tem resultado, para testar a fase de precos
                return self._json(itens_da_compra(cnpj, ano, seq, hom))
            if recurso == "arquivos":
                return self._json([{"url": f"https://exemplo.invalid/demo/{cnpj}/{ano}/{seq}/edital.pdf", "titulo": "Edital (demonstração)",
                                    "tipoDocumentoNome": "Edital", "statusAtivo": True, "sequencialDocumento": 1,
                                    "dataPublicacaoPncp": ag.isoformat(timespec="seconds")},
                                   {"url": f"https://exemplo.invalid/demo/{cnpj}/{ano}/{seq}/tr.pdf", "titulo": "Termo de referência (demonstração)",
                                    "tipoDocumentoNome": "Termo de Referência", "statusAtivo": True, "sequencialDocumento": 2,
                                    "dataPublicacaoPncp": ag.isoformat(timespec="seconds")}])
            if recurso == "historico":
                return self._json([
                    {"tipoLogManutencaoNome": "Inclusão", "categoriaLogManutencaoNome": "Contratação", "logManutencaoDataInclusao": (ag - timedelta(days=5)).isoformat(timespec="seconds"), "justificativa": None},
                    {"tipoLogManutencaoNome": "Retificação", "categoriaLogManutencaoNome": "Documento", "logManutencaoDataInclusao": (ag - timedelta(days=1)).isoformat(timespec="seconds"),
                     "justificativa": "Retificação do edital (demonstração)", "documentoTitulo": "Edital (demonstração)"}])
        m = re.match(r"/api/pncp/v1/orgaos/(\d+)/compras/(\d+)/(\d+)/itens/(\d+)/resultados$", p)
        if m:
            cnpj, ano, seq, n = m.groups()
            it = next((i for i in itens_da_compra(cnpj, ano, seq, True) if i["numeroItem"] == int(n)), None)
            if not it:
                return self._json([])
            return self._json([{"numeroItem": int(n), "tipoPessoa": "PJ", "nomeRazaoSocialFornecedor": "[DEMO] Fornecedora Exemplo Ltda",
                                "quantidadeHomologada": it["quantidade"], "valorUnitarioHomologado": round(it["valorUnitarioEstimado"] * 0.93, 2),
                                "situacaoCompraItemResultadoNome": "Informado", "dataResultado": (ag - timedelta(days=3)).strftime("%Y-%m-%d")}])
        if p.endswith("/contratos/atualizacao"):
            lote = []
            for uf in COD:
                rnd = random.Random(uf + "ct")
                muns = municipios(uf)
                for i in range(5):
                    ibge, nome = rnd.choice(muns)
                    saude = i < 4
                    cnpj = str(10_000_000_000_000 + (h(f"{uf}{ibge}M") % 9_000_000_000_000))
                    fim = ag + timedelta(days=rnd.randint(-40, 500))
                    lote.append({"numeroControlePNCP": f"DEMO-{cnpj}-2-{i + 1:06d}/2026", "anoContrato": 2026, "sequencialContrato": i + 1,
                                 "orgaoEntidade": {"cnpj": cnpj, "razaoSocial": f"[DEMO] Fundo Municipal de Saúde de {nome}", "esferaId": "M"},
                                 "unidadeOrgao": {"ufSigla": uf, "municipioNome": nome, "codigoIbge": ibge, "nomeUnidade": "Unidade demonstração"},
                                 "objetoContrato": "[DEMONSTRAÇÃO] Fornecimento de medicamentos e material hospitalar" if saude else "[DEMONSTRAÇÃO] Locação de impressoras",
                                 "tipoPessoa": "PJ", "niFornecedor": f"{20_000_000_000_000 + h(uf + str(i)) % 9_000_000_000_000}",
                                 "nomeRazaoSocialFornecedor": "[DEMO] Fornecedora Exemplo Ltda", "valorGlobal": round(rnd.uniform(30_000, 900_000), 2),
                                 "dataAssinatura": (ag - timedelta(days=rnd.randint(10, 200))).strftime("%Y-%m-%d"),
                                 "dataVigenciaInicio": (ag - timedelta(days=100)).strftime("%Y-%m-%d"), "dataVigenciaFim": fim.strftime("%Y-%m-%d"),
                                 "tipoContrato": {"id": 1, "nome": "Contrato"}, "dataAtualizacao": ag.isoformat(timespec="seconds")})
            return self._pagina(lote, q, 500)
        if p.endswith("/pca/atualizacao"):
            cnpj = q.get("cnpj", [""])[0]
            rnd = random.Random("pca" + cnpj)
            itens = []
            for k, (desc, un, preco) in enumerate(rnd.sample(ITENS_SAUDE + ITENS_GERAIS, 7)):
                qtd = rnd.randint(50, 8000)
                itens.append({"numeroItem": k + 1, "descricaoItem": desc, "quantidadeEstimada": qtd, "valorUnitario": preco, "valorTotal": round(preco * qtd, 2),
                              "dataDesejada": (ag + timedelta(days=rnd.randint(30, 300))).strftime("%Y-%m-%d"), "classificacaoSuperiorNome": "Material de consumo"})
            return self._pagina([{"itens": itens, "codigoUnidade": "1", "nomeUnidade": "Unidade demonstração", "anoPca": ag.year,
                                  "orgaoEntidadeCnpj": cnpj, "orgaoEntidadeRazaoSocial": "[DEMO] Órgão de saúde", "idPcaPncp": f"{cnpj}-0-000001/{ag.year}",
                                  "dataAtualizacaoGlobalPCA": ag.isoformat(timespec="seconds")}], q, 500)
        self.send_error(404)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
