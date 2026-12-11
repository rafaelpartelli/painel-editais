"""Funcoes comuns do robo de editais: HTTP com tentativas, classificador de saude,
situacao da compra e chaves de item. Somente biblioteca padrao (Python 3.9+)."""
import http.client
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BASE_CONSULTA = "https://pncp.gov.br/api/consulta/v1"
BASE_PNCP = "https://pncp.gov.br/api/pncp/v1"
PORTAL = "https://pncp.gov.br/app"
FUSO = timezone(timedelta(hours=-3))  # Brasilia

UFS = ["AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA",
       "PB", "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"]

# Regioes do IBGE: cada etapa do robo cobre uma regiao (codigo -> nome e UFs).
REGIOES = {
    "N": ("Norte", ["AC", "AM", "AP", "PA", "RO", "RR", "TO"]),
    "NE": ("Nordeste", ["AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"]),
    "CO": ("Centro-Oeste", ["DF", "GO", "MS", "MT"]),
    "SE": ("Sudeste", ["ES", "MG", "RJ", "SP"]),
    "S": ("Sul", ["PR", "RS", "SC"]),
}
ORDEM_ETAPAS = ["SE", "NE", "S", "CO", "N"]


def ufs_da_regiao(codigos):
    """'NE,S' -> lista de UFs, na ordem alfabetica; codigo invalido gera ValueError."""
    ufs = []
    for c in [x.strip().upper() for x in codigos.split(",") if x.strip()]:
        if c not in REGIOES:
            raise ValueError(f"regiao desconhecida: {c} (use {', '.join(REGIOES)})")
        ufs.extend(REGIOES[c][1])
    return sorted(set(ufs))


# Tabela de modalidades do PNCP (Lei 14.133/2021), usada so se a API nao trouxer o nome.
MODALIDADES = {1: "Leilão eletrônico", 2: "Diálogo competitivo", 3: "Concurso",
               4: "Concorrência eletrônica", 5: "Concorrência presencial",
               6: "Pregão eletrônico", 7: "Pregão presencial", 8: "Dispensa",
               9: "Inexigibilidade", 10: "Manifestação de interesse",
               11: "Pré-qualificação", 12: "Credenciamento", 13: "Leilão presencial"}

ESFERAS = {"F": "Federal", "E": "Estadual", "M": "Municipal", "D": "Distrital", "N": "Não se aplica"}


def norm(txt):
    txt = unicodedata.normalize("NFKD", txt or "")
    return "".join(c for c in txt if not unicodedata.combining(c)).lower()


def num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def ler_json(caminho, padrao):
    try:
        with open(caminho, encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, json.JSONDecodeError):
        return padrao


def gravar_json(caminho, obj):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(obj, fp, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, caminho)


def carregar_config():
    with open(os.path.join(RAIZ, "robo", "config.json"), encoding="utf-8") as fp:
        return json.load(fp)


def pegar(url, tentativas=7, timeout=60):
    """GET com tentativas, backoff e respeito a Retry-After (HTTP 429/5xx). Devolve JSON (dict ou lista)."""
    espera = 2.0
    ultimo = None
    for _ in range(tentativas):
        req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                   "User-Agent": "partelli-editais/2.0 (+https://partelli.pro)"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                corpo = r.read().decode("utf-8")
                if r.status == 204 or not corpo.strip():
                    return {"data": [], "totalPaginas": 0}
                return json.loads(corpo)
        except urllib.error.HTTPError as e:
            ultimo = e
            if e.code in (429, 500, 502, 503, 504):
                ra = e.headers.get("Retry-After")
                time.sleep(float(ra) if ra and ra.isdigit() else espera)
                espera = min(espera * 2, 60)
                continue
            detalhe = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"HTTP {e.code} em {url}: {detalhe}") from e
        except (urllib.error.URLError, http.client.HTTPException, OSError, json.JSONDecodeError) as e:
            # inclui RemoteDisconnected, reset de conexao, timeout e DNS: o PNCP derruba conexoes sob carga
            ultimo = e
            time.sleep(espera)
            espera = min(espera * 2, 60)
    raise RuntimeError(f"Falha apos {tentativas} tentativas em {url}: {ultimo}")


