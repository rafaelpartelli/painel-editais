#!/usr/bin/env python3
"""Robo de editais: coleta contratacoes com propostas abertas na API de Consulta do PNCP e grava JSON
estatico por UF para o painel (sem servidor, sem banco).

Somente biblioteca padrao do Python (3.9+). Nenhuma credencial: as APIs de consulta do PNCP sao publicas.

Fases:
  coleta     completa (todas as UFs, /contratacoes/proposta) ou incremental (/contratacoes/atualizacao)
  fase 1     itens, documentos e historico de cada edital; reclassificacao do tema pelos itens
  fase 2     coleta incremental diaria + controle de situacao (suspenso, revogado, anulado)
  fase 3     contratos vigentes, precos de referencia e plano de contratacoes (PCA)

Etapas por regiao (Norte N, Nordeste NE, Centro-Oeste CO, Sudeste SE, Sul S):
  python3 robo/coletar_editais.py --regiao SE          # etapa do Sudeste: fases 1 e 2 so nas UFs da regiao
  python3 robo/coletar_editais.py --so-fase3           # etapa nacional: contratos, precos e PCA (sem coletar editais)
  Cada regiao tem o proprio cursor em dados/estado.json (etapas.<REGIAO>), entao uma falha em uma regiao
  nao atrasa nem refaz as outras. Orcamento da fase 1 por etapa: enriquecimento_regiao em config.json.

Uso:
  python3 robo/coletar_editais.py                      # modo automatico (completo 1x por semana, incremental nos demais dias)
  python3 robo/coletar_editais.py --modo completo      # forca a coleta completa
  python3 robo/coletar_editais.py --uf ES,MG           # so algumas UFs (coleta completa dessas UFs)
  python3 robo/coletar_editais.py --fases 1            # so itens/documentos (sem fase 3)
  python3 robo/coletar_editais.py --base-url http://127.0.0.1:8765/api/consulta/v1 --pncp-url http://127.0.0.1:8765/api/pncp/v1  # testes

Saidas (pasta dados/):
  uf/<UF>.json        editais abertos da UF (campos enxutos)
  det/<UF>.json       itens, documentos e historico por edital (carregado so ao abrir o detalhe)
  contratos/<UF>.json, precos/<UF>.json, pca/<UF>.json    fase 3
  resumo.json         totais por UF, por modalidade e por municipio (alimenta os mapas)
  meta.json           data/hora da coleta, escopo, modo, UFs com erro, fonte
  estado.json         cursores do robo (nao e lido pelo painel)
"""
import argparse
import os
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pncp import (BASE_CONSULTA, BASE_PNCP, ESFERAS, FUSO, MODALIDADES, ORDEM_ETAPAS, PORTAL, RAIZ, REGIOES, UFS,  # noqa: E402
                  Classificador, ainda_aberto, carregar_config, estado_situacao, gravar_json, hoje_ymd, ler_json, num,
                  paginar, pegar, ufs_da_regiao)
import fase1_itens  # noqa: E402
import fase2_incremental  # noqa: E402
import fase3_inteligencia  # noqa: E402


