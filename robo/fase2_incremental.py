"""Fase 2: coleta incremental e controle de situacao.

Em vez de baixar de novo todos os editais abertos, consulta /contratacoes/atualizacao desde a ultima coleta
e aplica o que mudou: edital novo entra, revogado/anulado sai, suspenso fica sinalizado, prazo e valor sao atualizados.
Uma coleta completa semanal (config incremental.completo_a_cada_dias) reconcilia qualquer diferenca.
"""
from datetime import timedelta

from pncp import (MODALIDADES, ainda_aberto, estado_situacao, paginar)


def coletar_atualizacoes(base, desde, ate, ufs_alvo, cfg, tam, pausa):
    """Devolve (brutos, erros). desde/ate no formato AAAAMMDD. A API exige a modalidade; percorre as 13."""
    brutos, erros = [], {}
    por_uf = len(ufs_alvo) <= 5
    for cod in MODALIDADES:
        for uf in (ufs_alvo if por_uf else [None]):
            params = {"dataInicial": desde, "dataFinal": ate, "codigoModalidadeContratacao": cod}
            if uf:
                params["uf"] = uf
            try:
                lote, _ = paginar(base, "/contratacoes/atualizacao", params, tam, pausa,
                                  max_paginas=cfg.get("max_paginas_modalidade", 400), rotulo=f"atualizacao mod {cod}{' ' + uf if uf else ''}")
                brutos.extend(lote)
            except RuntimeError as e:
                erros[f"{cod}{uf or ''}"] = str(e)[:300]
    return brutos, erros


CAMPOS_ENRIQ = ("n_itens", "itens_resumo", "itens_txt", "n_docs", "doc_edital", "alterado_em", "cat_fonte")


def aplicar_atualizacoes(brutos, por_uf_dict, ufs_alvo, cls, normalizar, manter, agora, agora_iso, escopo, extras, max_extra):
    """por_uf_dict: {uf: {id: edital}} (mutavel). Devolve estatisticas."""
    st = {"novos": 0, "atualizados": 0, "removidos": 0, "suspensos": 0}
    vistos = set()
    for b in brutos:
        ed = normalizar(b, cls, agora_iso)
        uf = ed["uf"]
        if uf not in ufs_alvo or ed["id"] in vistos:
            continue
        vistos.add(ed["id"])
        lista = por_uf_dict[uf]
        antigo = lista.get(ed["id"])
        if antigo:
            if ed["estado"] == "fora" or not ainda_aberto(ed["encerramento"], agora):
                del lista[ed["id"]]
                st["removidos"] += 1
                continue
            ed["visto"] = antigo.get("visto", ed["visto"])
            for c in CAMPOS_ENRIQ:
                if antigo.get(c) is not None:
                    ed[c] = antigo[c]
            cat = set(ed["cat"]) | set(antigo.get("cat") or [])
            if len(cat) > 1:
                cat.discard("orgao_saude")
            ed["cat"] = sorted(cat)
            lista[ed["id"]] = ed
            st["atualizados"] += 1
            st["suspensos"] += ed["estado"] == "suspensa"
            continue
        if ed["estado"] == "fora" or not ainda_aberto(ed["encerramento"], agora):
            continue
        ab = ed.get("abertura")
        if ab and ainda_aberto(ab, agora + timedelta(days=1)):   # propostas so abrem depois de amanha: fora da lista de abertos
            continue
        if manter(ed, agora, escopo):
            lista[ed["id"]] = ed
            st["novos"] += 1
            st["suspensos"] += ed["estado"] == "suspensa"
        elif escopo == "saude" and cls.objeto_generico(ed["objeto"]) and len(extras.setdefault(uf, [])) < max_extra:
            extras[uf].append(ed)
    return st