def lista_de(corpo):
    """A API devolve ora uma lista pura, ora {data:[...]}. Normaliza para lista."""
    if isinstance(corpo, list):
        return corpo
    if isinstance(corpo, dict):
        return corpo.get("data") or []
    return []


def paginar(base, caminho, params, tam_pagina, pausa, max_paginas=1000, rotulo=""):
    """Percorre todas as paginas de um endpoint paginado e devolve (itens, total_informado)."""
    itens, pagina, total_pag, total_reg = [], 1, 1, None
    while pagina <= total_pag and pagina <= max_paginas:
        p = dict(params, pagina=pagina, tamanhoPagina=tam_pagina)
        corpo = pegar(f"{base}{caminho}?" + urllib.parse.urlencode(p))
        itens.extend(lista_de(corpo))
        if isinstance(corpo, dict):
            total_pag = int(corpo.get("totalPaginas") or 0)
            total_reg = corpo.get("totalRegistros", total_reg)
        else:
            total_pag = pagina if len(corpo) < tam_pagina else pagina + 1
        pagina += 1
        time.sleep(pausa)
    if rotulo:
        aviso = "" if total_reg in (None, len(itens)) else "  <<< DIVERGENCIA"
        print(f"  [{rotulo}] API informou {total_reg} registros; baixados {len(itens)}{aviso}", flush=True)
    return itens, total_reg


class Classificador:
    """Marca cada edital com categorias de saude a partir do objeto, dos itens e do nome do orgao."""

    def __init__(self, cfg):
        self.cats = {nome: re.compile(r"\b(?:" + "|".join(norm(t) for t in termos) + r")", re.I)
                     for nome, termos in cfg["categorias"].items()}
        self.orgao = re.compile(r"\b(?:" + "|".join(norm(t) for t in cfg["orgaos_saude"]) + r")", re.I)
        self.obra = re.compile(r"\b(?:" + "|".join(norm(t) for t in cfg["obra_termos"]) + r")", re.I)
        self.local = re.compile(r"\b(?:" + "|".join(norm(t) for t in cfg["obra_locais_saude"]) + r")", re.I)
        gen = cfg.get("objeto_generico") or ["registro de precos"]
        self.generico = re.compile(r"\b(?:" + "|".join(norm(t) for t in gen) + r")", re.I)

    def categorias(self, objeto, orgao):
        o, g = norm(objeto), norm(orgao)
        achadas = [nome for nome, rx in self.cats.items() if rx.search(o)]
        if self.obra.search(o) and self.local.search(o):
            achadas.append("obras_saude")
        if not achadas and self.orgao.search(g):
            achadas.append("orgao_saude")
        return sorted(set(achadas))

    def categorias_texto(self, texto):
        """So pelas palavras-chave do texto (usado nos itens), sem regra de orgao."""
        t = norm(texto)
        return sorted({nome for nome, rx in self.cats.items() if rx.search(t)})

    def orgao_saude(self, nome):
        return bool(self.orgao.search(norm(nome)))

    def objeto_generico(self, objeto):
        return bool(self.generico.search(norm(objeto)))


def estado_situacao(nome):
    """'fora' (revogada, anulada, cancelada), 'suspensa' ou 'ok'."""
    n = norm(nome)
    if any(k in n for k in ("revog", "anulad", "cancelad")):
        return "fora"
    if "suspens" in n:
        return "suspensa"
    return "ok"


def ainda_aberto(encerramento, agora):
    if not encerramento:
        return True
    try:
        dt = datetime.fromisoformat(str(encerramento).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=FUSO)
        return dt >= agora
    except ValueError:
        return True


def chave_item(catalogo_id, codigo, descricao):
    """Chave estavel para agrupar o mesmo item entre editais: codigo de catalogo (CATMAT/CATSER) quando
    existe, senao o texto normalizado da descricao."""
    if codigo:
        return f"c{catalogo_id or 0}_{re.sub(r'[^0-9A-Za-z]', '', str(codigo))}"
    d = re.sub(r"[^a-z0-9 ]", " ", norm(descricao))
    d = re.sub(r"\s+", " ", d).strip()[:70]
    return "t" + d


def hoje_ymd(agora, dias=0):
    return (agora + timedelta(days=dias)).strftime("%Y%m%d")


def mediana(v):
    v = sorted(v)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2