def normalizar(bruto, cls, agora_iso):
    org = bruto.get("orgaoEntidade") or {}
    uni = bruto.get("unidadeOrgao") or {}
    cnpj, ano, seq = org.get("cnpj"), bruto.get("anoCompra"), bruto.get("sequencialCompra")
    mod_id = bruto.get("modalidadeId")
    objeto = (bruto.get("objetoCompra") or "").strip()
    razao = (org.get("razaoSocial") or "").strip()
    cats = cls.categorias(objeto, razao + " " + (uni.get("nomeUnidade") or ""))
    ibge = uni.get("codigoIbge")
    sit = bruto.get("situacaoCompraNome")
    return {
        "id": bruto.get("numeroControlePNCP") or f"{cnpj}-{ano}-{seq}",
        "cnpj": cnpj, "seq": seq,
        "uf": uni.get("ufSigla"),
        "municipio": uni.get("municipioNome"),
        "ibge": str(ibge) if ibge else None,
        "orgao": razao,
        "unidade": uni.get("nomeUnidade"),
        "esfera": ESFERAS.get(org.get("esferaId"), org.get("esferaId")),
        "objeto": objeto,
        "modalidade": bruto.get("modalidadeNome") or MODALIDADES.get(mod_id),
        "modalidade_id": mod_id,
        "disputa": bruto.get("modoDisputaNome"),
        "srp": bool(bruto.get("srp")),
        "situacao": sit,
        "estado": estado_situacao(sit),
        "valor": num(bruto.get("valorTotalEstimado")),
        "numero": bruto.get("numeroCompra"),
        "ano": ano,
        "processo": bruto.get("processo"),
        "publicado": bruto.get("dataPublicacaoPncp"),
        "abertura": bruto.get("dataAberturaProposta"),
        "encerramento": bruto.get("dataEncerramentoProposta"),
        "atualizado": bruto.get("dataAtualizacaoGlobal") or bruto.get("dataAtualizacao"),
        "link": f"{PORTAL}/editais/{cnpj}/{ano}/{seq}" if cnpj and ano and seq else None,
        "origem": bruto.get("linkSistemaOrigem"),
        "cat": cats,
        "visto": agora_iso[:10],
    }


def manter(ed, agora, escopo):
    """Edital fica na lista: nao revogado/anulado, ainda aberto e (no escopo saude) com tema de saude."""
    if ed["estado"] == "fora" or not ainda_aberto(ed.get("encerramento"), agora):
        return False
    return escopo != "saude" or bool(ed["cat"])


def buscar_uf(base, uf, hoje, tam_pagina, pausa, modalidade=None):
    """Percorre todas as paginas de contratacoes/proposta de uma UF."""
    params = {"dataFinal": hoje, "uf": uf}
    if modalidade:
        params["codigoModalidadeContratacao"] = modalidade
    itens, _ = paginar(base, "/contratacoes/proposta", params, tam_pagina, pausa, rotulo=uf)
    return itens


def buscar_uf_com_plano_b(base, uf, hoje, tam_pagina, pausa):
    """Tenta sem modalidade; se a API exigir, percorre cada modalidade."""
    try:
        return buscar_uf(base, uf, hoje, tam_pagina, pausa)
    except RuntimeError as e:
        if "HTTP 400" not in str(e):
            raise
        print(f"  [{uf}] API pediu modalidade; varrendo as {len(MODALIDADES)} modalidades", flush=True)
        todos = []
        for cod in MODALIDADES:
            todos.extend(buscar_uf(base, uf, hoje, tam_pagina, pausa, modalidade=cod))
        return todos


def arq_uf(saida, uf):
    return os.path.join(saida, "uf", f"{uf}.json")


def ufs_da_execucao(a):
    """UFs desta execucao: --uf (lista), --regiao (etapa regional) ou todas."""
    if a.uf:
        return [u.strip().upper() for u in a.uf.split(",")]
    if a.regiao:
        return ufs_da_regiao(a.regiao)
    return list(UFS)


