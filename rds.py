"""Leitura do título da música (RDS/metadados do stream) a partir de arquivo, URL ou texto.

Formatos: texto simples, texto com colunas (~ | ; tab), XML e JSON — com detecção
automática ou modelo personalizado. Entende UTF-8 (com/sem BOM), UTF-16 e ANSI (Windows-1252).
"""
import codecs
import html
import json
import re
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET

MAX_BYTES = 64 * 1024
MAX_LEN = 250      # limite seguro para Icecast/Shoutcast

FORMATS = [("Automático (detecta TXT, XML ou JSON)", "auto"), ("Texto simples", "text"),
           ("Texto em linhas ({1}, {2}, {3}…)", "lines"), ("Texto com colunas (~ | ; tab)", "columns"),
           ("XML", "xml"), ("JSON", "json")]

# Programas de automação: (nome, formato, modelo, dica de configuração)
PROGRAMS = [
    ("Automático (recomendado)", "auto", "",
     "Detecta TXT, XML ou JSON sozinho. Se não achar o título, escolha seu programa na lista ou preencha o Modelo."),
    ("Playlist Digital – RDS (TXT)", "lines", "{1} - {2} || {3}",
     "Em Ferramentas > Opções > Configurações > RDS, use o modelo “Arquivo”. O TXT fica em Playlist\\Pgm e traz 3 "
     "linhas: artista, música e o texto do bloco comercial (enviado quando não há música)."),
    ("Playlist Digital – XML", "xml", "{Playlist\\OnAir\\CurMusic\\Artist} - {Playlist\\OnAir\\CurMusic\\Title}",
     "Em Opções > Configurações > “XML com informações para web”, defina o arquivo .xml (atualizado a cada nova "
     "inserção). Traz a música atual; para também mostrar comerciais, prefira o TXT de RDS."),
    ("Pulsar Live / Live Pro", "auto", "",
     "O Live grava as informações para RDS/site na pasta C:\\PULSAR RDS. Escolha ali o arquivo de texto da música "
     "e confirme com “Testar leitura agora”."),
    ("InfoAudio", "auto", "",
     "Ative a exportação do título/música atual em arquivo (TXT ou XML) e escolha o arquivo aqui. Formato não "
     "confirmado: confira com “Testar leitura agora”."),
    ("Audiomaster", "auto", "",
     "Ative a exportação da música atual em arquivo (TXT ou XML) e escolha o arquivo aqui. Formato não "
     "confirmado: confira com “Testar leitura agora”."),
    ("Bessonos", "auto", "",
     "Ative a exportação da música atual em arquivo (TXT ou XML) e escolha o arquivo aqui. Formato não "
     "confirmado: confira com “Testar leitura agora”."),
    ("RadioBOSS – TXT", "text", "",
     "Em Opções > Relatórios, ative salvar o título da faixa em arquivo, formato TXT."),
    ("RadioBOSS – XML", "xml", "{TRACK[ARTIST]} - {TRACK[TITLE]}",
     "Em Opções > Relatórios, ative salvar o título em arquivo, formato XML. A faixa anterior é ignorada."),
    ("ZaraRadio (CurrentSong.txt)", "text", "",
     "O ZaraRadio grava o arquivo CurrentSong.txt a cada música. Escolha esse arquivo."),
    ("Jazler RadioStar / SOHO", "auto", "",
     "O Jazler grava NowOnAir.txt ou NowOnAir.xml na pasta Exports do programa."),
    ("mAirList", "auto", "",
     "No Painel de Controle > Logging, adicione um log em arquivo de texto ou XML, executando ao iniciar um item."),
    ("SAM Broadcaster", "auto", "",
     "Em File > Config > HTML Output, use um modelo TXT ou XML que grave o arquivo."),
    ("RadioDJ", "auto", "",
     "No plugin Now Playing Info > File Export, grave TXT ou XML por modelo. Qualquer codificação serve."),
    ("PlayIt Live", "text", "",
     "Em Tools > Now Playing, adicione um alvo Text File com o modelo {{artist}} - {{title}}."),
    ("StationPlaylist Studio", "auto", "",
     "Em View > Options > Now Playing > File Output, grave o arquivo (XML ou TXT)."),
    ("AzuraCast (API JSON)", "json", "{now_playing.song.artist} - {now_playing.song.title}",
     "Use a URL https://SEU-SERVIDOR/api/nowplaying/NOME_DA_ESTACAO"),
    ("Outro / personalizado", "keep", "",
     "Escolha o formato e, se precisar, descreva o modelo."),
]

