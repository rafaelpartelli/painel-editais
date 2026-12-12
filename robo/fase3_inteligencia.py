"""Fase 3: inteligencia de mercado alem do edital aberto.

  contratos  /contratos/atualizacao      -> dados/contratos/<UF>.json  (contratos de saude vigentes, a vencer)
  precos     compras homologadas + itens + resultados -> dados/precos/<UF>.json  (preco de referencia por item)
  pca        /pca/atualizacao            -> dados/pca/<UF>.json  (o que o orgao planeja comprar no ano)

Cada subfase tem limite de chamadas e continua de onde parou na rodada seguinte (cursor em dados/estado.json).
Dados de pessoa fisica (fornecedor) nao sao publicados: so nome de pessoa juridica.
"""
import os
import re
import time
import urllib.parse
from datetime import datetime, timedelta

from pncp import (MODALIDADES, PORTAL, chave_item, estado_situacao, gravar_json, hoje_ymd, lista_de, ler_json,
                  mediana, norm, num, paginar, pegar)


# Orcamento de tempo da subfase em curso (epoch). Sem limite quando fim for None.
_PRAZO = {"fim": None}


def _acabou():
    return _PRAZO["fim"] is not None and time.time() > _PRAZO["fim"]


def _dias(desde, ate):
    """Dias (AAAAMMDD) de 'desde' a 'ate', inclusive. Janelas de um dia permitem parar e retomar."""
    d, fim = datetime.strptime(desde, "%Y%m%d"), datetime.strptime(ate, "%Y%m%d")
    while d <= fim:
        yield d.strftime("%Y%m%d")
        d += timedelta(days=1)


def _ymd_menos(ymd, dias):
    return (datetime.strptime(ymd, "%Y%m%d") - timedelta(days=dias)).strftime("%Y%m%d")


def _local(b):
    org, uni = b.get("orgaoEntidade") or {}, b.get("unidadeOrgao") or {}
    return org, uni, (uni.get("ufSigla") or "")


# ------------------------------------------------------------------ contratos
def coletar_contratos(saida, base, cfg, cls, estado, agora, pausa, orgs):
    c = cfg["contratos"]
    ate = hoje_ymd(agora)
    desde = _ymd_menos(estado["contratos_ate"], 1) if estado.get("contratos_ate") else hoje_ymd(agora, -c["janela_inicial_dias"])
    brutos, ate_ok = [], None
    for d in _dias(desde, ate):
        if ate_ok and _acabou():   # sempre conclui ao menos um dia; o resto fica para a proxima rodada
            print(f"  [contratos] orcamento de tempo esgotado em {ate_ok}; retoma na proxima rodada", flush=True)
            break
        lote, _ = paginar(base, "/contratos/atualizacao", {"dataInicial": d, "dataFinal": d}, c["tam_pagina"], pausa,
                          c["max_paginas"], rotulo=f"contratos {d}")
        brutos.extend(lote)
        ate_ok = d
    ate = ate_ok or ate
    novos = {}
    for b in brutos:
        org, uni, uf = _local(b)
        objeto = (b.get("objetoContrato") or "").strip()
        razao = org.get("razaoSocial") or ""
        cats = cls.categorias(objeto, f"{razao} {uni.get('nomeUnidade') or ''}")
        if not uf or not cats:
            continue
        cnpj, ano, seq = org.get("cnpj"), b.get("anoContrato"), b.get("sequencialContrato")
        pj = (b.get("tipoPessoa") or "").upper() in ("PJ", "J")
        ni = re.sub(r"\D", "", str(b.get("niFornecedor") or ""))
        tipo = b.get("tipoContrato") or {}
        novos.setdefault(uf, {})[b.get("numeroControlePNCP") or f"{cnpj}-{ano}-{seq}"] = {
            "id": b.get("numeroControlePNCP") or f"{cnpj}-{ano}-{seq}",
            "cnpj": cnpj, "uf": uf, "municipio": uni.get("municipioNome"), "ibge": str(uni.get("codigoIbge") or "") or None,
            "orgao": razao, "esfera": org.get("esferaNome") or org.get("esferaId"),
            "objeto": objeto[:300], "cat": cats,
            "forn": (b.get("nomeRazaoSocialFornecedor") or "")[:90] if pj else "Pessoa física",
            "forn_ni": ni if pj and len(ni) == 14 else None,
            "valor": num(b.get("valorGlobal")) or num(b.get("valorInicial")),
            "assinatura": b.get("dataAssinatura"), "ini": b.get("dataVigenciaInicio"), "fim": b.get("dataVigenciaFim"),
            "tipo": tipo.get("nome") if isinstance(tipo, dict) else None,
            "link": f"{PORTAL}/contratos/{cnpj}/{ano}/{seq}" if cnpj and ano and seq else None,
            "atual": b.get("dataAtualizacao"),
        }
        if cnpj:
            orgs.setdefault(cnpj, {"uf": uf, "ibge": str(uni.get("codigoIbge") or "") or None,
                                   "mun": uni.get("municipioNome"), "razao": razao})
    hoje = agora.strftime("%Y-%m-%d")
    um_ano = (agora - timedelta(days=365)).strftime("%Y-%m-%d")
    total, a_vencer = 0, 0
    for uf in {u for u in estado.get("ufs_contratos", [])} | set(novos):
        arq = os.path.join(saida, "contratos", f"{uf}.json")
        atuais = {r["id"]: r for r in ler_json(arq, {}).get("contratos", [])}
        atuais.update(novos.get(uf, {}))
        vivos = []
        for r in atuais.values():
            fim = (r.get("fim") or "")[:10]
            if (fim and fim >= hoje) or (not fim and (r.get("assinatura") or "")[:10] >= um_ano):
                vivos.append(r)
        vivos.sort(key=lambda r: (r.get("fim") or "9999"))
        gravar_json(arq, {"uf": uf, "atualizado_em": agora.isoformat(timespec="seconds"), "contratos": vivos})
        total += len(vivos)
    estado["ufs_contratos"] = sorted({u for u in estado.get("ufs_contratos", [])} | set(novos))
    estado["contratos_ate"] = ate
    return {"lidos": len(brutos), "saude_novos": sum(len(v) for v in novos.values()), "vigentes": total,
            "coletado_ate": ate, "completo": ate >= hoje_ymd(agora)}