def coleta_completa(a, cfg, cls, escopo, agora, agora_iso, saida, por_uf, extras, erros):
    tam = a.tam_pagina or cfg.get("tamanho_pagina", 50)
    ufs = ufs_da_execucao(a)
    # dataFinal da consulta de propostas abertas e um LIMITE: traz o que encerra ate essa data.
    hoje = (agora + timedelta(days=cfg.get("janela_dias", 180))).strftime("%Y%m%d")
    print(f"Coleta COMPLETA. Propostas abertas com encerramento ate {hoje}", flush=True)
    # As UFs com o arquivo mais antigo (ou ausente) vem primeiro: se o tempo acabar, a proxima rodada
    # retoma de onde esta rodada parou, em vez de recomecar sempre em AC.
    ufs = sorted(ufs, key=lambda u: ler_json(arq_uf(saida, u), {}).get("atualizado_em") or "")
    fim = time.time() + a.tempo_max_min * 60
    for uf in ufs:
        if time.time() > fim:
            erros[uf] = f"adiada: orcamento de {a.tempo_max_min:g} min da coleta esgotado"[:300]
            print(f"[{uf}] ADIADA: orcamento de tempo esgotado (ficara para a proxima rodada)", flush=True)
            continue
        anterior = {e["id"]: e for e in ler_json(arq_uf(saida, uf), {}).get("editais", [])}
        print(f"[{uf}] coletando...", flush=True)
        try:
            brutos = buscar_uf_com_plano_b(a.base_url, uf, hoje, tam, a.pausa)
        except Exception as e:   # qualquer falha de uma UF nao derruba as demais
            erros[uf] = f"{type(e).__name__}: {e}"[:300]
            print(f"[{uf}] ERRO: {e}", file=sys.stderr, flush=True)
            continue   # preserva o ultimo arquivo bom; nao zera a UF por falha de rede
        editais, vistos, cand = {}, set(), []
        for b in brutos:
            ed = normalizar(b, cls, agora_iso)
            if ed["id"] in vistos or ed["estado"] == "fora" or not ainda_aberto(ed["encerramento"], agora):
                continue
            vistos.add(ed["id"])
            ant = anterior.get(ed["id"])
            if ant:
                ed["visto"] = ant.get("visto", ed["visto"])
                for c in fase2_incremental.CAMPOS_ENRIQ:   # nao perde o que a fase 1 ja trouxe
                    if ant.get(c) is not None:
                        ed[c] = ant[c]
                if ant.get("cat_fonte") == "itens":
                    ed["cat"] = sorted((set(ed["cat"]) | set(ant["cat"])) - {"orgao_saude"} if len(set(ed["cat"]) | set(ant["cat"])) > 1 else set(ed["cat"]))
            if manter(ed, agora, escopo):
                editais[ed["id"]] = ed
            elif escopo == "saude" and cls.objeto_generico(ed["objeto"]):
                cand.append(ed)
        por_uf[uf] = editais
        extras[uf] = cand
        # grava a UF ja: se o job for encerrado depois, o que foi coletado nao se perde
        gravar_json(arq_uf(saida, uf), {"uf": uf, "atualizado_em": agora_iso,
                                         "editais": sorted(editais.values(), key=lambda e: (e.get("encerramento") or "9999"))})
        print(f"[{uf}] {len(editais)} editais ({len(brutos)} brutos, {len(cand)} candidatos por itens)", flush=True)
    return ufs


def coleta_incremental(a, cfg, cls, escopo, agora, agora_iso, saida, por_uf, extras, erros, estado):
    inc = cfg.get("incremental", {})
    ufs = ufs_da_execucao(a)
    ult = datetime.fromisoformat(estado["ultima_atualizacao"])
    desde = (ult - timedelta(days=inc.get("sobreposicao_dias", 1))).strftime("%Y%m%d")
    ate = hoje_ymd(agora)
    print(f"Coleta INCREMENTAL. Atualizacoes de {desde} a {ate}", flush=True)
    brutos, erros_mod = fase2_incremental.coletar_atualizacoes(a.base_url, desde, ate, ufs, inc, 50, a.pausa)
    por_dict = {uf: {e["id"]: e for e in ler_json(arq_uf(saida, uf), {}).get("editais", [])} for uf in ufs}
    st = fase2_incremental.aplicar_atualizacoes(brutos, por_dict, ufs, cls, normalizar, manter, agora, agora_iso, escopo,
                                                extras, 10**9)
    for uf, d in por_dict.items():
        # o que venceu desde a ultima coleta sai da lista
        por_uf[uf] = {k: e for k, e in d.items() if ainda_aberto(e.get("encerramento"), agora) and e.get("estado") != "fora"}
    for k, v in erros_mod.items():
        erros[f"atualizacao:{k}"] = v
    st["lidos"] = len(brutos)
    return ufs, st


