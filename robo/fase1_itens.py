"""Fase 1: enriquece os editais com itens, documentos e historico (API de integracao do PNCP,
consultas publicas) e reclassifica o tema de saude pelos itens, nao so pelo texto do objeto.

Saidas:
  dados/det/<UF>.json  {"det": {<id>: {v, em, itens[], n_itens, docs[], hist[]}}}  (carregado so ao abrir o detalhe)
  campos extras no edital (dados/uf/<UF>.json): n_itens, itens_resumo, itens_txt, n_docs, doc_edital,
  alterado_em, cat_fonte.
"""
import os
import time
import urllib.parse

from pncp import (chave_item, gravar_json, lista_de, ler_json, norm, num, pegar)


class Orcamento:
    """Limita chamadas e tempo da fase, para a coleta diaria sempre terminar."""

    def __init__(self, max_chamadas, tempo_max_min):
        self.restam = max_chamadas
        self.fim = time.time() + tempo_max_min * 60
        self.usadas = 0
        self.falhas_seguidas = 0

    def ok(self):
        return self.restam > 0 and time.time() < self.fim and self.falhas_seguidas < 15

    def gasta(self, n=1):
        self.restam -= n
        self.usadas += n


def _pegar_lista(url, orc):
    orc.gasta()
    try:
        corpo = pegar(url, tentativas=3, timeout=45)
        orc.falhas_seguidas = 0
        return lista_de(corpo)
    except RuntimeError as e:
        if "HTTP 404" in str(e) or "HTTP 204" in str(e):   # sem itens/documentos: nao e falha
            orc.falhas_seguidas = 0
            return []
        orc.falhas_seguidas += 1
        raise


def mapear_item(it):
    cat = it.get("catalogo") or {}
    desc = (it.get("descricao") or "").strip()
    return {
        "n": it.get("numeroItem"),
        "d": desc[:240],
        "q": num(it.get("quantidade")),
        "u": it.get("unidadeMedida"),
        "vu": num(it.get("valorUnitarioEstimado")),
        "vt": num(it.get("valorTotal")),
        "ncm": (it.get("ncmNbsDescricao") or "")[:80] or None,
        "k": chave_item(cat.get("id"), it.get("catalogoCodigoItem"), desc),
        "res": bool(it.get("temResultado")),
        "sit": it.get("situacaoCompraItemNome"),
    }


def buscar_detalhe(base_pncp, e, cfg, pausa, orc, com_historico):
    raiz = f"{base_pncp}/orgaos/{e['cnpj']}/compras/{e['ano']}/{e['seq']}"
    tam, maxp = cfg.get("tam_pagina_itens", 50), cfg.get("max_paginas_itens", 3)
    itens = []
    for pag in range(1, maxp + 1):
        if not orc.ok():
            raise RuntimeError("orcamento esgotado")
        lote = _pegar_lista(f"{raiz}/itens?" + urllib.parse.urlencode({"pagina": pag, "tamanhoPagina": tam}), orc)
        itens.extend(lote)
        time.sleep(pausa)
        if len(lote) < tam:
            break
    docs = []
    if orc.ok():
        for d in _pegar_lista(f"{raiz}/arquivos?" + urllib.parse.urlencode({"pagina": 1, "tamanhoPagina": 30}), orc):
            if d.get("statusAtivo") is False:
                continue
            docs.append({"t": (d.get("titulo") or "")[:140], "tp": d.get("tipoDocumentoNome"),
                         "url": d.get("url") or d.get("uri"), "pub": d.get("dataPublicacaoPncp")})
        time.sleep(pausa)
    hist = []
    if com_historico and orc.ok():
        for h in _pegar_lista(f"{raiz}/historico?" + urllib.parse.urlencode({"pagina": 1, "tamanhoPagina": 30}), orc):
            hist.append({"em": h.get("logManutencaoDataInclusao"), "tp": h.get("tipoLogManutencaoNome"),
                         "ct": h.get("categoriaLogManutencaoNome"), "j": (h.get("justificativa") or "")[:300],
                         "dc": h.get("documentoTitulo")})
        hist.sort(key=lambda x: x.get("em") or "", reverse=True)
        time.sleep(pausa)
    mapeados = [mapear_item(i) for i in itens]
    guardar = cfg.get("max_itens_guardados", 80)
    return {"itens": mapeados[:guardar], "n_itens": len(mapeados), "docs": docs[:15], "hist": hist[:30]}