# ------------------------------------------------------------------ precos
def _enfileirar_compras(base, cfg, cls, estado, agora, pausa):
    p = cfg["precos"]
    ate = hoje_ymd(agora)
    desde = _ymd_menos(estado["precos_ate"], 1) if estado.get("precos_ate") else hoje_ymd(agora, -p["janela_inicial_dias"])
    fila = estado.setdefault("precos_fila", [])
    ja = {f["id"] for f in fila}
    erros = 0
    ate_ok = None
    for d in _dias(desde, ate):
        if ate_ok and _acabou():
            print(f"  [precos] orcamento de tempo esgotado em {ate_ok}; retoma na proxima rodada", flush=True)
            break
        erros_dia = 0
        lote_dia = []
        for cod in MODALIDADES:
            try:
                lote, _ = paginar(base, "/contratacoes/atualizacao",
                                  {"dataInicial": d, "dataFinal": d, "codigoModalidadeContratacao": cod}, 50, pausa,
                                  max_paginas=300, rotulo=f"precos {d} mod {cod}")
            except RuntimeError:
                erros_dia += 1
                continue
            lote_dia.extend(lote)
        erros += erros_dia
        if erros_dia:    # dia com falha: nao avanca alem do ultimo dia completo
            break
        ate_ok = d
        _enfileirar_lote(lote_dia, cls, fila, ja)
    if ate_ok:
        estado["precos_ate"] = ate_ok
    del fila[:-3000]    # limite da fila
    return erros


def _enfileirar_lote(lote, cls, fila, ja):
    for b in lote:
        org, uni, uf = _local(b)
        hom = num(b.get("valorTotalHomologado"))
        if not uf or not hom or hom <= 0 or estado_situacao(b.get("situacaoCompraNome")) == "fora":
            continue
        razao = org.get("razaoSocial") or ""
        if not cls.categorias(b.get("objetoCompra"), f"{razao} {uni.get('nomeUnidade') or ''}"):
            continue
        cid = b.get("numeroControlePNCP") or f"{org.get('cnpj')}-{b.get('anoCompra')}-{b.get('sequencialCompra')}"
        if cid in ja:
            continue
        ja.add(cid)
        fila.append({"id": cid, "cnpj": org.get("cnpj"), "ano": b.get("anoCompra"), "seq": b.get("sequencialCompra"),
                     "uf": uf, "mun": uni.get("municipioNome"), "orgao": razao[:70], "hom": hom,
                     "dt": (b.get("dataAtualizacaoGlobal") or b.get("dataPublicacaoPncp") or "")[:10]})