def montar_resumo(por_uf, agora_iso):
    hoje = agora_iso[:10]
    ufs, modal, cat = {}, {}, {}
    for uf, todos in por_uf.items():
        lista = [e for e in todos if e.get("estado") != "suspensa"]   # o painel esconde suspensos por padrao
        muns = {}
        for e in lista:
            m = muns.setdefault(e.get("ibge") or "sem", {"n": 0, "valor": 0.0, "nome": e.get("municipio")})
            m["n"] += 1
            m["valor"] += e.get("valor") or 0
            modal[e.get("modalidade")] = modal.get(e.get("modalidade"), 0) + 1
            for c in e.get("cat") or []:
                cat[c] = cat.get(c, 0) + 1
        if lista or todos:
            ufs[uf] = {"n": len(lista),
                       "novos": sum(1 for e in lista if e.get("visto") == hoje),
                       "suspensos": len(todos) - len(lista),
                       "valor": round(sum(e.get("valor") or 0 for e in lista), 2),
                       "municipios": {k: {"n": v["n"], "valor": round(v["valor"], 2), "nome": v["nome"]} for k, v in muns.items()}}
    return {"atualizado_em": agora_iso, "ufs": ufs,
            "modalidades": dict(sorted(modal.items(), key=lambda x: -x[1])),
            "categorias": dict(sorted(cat.items(), key=lambda x: -x[1]))}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--uf", help="lista separada por virgula (padrao: todas)")
    ap.add_argument("--escopo", choices=["saude", "todos"])
    ap.add_argument("--saida", default=os.path.join(RAIZ, "dados"))
    ap.add_argument("--base-url", default=BASE_CONSULTA)
    ap.add_argument("--pncp-url", help="base da API de integracao (itens, arquivos, historico, resultados)")
    ap.add_argument("--pausa", type=float, default=0.4, help="segundos entre chamadas")
    ap.add_argument("--tam-pagina", type=int)
    ap.add_argument("--tempo-max-min", type=float, default=75.0,
                    help="orcamento de tempo da coleta completa (UFs restantes ficam para a proxima rodada)")
    ap.add_argument("--modo", choices=["auto", "completo", "incremental"], default="auto")
    ap.add_argument("--fases", default=None, help="fases ativas: 1 (itens), 2 (incremental), 3 (contratos, precos, PCA). "
                    "Padrao: 1,2,3; com --regiao, 1,2; com --so-fase3, 3")
    ap.add_argument("--tempo-fase1-min", type=float, help="limite de tempo da fase 1 nesta execucao (padrao: config.json)")
    ap.add_argument("--tempo-fase3-min", type=float, help="limite de tempo da fase 3 (repartido entre contratos, precos e PCA)")
    ap.add_argument("--regiao", help="etapa regional: N, NE, CO, SE e/ou S (lista separada por virgula)")
    ap.add_argument("--so-fase3", action="store_true", help="etapa nacional: so contratos, precos e PCA, sem coletar editais")
    a = ap.parse_args()
    if a.so_fase3 and (a.regiao or a.uf):
        ap.error("--so-fase3 nao combina com --regiao nem --uf")
    if a.regiao:
        try:
            ufs_da_regiao(a.regiao)
        except ValueError as e:
            ap.error(str(e))
    if a.fases is None:
        a.fases = "3" if a.so_fase3 else ("1,2" if a.regiao else "1,2,3")

    cfg = carregar_config()
    escopo = a.escopo or cfg.get("escopo", "saude")
    base_pncp = a.pncp_url or (BASE_PNCP if a.base_url == BASE_CONSULTA else a.base_url.replace("/consulta/", "/pncp/"))
    fases = {f.strip() for f in a.fases.split(",")}
    cls = Classificador(cfg)
    t0 = time.time()
    agora = datetime.now(FUSO)
    agora_iso = agora.isoformat(timespec="seconds")
    saida = a.saida

    estado = ler_json(os.path.join(saida, "estado.json"), {})
    meta_ant = ler_json(os.path.join(saida, "meta.json"), {})
    inc = cfg.get("incremental", {})
    ufs_run = ufs_da_execucao(a)
    regional = bool(a.regiao) and not a.uf
    # cursor desta execucao: nacional (campos antigos de estado.json) ou da etapa regional (estado["etapas"][regiao])
    chave = a.regiao.strip().upper() if regional else None
    if regional:
        cur = estado.setdefault("etapas", {}).setdefault(chave, {})
        for k in ("ultima_completa", "ultima_atualizacao"):   # primeira etapa regional herda o cursor nacional
            if not cur.get(k) and estado.get(k):
                cur[k] = estado[k]
    else:
        cur = estado

    por_uf, extras, erros, st_inc = {}, {}, {}, {}
    ufs_tocadas, modo = [], "nenhum"
    if not a.so_fase3:
        modo = a.modo
        if modo == "auto":
            precisa_completo = (not cur.get("ultima_completa") or not cur.get("ultima_atualizacao")
                                or "2" not in fases or not inc.get("ativo", True) or bool(a.uf)
                                or (agora - datetime.fromisoformat(cur["ultima_completa"])).days >= inc.get("completo_a_cada_dias", 7)
                                or any(not os.path.exists(arq_uf(saida, u)) for u in ufs_run))
            modo = "completo" if precisa_completo else "incremental"
        if modo == "incremental" and not cur.get("ultima_atualizacao"):
            modo = "completo"
        if modo == "completo":
            ufs_tocadas = coleta_completa(a, cfg, cls, escopo, agora, agora_iso, saida, por_uf, extras, erros)
        else:
            ufs_tocadas, st_inc = coleta_incremental(a, cfg, cls, escopo, agora, agora_iso, saida, por_uf, extras, erros, cur)

    # UFs nao tocadas nesta rodada (ou com erro) continuam com o arquivo anterior
    for uf in UFS:
        if uf not in por_uf:
            por_uf[uf] = {e["id"]: e for e in ler_json(arq_uf(saida, uf), {}).get("editais", [])
                          if ainda_aberto(e.get("encerramento"), agora) and e.get("estado") != "fora"}
    listas = {uf: sorted(d.values(), key=lambda e: (e.get("encerramento") or "9999")) for uf, d in por_uf.items()}
    for uf in ufs_tocadas:
        if f"{uf}" in erros:
            continue
        gravar_json(arq_uf(saida, uf), {"uf": uf, "atualizado_em": agora_iso, "editais": listas[uf]})

    # ---- fase 1: itens, documentos, historico (na etapa regional, so as UFs da regiao)
    st1 = {}
    enr = dict(cfg.get("enriquecimento", {}))
    if regional:
        enr.update(cfg.get("enriquecimento_regiao", {}))
    if a.tempo_fase1_min is not None:
        enr["tempo_max_min"] = a.tempo_fase1_min
    if "1" in fases and enr.get("ativo", True) and not a.so_fase3:
        orc = fase1_itens.Orcamento(enr.get("max_chamadas", 3000), enr.get("tempo_max_min", 60))
        alvo = {uf: listas[uf] for uf in ufs_run} if regional else listas
        print(f"Fase 1: itens, documentos e historico ({'regiao ' + chave if regional else 'todas as UFs'})", flush=True)
        st1, mudou = fase1_itens.enriquecer(saida, alvo, extras, enr, base_pncp, cls, min(a.pausa, enr.get("pausa", 0.25)), orc, agora_iso)
        for uf in mudou:
            gravar_json(arq_uf(saida, uf), {"uf": uf, "atualizado_em": agora_iso, "editais": listas[uf]})
        print(f"[fase1] {st1}", flush=True)

    # ---- resumo, meta e estado (o painel ja funciona mesmo que a fase 3 falhe)
    erros_uf = {k: v for k, v in erros.items() if k in UFS}
    meta = dict(meta_ant) if (regional or a.so_fase3) else {}
    if not a.so_fase3:
        resumo = montar_resumo(listas, agora_iso)
        gravar_json(os.path.join(saida, "resumo.json"), resumo)
        cobriu = len(ufs_tocadas) == len(ufs_run) and not erros
        if modo == "completo" and not erros_uf and not a.uf:
            cur["ultima_completa"] = agora_iso
        if cobriu:   # cursor so avanca quando todas as UFs da execucao foram cobertas
            cur["ultima_atualizacao"] = agora_iso
        avisos = {k: v for k, v in erros.items() if k not in UFS}
        meta.update({
            "atualizado_em": agora_iso, "escopo": escopo,
            "fonte": "PNCP, API de Consulta (pncp.gov.br)",
            "demo": a.base_url != BASE_CONSULTA,   # base diferente do PNCP = dados de teste, o painel avisa
        })
        if regional:
            # preserva o que as outras regioes ja registraram e troca so o que e desta regiao
            meta["modo"] = "etapas"
            meta["ufs_com_erro"] = {k: v for k, v in (meta_ant.get("ufs_com_erro") or {}).items() if k not in ufs_run} | erros_uf
            meta["avisos"] = {k: v for k, v in (meta_ant.get("avisos") or {}).items() if not k.startswith(f"{chave}:")} | {f"{chave}:{k}": v for k, v in avisos.items()}
            etapas = meta.setdefault("etapas", {})
            etapas[chave] = {"regiao": REGIOES[chave][0] if chave in REGIOES else chave, "em": agora_iso, "modo": modo,
                             "ufs": ufs_run, "ufs_com_erro": sorted(erros_uf), "fase1": st1 or None,
                             "incremental": st_inc or None, "duracao_s": round(time.time() - t0), "completa_ok": bool(modo == "completo" and cobriu)}
            meta["fase1"] = _somar([e.get("fase1") for e in etapas.values()])
            meta["incremental"] = _somar([e.get("incremental") for e in etapas.values()])
            meta["ultima_completa"] = min((c.get("ultima_completa") or "" for c in estado.get("etapas", {}).values()), default=None) or None
        else:
            meta.update({
                "modo": modo, "ufs_com_erro": erros_uf, "avisos": avisos,
                "ultima_rodada_completa": agora_iso if (modo == "completo" and not erros and not a.uf and len(ufs_tocadas) == len(UFS)) else meta_ant.get("ultima_rodada_completa"),
                "ultima_completa": estado.get("ultima_completa"),
                "incremental": st_inc or meta_ant.get("incremental"),
                "fase1": st1 or meta_ant.get("fase1"),
                "fase3": meta_ant.get("fase3"),
            })
        gravar_json(os.path.join(saida, "meta.json"), meta)
        gravar_json(os.path.join(saida, "estado.json"), estado)

    # ---- fase 3: contratos, precos, PCA (etapa nacional, usa os editais ja gravados)
    if "3" in fases:
        orgs = {}
        for uf, lista in listas.items():
            for e in lista:
                if e.get("cnpj"):
                    orgs.setdefault(e["cnpj"], {"uf": uf, "ibge": e.get("ibge"), "mun": e.get("municipio"), "razao": e.get("orgao")})
        print("Fase 3: contratos, precos e PCA", flush=True)
        try:
            meta["fase3"] = fase3_inteligencia.rodar_fase3(
                saida, a.base_url, base_pncp, cfg, cls, estado, agora, a.pausa, orgs,
                limite_s=a.tempo_fase3_min * 60 if a.tempo_fase3_min else None,
                salvar=lambda: gravar_json(os.path.join(saida, "estado.json"), estado))
            meta["fase3"]["em"] = agora_iso
            meta["fase3"]["duracao_s"] = round(time.time() - t0)
        except Exception as e:   # falha da fase 3 nao apaga o que as outras etapas gravaram
            meta["fase3"] = dict(meta.get("fase3") or {}, erro=f"{type(e).__name__}: {e}"[:300], em_erro=agora_iso)
            print(f"[fase3] ERRO: {e}", file=sys.stderr, flush=True)
            gravar_json(os.path.join(saida, "meta.json"), meta)
            gravar_json(os.path.join(saida, "estado.json"), estado)
            sys.exit(2)
        gravar_json(os.path.join(saida, "meta.json"), meta)
        gravar_json(os.path.join(saida, "estado.json"), estado)

    if erros_uf:
        print(f"Concluido com erro em {len(erros_uf)} UF(s): {', '.join(erros_uf)}", file=sys.stderr)
        # Falha total (nenhuma UF coletada) derruba o job; falha parcial nao.
        sys.exit(2 if len(erros_uf) == len(ufs_run) else 0)


def _somar(blocos):
    """Soma os contadores numericos dos blocos de etapas (para o resumo geral de meta.json)."""
    tot = {}
    for b in blocos:
        for k, v in (b or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                tot[k] = tot.get(k, 0) + v
    return tot or None


if __name__ == "__main__":
    main()