def aplicar_detalhe(e, det, cls):
    """Copia o resumo do detalhe para o edital e reclassifica o tema pelos itens."""
    itens = det.get("itens") or []
    texto = " ".join(f"{i.get('d') or ''} {i.get('ncm') or ''}" for i in itens)
    cats_itens = cls.categorias_texto(texto) if texto.strip() else []
    # base = o que o objeto e o nome do orgao ja diziam; os itens acrescentam (e substituem o generico "orgao_saude")
    base = set(cls.categorias(e.get("objeto"), f"{e.get('orgao') or ''} {e.get('unidade') or ''}"))
    cat = set(base)
    if cats_itens:
        cat.discard("orgao_saude")
        cat |= set(cats_itens)
    e["cat"] = sorted(cat)
    e["cat_fonte"] = "itens" if (cat - base) else "objeto"
    e["n_itens"] = det.get("n_itens") or 0
    e["itens_resumo"] = [(i.get("d") or "")[:90] for i in itens[:3]]
    e["itens_txt"] = " | ".join((i.get("d") or "")[:60] for i in itens[:12])[:400]
    docs = det.get("docs") or []
    e["n_docs"] = len(docs)
    pref = next((d for d in docs if "edital" in norm(d.get("tp"))), None) or (docs[0] if docs else None)
    e["doc_edital"] = (pref or {}).get("url")
    alt = [h for h in (det.get("hist") or []) if not norm(h.get("tp")).startswith("inclus")]
    e["alterado_em"] = max((h.get("em") or "" for h in alt), default=None) or None


def enriquecer(saida, por_uf, extras, cfg, base_pncp, cls, pausa, orc, agora_iso):
    """por_uf: {uf: [editais]} (lista mutavel). extras: {uf: [editais candidatos fora do filtro de saude]}.
    Devolve estatisticas e a lista de UFs cujo arquivo de editais mudou."""
    st = {"consultados": 0, "do_cache": 0, "promovidos": 0, "falhas": 0, "pendentes": 0}
    mudou = set()
    dets = {uf: ler_json(os.path.join(saida, "det", f"{uf}.json"), {}).get("det", {}) for uf in por_uf}

    tarefas = []  # (prioridade, uf, edital, extra)
    for uf, lista in por_uf.items():
        for e in lista:
            tarefas.append((uf, e, False))
    def ja_avaliado(uf, e):   # candidato ja rejeitado na versao atual: nao gasta a cota nem chamadas
        d = dets.get(uf, {}).get(e["id"])
        return bool(d and d.get("rej") and e.get("atualizado") and d.get("v") == e["atualizado"])
    cand = [(uf, e) for uf, lst in extras.items() for e in lst if uf in dets and not ja_avaliado(uf, e)]
    cand.sort(key=lambda t: -(t[1].get("valor") or 0))
    for uf, e in cand[: cfg.get("max_candidatos_extra", 400)]:
        tarefas.append((uf, e, True))

    def valido(det, e):
        if not det:
            return False
        if e.get("atualizado"):
            return det.get("v") == e["atualizado"]
        return bool(det.get("em")) and det["em"][:10] == agora_iso[:10]

    # 1o os sem cache (novos), por prazo mais proximo; depois os alterados
    def prioridade(t):
        uf, e, extra = t
        d = dets[uf].get(e["id"])
        return (0 if not d else 1, e.get("encerramento") or "9999")
    tarefas.sort(key=prioridade)

    for uf, e, extra in tarefas:
        if not (e.get("cnpj") and e.get("ano") and e.get("seq")):
            continue
        d_old = dets[uf].get(e["id"])
        if d_old and d_old.get("rej") and valido(d_old, e):
            continue
        if valido(d_old, e) and not d_old.get("rej"):
            det = d_old
            st["do_cache"] += 1
        elif orc.ok():
            try:
                det = buscar_detalhe(base_pncp, e, cfg, pausa, orc, com_historico=bool(d_old) or e.get("estado") == "suspensa")
            except RuntimeError as err:
                if "orcamento" not in str(err):
                    st["falhas"] += 1
                    print(f"  [det {e['id']}] {str(err)[:160]}", flush=True)
                st["pendentes"] += 1
                det = d_old if d_old and not d_old.get("rej") else None
                if det is None:
                    continue
            else:
                det.update({"v": e.get("atualizado"), "em": agora_iso})
                dets[uf][e["id"]] = det
                st["consultados"] += 1
        else:
            st["pendentes"] += 1
            det = d_old if d_old and not d_old.get("rej") else None
            if det is None:
                continue
        aplicar_detalhe(e, det, cls)
        if extra:
            if e["cat"]:
                por_uf[uf].append(e)
                st["promovidos"] += 1
                mudou.add(uf)
            else:
                dets[uf][e["id"]] = {"v": e.get("atualizado"), "em": agora_iso, "rej": True}
        else:
            mudou.add(uf)

    for uf, lista in por_uf.items():
        ativos = {e["id"] for e in lista} | {e["id"] for e in extras.get(uf, [])}
        dets[uf] = {k: v for k, v in dets[uf].items() if k in ativos}
        gravar_json(os.path.join(saida, "det", f"{uf}.json"), {"uf": uf, "atualizado_em": agora_iso, "det": dets[uf]})
        lista.sort(key=lambda x: (x.get("encerramento") or "9999"))
    st["chamadas"] = orc.usadas
    return st, mudou
