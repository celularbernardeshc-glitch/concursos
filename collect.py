#!/usr/bin/env python3
"""Coletor de concursos: União (DOU), Belo Horizonte e municípios de MG (Querido Diário).

Só usa a biblioteca padrão do Python. Gera/atualiza o arquivo data.json.
Cada fonte roda isolada: se uma falhar, as outras continuam e o erro
aparece no campo "avisos" do data.json (a página mostra esse aviso).
"""
import hashlib
import html
import json
import re
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

OUT = Path("data.json")
DIAS_BUSCA = 7          # janela de busca nas execuções diárias
DIAS_PRIMEIRA = 30      # janela na primeira execução (sem data.json)
DIAS_HISTORICO = 120    # quanto tempo manter itens antigos
BELO_HORIZONTE = "3106200"  # código IBGE
UA = {"User-Agent": "Mozilla/5.0 (coletor-concursos-pessoal)"}

CONSULTAS = [
    '"edital de abertura" "concurso público"',
    '"abertura de inscrições" "concurso público"',
    '"concurso público" edital vagas',
]

POSITIVO = re.compile(r"concurso\s+p[úu]blico|edital\s+de\s+abertura|abertura\s+de\s+inscri", re.I)
NEGATIVO = re.compile(r"concurso\s+de\s+(projetos|beleza|poesia|fotografia|reda[çc][ãa]o)", re.I)


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def limpar(texto):
    texto = re.sub(r"<[^>]+>", "", texto or "")
    return re.sub(r"\s+", " ", html.unescape(texto)).strip()


def classificar(texto):
    """Devolve o tipo do ato, ou None se não parece concurso de verdade."""
    if not POSITIVO.search(texto) or NEGATIVO.search(texto):
        return None
    if re.search(r"retifica", texto, re.I):
        return "retificação"
    if re.search(r"homologa|resultado|convoca|nomea|classifica", texto, re.I):
        return "andamento"
    if re.search(r"edital\s+de\s+abertura|abertura\s+de\s+inscri|inscri[çc][õo]es\s+abertas", texto, re.I):
        return "abertura"
    return "outro"


def novo_item(esfera, fonte, titulo, data_pub, url, trecho):
    tipo = classificar(f"{titulo} {trecho}")
    if not tipo:
        return None
    return {
        "id": hashlib.sha1(f"{esfera}|{url}".encode()).hexdigest()[:16],
        "esfera": esfera,
        "fonte": fonte,
        "titulo": titulo,
        "data": data_pub,
        "url": url,
        "trecho": trecho[:600],
        "tipo": tipo,
    }


def querido_diario(territorios, desde, esfera):
    achados = []
    base = "https://api.queridodiario.ok.org.br/gazettes?"
    for consulta in CONSULTAS:
        params = [
            ("querystring", consulta),
            ("published_since", desde.isoformat()),
            ("excerpt_size", "500"),
            ("number_of_excerpts", "3"),
            ("size", "50"),
            ("sort_by", "descending_date"),
        ]
        params += [("territory_ids", t) for t in territorios]
        dados = json.loads(get(base + urllib.parse.urlencode(params)))
        for g in dados.get("gazettes", []):
            trecho = limpar(" … ".join(g.get("excerpts", [])))
            titulo = f"{g.get('territory_name', '')} – Diário Oficial de {g.get('date', '')}"
            item = novo_item(esfera, "Querido Diário", titulo, g.get("date", ""), g.get("url", ""), trecho)
            if item:
                achados.append(item)
    return achados


def dou(desde):
    """Busca no site do Diário Oficial da União (in.gov.br). Melhor esforço:
    o site não tem API oficial aberta, então lemos o JSON embutido na página."""
    achados = []
    for consulta in CONSULTAS[:2]:
        params = {
            "q": consulta,
            "s": "todos",
            "exactDate": "semana" if (date.today() - desde).days <= 7 else "mes",
            "sortType": "0",
            "delta": "30",
        }
        pagina = get("https://www.in.gov.br/consulta/-/buscar/dou?" + urllib.parse.urlencode(params))
        m = re.search(r'<script id="params"[^>]*>(.*?)</script>', pagina, re.S)
        if not m:
            raise RuntimeError("estrutura da página do DOU mudou (bloco 'params' não encontrado)")
        for r in json.loads(m.group(1)).get("jsonArray", []):
            titulo = limpar(r.get("title", "")) or limpar(r.get("artType", ""))
            orgao = limpar(r.get("hierarchyStr", ""))
            trecho = limpar(r.get("content", ""))
            url = "https://www.in.gov.br/web/dou/-/" + r.get("urlTitle", "")
            data_br = r.get("pubDate", "")  # dd/mm/aaaa
            try:
                data_iso = datetime.strptime(data_br, "%d/%m/%Y").date().isoformat()
            except ValueError:
                data_iso = date.today().isoformat()
            item = novo_item("União", "DOU", f"{titulo} – {orgao}".strip(" –"), data_iso, url, trecho)
            if item:
                achados.append(item)
    return achados


def estado_mg(desde):
    """A fazer: Diário Oficial de Minas Gerais (ainda sem fonte automática definida)."""
    raise NotImplementedError("Diário Oficial de MG ainda não implementado")


def main():
    antigos = {}
    primeira = not OUT.exists()
    if not primeira:
        try:
            for i in json.loads(OUT.read_text(encoding="utf-8")).get("itens", []):
                antigos[i["id"]] = i
        except (ValueError, KeyError):
            primeira = True
    desde = date.today() - timedelta(days=DIAS_PRIMEIRA if primeira else DIAS_BUSCA)

    fontes = [
        ("União (DOU)", lambda: dou(desde)),
        ("Belo Horizonte", lambda: querido_diario([BELO_HORIZONTE], desde, "Belo Horizonte")),
        ("Estado de MG", lambda: estado_mg(desde)),
    ]
    avisos, hoje = [], date.today().isoformat()
    for nome, fn in fontes:
        try:
            novos = fn()
            print(f"{nome}: {len(novos)} itens")
            for i in novos:
                if i["id"] in antigos:
                    i["coletado"] = antigos[i["id"]].get("coletado", hoje)
                else:
                    i["coletado"] = hoje
                antigos[i["id"]] = i
        except Exception as e:  # uma fonte quebrada não derruba as outras
            print(f"{nome}: ERRO {e}")
            avisos.append(f"{nome}: {e}")

    corte = (date.today() - timedelta(days=DIAS_HISTORICO)).isoformat()
    itens = [i for i in antigos.values() if i.get("data", "") >= corte]
    itens.sort(key=lambda i: (i.get("data", ""), i["titulo"]), reverse=True)
    OUT.write_text(
        json.dumps(
            {"atualizado": datetime.now(timezone.utc).isoformat(timespec="minutes"), "avisos": avisos, "itens": itens},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