def coletar_precos(saida, base, base_pncp, cfg, cls, estado, agora, pausa):
    p = cfg["precos"]
    fim_total = _PRAZO["fim"]
    if fim_total is not None:   # metade do tempo para listar as compras, metade para ler itens e resultados
        _PRAZO["fim"] = time.time() + max(0, fim_total - time.time()) * 0.5
    erros = _enfileirar_compras(base, cfg, cls, estado, agora, pausa)
    _PRAZO["fim"] = fim_total
    fila = estado["precos_fila"]
    lotes = {}
    chamadas, compras_ok, itens_ok = 0, 0, 0
    while fila and compras_ok < p["max_compras"] and chamadas < p["max_chamadas"] and not _acabou():
        c = fila.pop(0)
        raiz = f"{base_pncp}/orgaos/{c['cnpj']}/compras/{c['ano']}/{c['seq']}"
        try:
            itens = lista_de(pegar(f"{raiz}/itens?" + urllib.parse.urlencode({"pagina": 1, "tamanhoPagina": 50}), tentativas=3, timeout=45))
            chamadas += 1
            time.sleep(pausa)
            feitos = 0
            for it in itens:
                if not it.get("temResultado") or feitos >= p["max_itens_por_compra"] or chamadas >= p["max_chamadas"]:
                    continue
                res = lista_de(pegar(f"{raiz}/itens/{it.get('numeroItem')}/resultados", tentativas=3, timeout=45))
                chamadas += 1
                feitos += 1
                time.sleep(pausa)
                for r in res:
                    sit = norm(r.get("situacaoCompraItemResultadoNome"))
                    vu = num(r.get("valorUnitarioHomologado"))
                    if "cancel" in sit or r.get("dataCancelamento") or not vu or vu <= 0:
                        continue
                    cat = it.get("catalogo") or {}
                    desc = (it.get("descricao") or "").strip()
                    k = chave_item(cat.get("id"), it.get("catalogoCodigoItem"), desc)
                    forn = r.get("nomeRazaoSocialFornecedor") if (r.get("tipoPessoa") or "").upper() in ("PJ", "J") else "Pessoa física"
                    lotes.setdefault(c["uf"], []).append((k, desc, it.get("unidadeMedida"), {
                        "v": vu, "q": num(r.get("quantidadeHomologada")), "dt": (r.get("dataResultado") or c["dt"] or "")[:10],
                        "o": c["orgao"], "m": c["mun"], "f": (forn or "")[:60], "c": f"{c['id']}#{it.get('numeroItem')}"}))
                    itens_ok += 1
            compras_ok += 1
        except RuntimeError as e:
            print(f"  [preco {c['id']}] {str(e)[:140]}", flush=True)
    corte = (agora - timedelta(days=p["retencao_dias"])).strftime("%Y-%m-%d")
    for uf, regs in lotes.items():
        arq = os.path.join(saida, "precos", f"{uf}.json")
        base_uf = ler_json(arq, {}).get("itens", {})
        for k, desc, un, ob in regs:
            reg = base_uf.setdefault(k, {"d": desc[:160], "u": un, "obs": []})
            if any(o.get("c") == ob["c"] for o in reg["obs"]):
                continue
            reg["obs"].append(ob)
        for k, reg in list(base_uf.items()):
            reg["obs"] = sorted([o for o in reg["obs"] if (o.get("dt") or "9") >= corte], key=lambda o: o.get("dt") or "")[-p["max_obs_item"]:]
            if not reg["obs"]:
                del base_uf[k]
                continue
            vs = [o["v"] for o in reg["obs"]]
            reg.update({"n": len(vs), "mn": min(vs), "md": round(mediana(vs), 4), "mx": max(vs)})
        if len(base_uf) > p["max_chaves_uf"]:
            top = sorted(base_uf.items(), key=lambda kv: (-kv[1]["n"], kv[1]["obs"][-1].get("dt") or ""))[: p["max_chaves_uf"]]
            base_uf = dict(top)
        gravar_json(arq, {"uf": uf, "atualizado_em": agora.isoformat(timespec="seconds"), "itens": base_uf})
    return {"compras": compras_ok, "observacoes": itens_ok, "fila_restante": len(fila), "chamadas": chamadas, "erros_fila": erros}