ARTIST_KEYS = ("artist", "artistname", "artist_name", "performer", "interpret", "interprete", "artista", "cantor")
TITLE_KEYS = ("title", "songtitle", "song_title", "trackname", "track_title", "titulo", "título", "musica", "música")
FULL_KEYS = ("casttitle", "nowplaying", "now_playing", "songtext", "fulltitle", "full_title", "artist_title",
             "currentsong", "current_song", "display", "text", "song")
SKIP_RE = re.compile(r"prev|next|hist|last|queue|recent|upcoming", re.I)


# ----------------------------------------------------------------------------- texto
def decode_bytes(data: bytes, hint: str | None = None) -> str:
    if data.startswith(codecs.BOM_UTF8):
        return data[3:].decode("utf-8", "replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    if len(data) >= 2 and b"\x00" in data[:200]:           # UTF-16 sem BOM
        enc = "utf-16-le" if data[1:2] == b"\x00" else "utf-16-be"
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    candidates = ([hint] if hint and hint.lower().replace("_", "-") not in ("utf-8", "utf8") else [])
    for enc in candidates + ["cp1252"]:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1")


def clean_text(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in re.split(r"[\r\n]+", s)]
    s = " - ".join([ln for ln in lines if ln][:2])         # "Artista\nMúsica" -> "Artista - Música"
    s = "".join(ch for ch in s if ch.isprintable())
    return s[:MAX_LEN].strip()


def _trim_seps(s: str) -> str:
    return re.sub(r"^[\s\-–—~|:;,]+|[\s\-–—~|:;,]+$", "", s)


def read_file(path: str) -> str:
    with open(path, "rb") as f:
        return decode_bytes(f.read(MAX_BYTES))


def read_url(url: str, timeout: float = 6.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (MGAEncoder)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        hint = r.headers.get_content_charset()
        return decode_bytes(r.read(MAX_BYTES), hint)


def strip_tags(s: str) -> str:
    s = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", s)
    return html.unescape(re.sub(r"<[^>]+>", " ", s))


def _fill_one(template: str, resolver) -> str:
    """Troca {caminho} pelo valor. Se NENHUM caminho existir, levanta erro (modelo errado)."""
    found = [0, 0]

    def sub(m):
        path = m.group(1).strip()
        found[0] += 1
        try:
            return str(resolver(path))
        except (KeyError, IndexError, ValueError, TypeError, StopIteration):
            found[1] += 1
            return ""
    out = re.sub(r"\{([^{}]+)\}", sub, template)
    if found[0] and found[0] == found[1]:
        raise ValueError(f"caminho do modelo não encontrado: {template.strip()}")
    return _trim_seps(out)


def fill_template(template: str, resolver) -> str:
    """Aceita alternativas separadas por '||': vale a primeira que der resultado não vazio.
    Ex.: {1} - {2} || {3} || Minha Rádio"""
    first_err, any_ok = None, False
    for alt in template.split("||"):
        try:
            out = _fill_one(alt, resolver)
        except ValueError as e:
            first_err = first_err or e
            continue
        any_ok = True
        if out:
            return out
    if not any_ok and first_err:
        raise first_err
    return ""


# ----------------------------------------------------------------------------- XML
def _local(tag) -> str:
    return str(tag).split("}")[-1]


def _xml_path(root, spec: str) -> str:
    m = re.match(r"^(.*?)(?:\[([^\]]+)\])?$", spec.strip())
    nodes = [n for n in re.split(r"[\\/]", m.group(1)) if n]
    attr = m.group(2)
    cur = root
    for i, name in enumerate(nodes):
        if i == 0 and _local(root.tag).lower() == name.lower():
            continue                                   # raiz informada explicitamente
        nxt = next((c for c in cur if _local(c.tag).lower() == name.lower()), None)
        if nxt is None:
            raise KeyError(name)
        cur = nxt
    if attr:
        for k, v in cur.attrib.items():
            if _local(k).lower() == attr.lower():
                return v
        raise KeyError(attr)
    return "".join(cur.itertext()).strip()


def _walk(el):
    yield el
    for c in el:
        if SKIP_RE.search(_local(c.tag)):
            continue                                   # ignora faixa anterior/próxima/histórico
        yield from _walk(c)


def _pick(d: dict, keys):
    for k in keys:
        if k in d:
            return str(d[k]).strip()
    return None


def _join(artist, title):
    return f"{artist} - {title}" if artist and title else (title or "")


def xml_auto(root) -> str:
    seen = False
    for el in _walk(root):
        d = {_local(c.tag).lower(): (c.text or "").strip() for c in el if len(c) == 0}
        d.update({_local(k).lower(): v for k, v in el.attrib.items()})
        artist, title = _pick(d, ARTIST_KEYS), _pick(d, TITLE_KEYS)
        if title is not None:
            seen = True
            if title:
                return _join(artist, title)
        full = _pick(d, FULL_KEYS)
        if full is not None and title is None:
            seen = True
            if full:
                return full
    if seen:
        return ""                                      # campos existem, mas vazios (ex.: comercial sem título)
    raise ValueError("não encontrei artista/título no XML — informe o Modelo, ex.: {TRACK[ARTIST]} - {TRACK[TITLE]}")


def xml_extract(raw: str, template: str) -> str:
    if re.match(r"\s*<(!doctype\s+html|html)", raw, re.I):
        return strip_tags(raw)
    if re.search(r"<!(DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("XML com DOCTYPE/ENTITY não é aceito por segurança")
    try:
        root = ET.fromstring(raw.lstrip())
    except ET.ParseError:
        return strip_tags(raw)                         # HTML solto ou XML malformado
    if template.strip():
        return fill_template(template, lambda p: _xml_path(root, p))
    return xml_auto(root)


# ----------------------------------------------------------------------------- JSON
def _json_path(data, path: str):
    cur = data
    for key in [k for k in re.sub(r"\[(\d+)\]", r".\1", path).split(".") if k != ""]:
        if isinstance(cur, list):
            cur = cur[int(key)]
        elif key in cur:
            cur = cur[key]
        else:
            cur = next(v for k, v in cur.items() if k.lower() == key.lower())
    return cur


def _json_auto(node) -> str | None:
    """Percorre o JSON na ordem do documento, ignorando previous/next/history."""
    seen = False
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, list):
            stack.extend(reversed(cur))
        elif isinstance(cur, dict):
            low = {str(k).lower(): v for k, v in cur.items() if not isinstance(v, (dict, list))}
            artist, title = _pick(low, ARTIST_KEYS), _pick(low, TITLE_KEYS)
            if title is not None:
                seen = True
                if title:
                    return _join(artist, title)
            full = _pick(low, FULL_KEYS) if title is None else None
            if full:
                return full
            stack.extend(reversed([v for k, v in cur.items() if not SKIP_RE.search(str(k))
                                   and isinstance(v, (dict, list))]))
    return "" if seen else None


def json_extract(raw: str, template: str) -> str:
    data = json.loads(raw)
    t = template.strip()
    if not t:
        out = _json_auto(data)
        if out is None:
            raise ValueError("não encontrei artista/título no JSON — informe o Modelo, ex.: {artist} - {title}")
        return out
    if "{" in t:
        return fill_template(t, lambda p: _json_path(data, p))
    parts = [str(_json_path(data, p.strip())).strip() for p in t.split(",") if p.strip()]
    return " - ".join(p for p in parts if p)


# ----------------------------------------------------------------------------- colunas
def columns_extract(raw: str, template: str, sep: str) -> str:
    sep = "\t" if sep.strip().lower() in ("tab", "\\t", "") else sep
    line = next((ln for ln in raw.splitlines() if ln.strip()), "")
    cols = [c.strip() for c in line.split(sep)]
    if not template.strip():
        return " - ".join(c for c in cols if c)
    return fill_template(template, lambda p: cols[int(p) - 1])


# ----------------------------------------------------------------------------- linhas
def lines_extract(raw: str, template: str) -> str:
    lines = [ln.strip() for ln in raw.splitlines()]
    if not template.strip():
        return raw
    return fill_template(template, lambda p: lines[int(p) - 1])


# ----------------------------------------------------------------------------- entrada
def sniff(raw: str) -> str:
    s = raw.lstrip("\ufeff \t\r\n")
    if s.startswith("<"):
        return "xml"
    if s[:1] in "{[":
        return "json"
    return "text"


def parse_content(raw: str, fmt: str = "auto", template: str = "", sep: str = "~") -> str:
    raw = raw.lstrip("\ufeff") if fmt == "lines" else raw.lstrip("\ufeff \t\r\n")
    if fmt == "auto":
        fmt = sniff(raw)
    if fmt == "xml":
        return xml_extract(raw, template)
    if fmt == "json":
        return json_extract(raw, template)
    if fmt == "columns":
        return columns_extract(raw, template, sep)
    if fmt == "lines":
        return lines_extract(raw, template)
    return raw


def fetch(c: dict) -> str:
    """Lê e limpa o texto conforme a fonte configurada (manual, arquivo ou URL)."""
    mode = c["mode"]
    if mode == "manual":
        return clean_text(c.get("manual", ""))
    if mode == "file":
        if not c.get("file"):
            raise ValueError("nenhum arquivo escolhido")
        raw = read_file(c["file"])
    else:
        if not c.get("url"):
            raise ValueError("nenhum endereço informado")
        raw = read_url(c["url"])
    template = c.get("template") or c.get("json_field", "")
    return clean_text(parse_content(raw, c.get("format", "auto"), template, c.get("separator", "~")))
