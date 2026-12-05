#!/usr/bin/env python3
"""Genera un candidato para revisión a partir de los PDF oficiales."""
import argparse
import concurrent.futures
import csv
import datetime as dt
import hashlib
import io
import json
import re
import subprocess
import sys
import unicodedata
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
import fitz
from PIL import Image

URL = "https://escolapiasvalencia.org/vida-escolar/menu-escolar/"
MONTHS = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
WEEKDAYS = "lunes martes miercoles jueves viernes".split()
TYPES = {
    "basal": "base", "general": "base", "sin huevo": "alergico_huevo",
    "sin gluten": "celiaco", "sin gluten sin legumbres": "celiaco_sin_legumbres",
    "sin pescado": "sin_pescado", "sin legumbres": "sin_legumbres",
    "sin lactosa": "sin_lactosa", "sin lactosa sin plv sin soja": "alergico_proteina_vaca_lactosa_soja",
    "infantil": "infantil",
}
MAX_BYTES = 16 * 1024 * 1024


def normalize(s):
    s = "".join(c for c in unicodedata.normalize("NFD", s.lower()) if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", s))


def fetch(url, limit=MAX_BYTES):
    if urlsplit(url).scheme != "https" or urlsplit(url).hostname != "escolapiasvalencia.org":
        raise ValueError(f"URL no oficial: {url}")
    with urlopen(Request(url, headers={"User-Agent": "EscolapiasMenuImporter/1.0"}), timeout=20) as res:
        if urlsplit(res.geturl()).hostname != "escolapiasvalencia.org":
            raise ValueError("Redirección fuera del dominio del colegio")
        body = res.read(limit + 1)
    if len(body) > limit:
        raise ValueError("Documento demasiado grande")
    return body


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.href, self.label = [], None, []

    def handle_starttag(self, name, attrs):
        if name == "a":
            self.href, self.label = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self.href:
            self.label.append(data)

    def handle_endtag(self, name):
        if name == "a" and self.href:
            self.links.append((urljoin(URL, self.href), " ".join(self.label)))
            self.href = None


def discover(html, month):
    parser = Links()
    parser.feed(html)
    name = MONTHS[month.month - 1]
    result = {}
    for url, label in parser.links:
        u = urlsplit(url)
        if u.scheme != "https" or u.hostname != "escolapiasvalencia.org" or not u.path.lower().endswith(".pdf"):
            continue
        if name not in normalize(label).split() and name not in normalize(u.path).split():
            continue
        years = set(re.findall(r"(?<!\d)20\d\d(?!\d)", Path(u.path).name))
        if years and str(month.year) not in years:
            continue
        result[url] = " ".join(label.split())
    return result


def text_lines(page):
    return [(line["bbox"], text) for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            if (text := "".join(v["text"] for v in line["spans"]).strip())]


def png_ocr_lines(page, lang):
    png = page.get_pixmap(dpi=300, alpha=False)
    im = Image.frombytes("RGB", (png.width, png.height), png.samples).convert("L")
    clean = io.BytesIO()
    im.point(lambda v: 0 if v < 130 else 255).save(clean, format="PNG")
    read = subprocess.run(["tesseract", "stdin", "stdout", "-l", lang, "--psm", "11", "-c", "tessedit_create_tsv=1"],
                          input=clean.getvalue(), capture_output=True, timeout=90, check=True)
    by_line = defaultdict(list)
    for row in csv.DictReader(io.StringIO(read.stdout.decode()), delimiter="\t"):
        if row.get("text", "").strip():
            by_line[tuple(row[k] for k in ("block_num", "par_num", "line_num"))].append(row)
    result = []
    for words in by_line.values():
        x, y = min(int(w["left"]) for w in words), min(int(w["top"]) for w in words)
        xx = max(int(w["left"]) + int(w["width"]) for w in words)
        yy = max(int(w["top"]) + int(w["height"]) for w in words)
        result.append(((x*page.rect.width/png.width, y*page.rect.height/png.height,
                        xx*page.rect.width/png.width, yy*page.rect.height/png.height),
                       " ".join(w["text"] for w in words)))
    return result


def center(b):
    return (b[0]+b[2])/2


def dishes(lines):
    out = []
    for s in lines:
        s = " ".join(s.split())
        if out and (s[0].islower() or
                    re.search(r"(?:\b(?:y|de|con|del|en)|[,(/])$", out[-1], re.I) or
                    (out[-1].count("(") > out[-1].count(")"))):
            if not re.match(r"^(Ensalada|Fruta|Yogur|Postre|INF\b|INFANTIL\b)", s, re.I):
                out[-1] += " " + s
                continue
        out.append(s)
    return out


def resolve_grid(lines, month):
    header = [(b, normalize(s)) for b, s in lines if normalize(s) in WEEKDAYS]
    centers = {n: center(b) for b, n in header}
    if len(centers) < 4 or len(header) != len(centers):
        raise ValueError("no se reconoció la cabecera del calendario")
    known = [(i,centers[n]) for i,n in enumerate(WEEKDAYS) if n in centers]
    lo, hi = known[0], known[-1]
    step = (hi[1]-lo[1])/(hi[0]-lo[0])
    if step <= 0 or any(abs(x-(lo[1]+(i-lo[0])*step)) > step*.10 for i,x in known):
        raise ValueError("columnas con espaciado no reconocido")
    xs = [centers.get(n,lo[1]+(i-lo[0])*step) for i,n in enumerate(WEEKDAYS)]
    if xs != sorted(xs):
        raise ValueError("orden de columnas no reconocido")
    spacing = min(b-a for a,b in zip(xs,xs[1:]))
    header_y = max(b[1] for b, _ in header)
    month_ok = any(MONTHS[month.month-1] in normalize(s).split() and
                   str(month.year) in normalize(s).split() for b,s in lines if b[1] < header_y)
    if not month_ok:
        raise ValueError("mes y año del encabezado no coinciden")
    title = [normalize(s)[5:] for b,s in lines if b[1] < header_y and normalize(s).startswith("menu ")]
    if len(title) != 1 or title[0] not in TYPES:
        raise ValueError(f"tipo de menú no reconocido: {title}")
    kind = TYPES[title[0]]
    def col(x): return min(range(5), key=lambda i: abs(x-xs[i]))
    tokens = sorted([(b,s) for b,s in lines if b[1] > header_y+3 and
                     re.fullmatch(r"[1-9]|[12][0-9]|3[01]", s) and
                     abs(center(b)-xs[col(center(b))]) < spacing*.16], key=lambda v:v[0][1])
    groups = []
    for b,s in tokens:
        if not groups or abs(b[1]-groups[-1][0][0][1]) > 4:
            groups.append([])
        groups[-1].append((b,s))
    first = month - dt.timedelta(days=month.weekday())
    if month.weekday() >= 5:
        first += dt.timedelta(days=7)
    rows, flags = [], []
    if len(known) < 5:
        flags.append("Se reconstruyó una cabecera ausente con la rejilla y se verificaron las fechas")
    for group in groups:
        date_bases = {i for i in range(6) if all(
            (first+dt.timedelta(days=i*7+col(center(b)))).day == int(s) for b,s in group)}
        if len(date_bases) == 1 and (len(group) >= 2 or
            sum((first+dt.timedelta(days=7*next(iter(date_bases))+i)).month==month.month for i in range(5)) == 1):
            rows.append((next(iter(date_bases)), min(b[1] for b,s in group),
                         max(b[3] for b,s in group), {col(center(b)):int(s) for b,s in group}))
    rows.sort(key=lambda t:t[1])
    if not rows or rows[0][0] != 0 or [r[0] for r in rows] != list(range(len(rows))):
        raise ValueError("filas semanales ambiguas o incompletas")
    entries = []
    if any(b[1] > header_y and b[2]-b[0] > spacing*1.35 for b,s in lines):
        flags.append("Se excluyó texto que cruza varias columnas; revisar el PDF")
    for j,(wk,y,top,numbered) in enumerate(rows):
        bottom = rows[j+1][1] if j+1<len(rows) else float("inf")
        for i in range(5):
            date = first+dt.timedelta(days=wk*7+i)
            if date.month != month.month: continue
            body = sorted([(b,s) for b,s in lines if top-1 <= b[1] < bottom-1 and
                           col(center(b)) == i and abs(center(b)-xs[i]) <= spacing*.53 and
                           b[2]-b[0] < spacing*1.35],
                          key=lambda bs:(bs[0][1],bs[0][0]))
            # When the last numbered week has no more menus, take only its holiday marker.
            if i not in numbered:
                body = [(b,s) for b,s in body if normalize(s) in {"festivo","vacaciones"}]
            else:
                # The last row may be followed by legal notices outside the calendar.
                for k,(_,s) in enumerate(body):
                    if normalize(s).startswith(("todos los menus", "por causas", "los colorantes")):
                        body = body[:k]
                        break
            if not body:
                if i in numbered: flags.append(f"{date}: celda fechada sin texto")
                continue
            labels = [s for _,s in body if normalize(s) in {"festivo","vacaciones"}]
            if labels and len(body)!=1:
                flags.append(f"{date}: marcador de festivo con texto adicional")
            if i not in numbered:
                flags.append(f"{date}: fecha deducida por columna de un marcador sin número")
            items = [] if labels else dishes([s for _,s in body])
            if not labels and not 2 <= len(items) <= 8:
                flags.append(f"{date}: número de platos inusual ({len(items)})")
            entries.append(dict(menu_id=f"{kind}_{date:%Y%m%d}", date=date.isoformat(), menu_type=kind,
                items=items, is_holiday=bool(labels), holiday_description=labels[0] if labels else None,
                recommended_dinner=None))
    if not any(not x["is_holiday"] for x in entries):
        raise ValueError("no se identificaron días con menú")
    return kind, entries, flags


def parse_pdf(data, month, mode, lang):
    with fitz.open(stream=data, filetype="pdf") as doc:
        page = doc[0]
        for extra in list(doc)[1:]:
            images = [fitz.Rect(i["bbox"]) for i in extra.get_image_info()]
            if extra.get_text().strip() or extra.get_drawings() or any(
                b.y1 > extra.rect.height*.18 for b in images
            ):
                raise ValueError("página adicional con contenido no reconocido")
        note = ["Se omitieron páginas adicionales sin menú (vacías o solo logotipos)"] if len(doc)>1 else []
        def result(parsed, method):
            kind, rows, flags = parsed
            return kind, rows, flags+note, method
        if mode != "ocr":
            try:
                return result(resolve_grid(text_lines(page), month), "texto")
            except ValueError:
                if mode == "texto": raise
        return result(resolve_grid(png_ocr_lines(page,lang), month), "png-ocr")


def to_json(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2)+"\n"
    if path == "-":
        print(text, end="")
    else:
        path = Path(path)
        # Exclusive create: never overwrite existing project data.
        with path.open("x", encoding="utf-8") as f: f.write(text)


def compare(current, ref):
    old = {(e["date"],e["menu_type"]):e for e in ref}
    report = defaultdict(list)
    used = set()
    for e in current:
        k = (e["date"],e["menu_type"])
        # Legacy alias for this December fixture only. Never change emitted classification.
        if k not in old and k[0].startswith("2026-12") and k[1]=="celiaco":
            k = (k[0],"celiaco_sin_legumbres")
        tag = e["menu_id"]
        if k not in old:
            report["solo_pdf"].append(tag)
            continue
        used.add(k)
        o = old[k]
        if k[1] != e["menu_type"]: report["tipo_distinto"].append(tag)
        if o["is_holiday"] != e["is_holiday"] or normalize(o.get("holiday_description") or "") != normalize(e["holiday_description"] or ""):
            report["calendario_distinto"].append(tag)
        elif normalize(" ".join(o["items"])) != normalize(" ".join(e["items"])):
            report["contenido_distinto"].append(tag)
        else:
            report["texto_coincide"].append(tag)
            if [normalize(s) for s in o["items"]] != [normalize(s) for s in e["items"]]:
                report["segmentacion_distinta"].append(tag)
    report["solo_json"] = [old[k]["menu_id"] for k in sorted(old.keys()-used)]
    return dict(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mes", default=dt.datetime.now(ZoneInfo("Europe/Madrid")).strftime("%Y-%m"))
    parser.add_argument("--modo", choices=["auto","texto","ocr"], default="auto")
    parser.add_argument("--idioma-ocr", default="spa")
    parser.add_argument("--listar", action="store_true")
    parser.add_argument("--pdf", action="append", metavar="URL", help="URL oficial histórica; se puede repetir")
    parser.add_argument("--manifiesto", type=Path, help="archivo JSON con un array de URLs oficiales")
    parser.add_argument("--salida", default="-")
    parser.add_argument("--informe")
    parser.add_argument("--comparar", type=Path)
    args = parser.parse_args()
    month = dt.date.fromisoformat(args.mes+"-01")
    direct = args.pdf or []
    if args.manifiesto:
        sources = json.loads(args.manifiesto.read_text(encoding="utf-8"))
        if not isinstance(sources, list) or not sources or not all(isinstance(u,str) for u in sources):
            parser.error("el manifiesto debe contener un array no vacío de URLs")
        direct += sources
    links = dict.fromkeys(direct, "PDF oficial indicado") if direct else discover(fetch(URL, 4*1024*1024).decode("utf-8"),month)
    if not links:
        parser.exit(3, f"No hay PDF enlazados en la página actual para {args.mes}; para meses retirados, usa --manifiesto.\n")
    if args.listar:
        to_json(args.salida,links); return
    def read(url):
        data = fetch(url)
        return (*parse_pdf(data,month,args.modo,args.idioma_ocr),hashlib.sha256(data).hexdigest())
    entries, seen, errors = [], set(), {}
    report = {"mes":args.mes,"candidato_para_revision":True,"fuentes":{},"errores":errors}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(read,url):url for url in links}
        for job in concurrent.futures.as_completed(futures):
            url = futures[job]
            try:
                kind, rows, flags, method, sha = job.result()
                if kind in seen: raise ValueError(f"variante duplicada: {kind}")
                seen.add(kind)
                entries.extend(rows)
                report["fuentes"][kind] = {"url":url,"metodo":method,"sha256":sha,
                    "dias_con_menu":sum(not r["is_holiday"] for r in rows),"avisos":flags}
            except Exception as exc:
                errors[url] = str(exc)
    if "base" not in seen: errors["base"] = "no se identificó un menú general"
    entries.sort(key=lambda e:(e["date"],e["menu_type"]))
    if args.comparar: report["comparacion"] = compare(entries,json.loads(args.comparar.read_text(encoding="utf-8")))
    if args.informe: to_json(args.informe,report)
    if errors:
        print(json.dumps(report,ensure_ascii=False),file=sys.stderr)
        parser.exit(2,"No se escribió el candidato: hay PDF pendientes de revisar.\n")
    to_json(args.salida,entries)
    if not args.informe: print(json.dumps(report,ensure_ascii=False),file=sys.stderr)


if __name__ == "__main__":
    main()