# ------------------------------------------------------------------ PCA
def coletar_pca(saida, base, base_pncp, cfg, cls, estado, agora, pausa, orgs):
    p = cfg["pca"]
    ano, hoje = agora.year, hoje_ymd(agora)
    feitas = estado.setdefault("pca", {})
    ordem = sorted(orgs, key=lambda c: feitas.get(c, ""))[: p["max_orgaos"]]
    saida_uf = {}
    lidos = 0
    for cnpj in ordem:
        if lidos and _acabou():
            print("  [pca] orcamento de tempo esgotado; retoma na proxima rodada", flush=True)
            break
        org = orgs[cnpj]
        try:
            planos, _ = paginar(base, "/pca/atualizacao", {"dataInicio": f"{ano}0101", "dataFim": hoje, "cnpj": cnpj},
                                p["tam_pagina"], pausa, max_paginas=5)
        except RuntimeError as e:
            print(f"  [pca {cnpj}] {str(e)[:140]}", flush=True)
            continue
        feitas[cnpj] = agora.isoformat(timespec="seconds")
        for pl in planos:
            if pl.get("anoPca") not in (ano, ano + 1):
                continue
            itens = pl.get("itens") or []
            if not itens and pl.get("idPcaPncp"):
                m = re.search(r"-(\d+)/(\d{4})$", str(pl["idPcaPncp"]))
                if m:
                    try:
                        itens = lista_de(pegar(f"{base_pncp}/orgaos/{cnpj}/pca/{pl['anoPca']}/{int(m.group(1))}/itens", tentativas=3, timeout=45))
                    except RuntimeError:
                        itens = []
            saude = []
            for it in itens:
                txt = f"{it.get('descricaoItem') or ''} {it.get('classificacaoSuperiorNome') or ''} {it.get('nomeClassificacaoCatalogo') or ''}"
                cats = cls.categorias_texto(txt)
                if cats:
                    saude.append({"d": (it.get("descricaoItem") or "")[:140], "q": num(it.get("quantidadeEstimada")),
                                  "vt": num(it.get("valorTotal")), "dt": (it.get("dataDesejada") or "")[:10] or None,
                                  "cl": (it.get("classificacaoSuperiorNome") or "")[:60] or None, "cat": cats})
            lidos += 1
            if not saude:
                continue
            saude.sort(key=lambda x: -(x["vt"] or 0))
            rec = {"cnpj": cnpj, "orgao": pl.get("orgaoEntidadeRazaoSocial") or org["razao"], "uf": org["uf"], "municipio": org["mun"],
                   "ibge": org["ibge"], "ano": pl.get("anoPca"), "unidade": pl.get("nomeUnidade"),
                   "n_saude": len(saude), "total": round(sum(x["vt"] or 0 for x in saude), 2),
                   "itens": saude[: p["max_itens_orgao"]], "atual": (pl.get("dataAtualizacaoGlobalPCA") or "")[:10] or None}
            saida_uf.setdefault(org["uf"], {})[(cnpj, rec["ano"], rec["unidade"])] = rec
    for uf, novos in saida_uf.items():
        arq = os.path.join(saida, "pca", f"{uf}.json")
        atuais = {(r["cnpj"], r["ano"], r["unidade"]): r for r in ler_json(arq, {}).get("planos", [])}
        atuais.update(novos)
        planos = sorted(atuais.values(), key=lambda r: -(r["total"] or 0))
        gravar_json(arq, {"uf": uf, "atualizado_em": agora.isoformat(timespec="seconds"), "planos": planos})
    return {"orgaos_consultados": len(ordem), "planos_lidos": lidos, "planos_saude": sum(len(v) for v in saida_uf.values())}


def rodar_fase3(saida, base, base_pncp, cfg, cls, estado, agora, pausa, orgs, ativas=("contratos", "precos", "pca"),
                limite_s=None, salvar=None):
    """limite_s: tempo total (segundos) da fase 3, repartido entre as subfases; o que uma nao usa passa para a seguinte.
    salvar: funcao chamada ao fim de cada subfase para gravar o cursor (estado.json), de modo que um corte
    posterior (prazo, queda, reinicio) nao perca o que ja foi coletado."""
    out = {}
    inicio = time.time()
    fim_geral = inicio + limite_s if limite_s else None
    etapas = [("contratos", 0.35, lambda: coletar_contratos(saida, base, cfg, cls, estado, agora, pausa, orgs)),
              ("precos", 0.65, lambda: coletar_precos(saida, base, base_pncp, cfg, cls, estado, agora, pausa)),
              ("pca", 1.0, lambda: coletar_pca(saida, base, base_pncp, cfg, cls, estado, agora, pausa, orgs))]
    for nome, fracao, fn in etapas:
        if nome not in ativas or not cfg.get(nome, {}).get("ativo", True):
            continue
        # cada subfase recebe a fracao do que resta do tempo total
        if fim_geral is None:
            _PRAZO["fim"] = None
        elif nome == "pca":
            _PRAZO["fim"] = max(time.time() + 5.0, fim_geral)
        else:
            _PRAZO["fim"] = time.time() + max(5.0, (fim_geral - time.time()) * fracao)
        t0 = time.time()
        try:
            out[nome] = fn()
            out[nome]["duracao_s"] = round(time.time() - t0)
            print(f"[fase3 {nome}] {out[nome]}", flush=True)
        except Exception as e:  # uma subfase com erro nao derruba as demais
            out[nome] = {"erro": str(e)[:300]}
            print(f"[fase3 {nome}] ERRO: {e}", flush=True)
        if salvar:
            salvar()
    _PRAZO["fim"] = None
    return out
