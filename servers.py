"""Protocolos de fonte (Icecast / Shoutcast), estatísticas de ouvintes e metadados."""
import base64
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

ICECAST, SC1, SC2 = "icecast", "shoutcast1", "shoutcast2"
CONTENT_TYPES = {"mp3": "audio/mpeg", "aac": "audio/aac", "aac_he": "audio/aacp", "aac_he_v2": "audio/aacp", "aacplus": "audio/aacp", "vorbis": "audio/ogg", "opus": "audio/ogg"}
UA = "MGAEncoder/1.0"


class ConnectError(Exception):
    pass


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _mount(cfg) -> str:
    m = (cfg.get("mount") or "/stream").strip()
    return m if m.startswith("/") else "/" + m


def _recv_headers(sock, limit=8192) -> bytes:
    buf = b""
    while b"\r\n\r\n" not in buf and len(buf) < limit:
        d = sock.recv(1024)
        if not d:
            break
        buf += d
    return buf


def connect_source(cfg) -> socket.socket:
    """Abre a conexão de fonte e devolve o socket pronto para receber áudio."""
    st = cfg["server_type"]
    host = cfg["host"].strip()
    port = int(cfg["port"])
    ctype = CONTENT_TYPES[cfg["format"]]
    name = cfg.get("station_name") or "Radio"
    genre = cfg.get("genre") or "Various"
    pub = 1 if cfg.get("public") else 0
    br = int(cfg["bitrate"])
    try:
        if st == ICECAST:
            sock = socket.create_connection((host, port), timeout=8)
            user = cfg.get("username") or "source"
            lines = [
                f"PUT {_mount(cfg)} HTTP/1.1",
                f"Host: {host}:{port}",
                f"Authorization: Basic {_b64(user + ':' + cfg['password'])}",
                f"User-Agent: {UA}",
                f"Content-Type: {ctype}",
                f"ice-name: {name}",
                f"ice-genre: {genre}",
                f"ice-description: {cfg.get('description', '')}",
                f"ice-url: {cfg.get('url', '')}",
                f"ice-public: {pub}",
                f"ice-audio-info: ice-samplerate={cfg['samplerate']};ice-bitrate={br};ice-channels={cfg['channels']}",
                "Expect: 100-continue",
            ]
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"))
            resp = _recv_headers(sock)
            m = re.match(rb"HTTP/\d\.\d (\d{3})", resp)
            if not m:
                raise ConnectError("resposta inválida do servidor")
            code = int(m.group(1))
            if code not in (100, 200):
                msg = {401: "usuário/senha incorretos", 403: "mountpoint em uso ou bloqueado",
                       404: "mountpoint não permitido"}.get(code, f"HTTP {code}")
                sock.close()
                raise ConnectError(msg)
        else:
            # Shoutcast: a fonte conecta na porta de escuta + 1
            sock = socket.create_connection((host, port + 1), timeout=8)
            pw = cfg["password"]
            if st == SC2:
                pw = f"{pw}:#{int(cfg.get('sid') or 1)}"
            sock.sendall(pw.encode("utf-8") + b"\r\n")
            resp = sock.recv(1024)
            if not resp.startswith(b"OK"):
                sock.close()
                raise ConnectError("senha recusada pelo Shoutcast")
            hdr = [f"icy-name:{name}", f"icy-genre:{genre}", f"icy-url:{cfg.get('url', '')}",
                   f"icy-pub:{pub}", f"icy-br:{br}", f"content-type:{ctype}"]
            sock.sendall(("\r\n".join(hdr) + "\r\n\r\n").encode("utf-8"))
        sock.settimeout(10)
        return sock
    except ConnectError:
        raise
    except OSError as e:
        raise ConnectError(str(e)) from e


def _http_get(url, auth=None, timeout=6) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (MGAEncoder)"})
    if auth:
        req.add_header("Authorization", "Basic " + _b64(auth))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_stats(cfg):
    """Devolve {'listeners': int, 'peak': int|None} ou None se não achou."""
    st = cfg["server_type"]
    host, port = cfg["host"].strip(), int(cfg["port"])
    if st == ICECAST:
        data = json.loads(_http_get(f"http://{host}:{port}/status-json.xsl"))
        src = data.get("icestats", {}).get("source")
        if not src:
            return None
        if isinstance(src, dict):
            src = [src]
        mount = _mount(cfg)
        for s in src:
            if str(s.get("listenurl", "")).endswith(mount):
                peak = s.get("listener_peak")
                return {"listeners": int(s.get("listeners", 0)),
                        "peak": int(peak) if peak is not None else None}
        return None
    q = f"?sid={int(cfg.get('sid') or 1)}" if st == SC2 else ""
    body = _http_get(f"http://{host}:{port}/7.html{q}")
    text = re.sub(r"<[^>]+>", "", body).strip()
    parts = text.split(",")
    if len(parts) < 3:
        return None
    return {"listeners": int(parts[0]), "peak": int(parts[2])}


def update_metadata(cfg, title: str):
    """Atualiza o título da música no servidor. Devolve (ok, mensagem)."""
    st = cfg["server_type"]
    host, port = cfg["host"].strip(), int(cfg["port"])
    # Icecast e Shoutcast v2 aceitam UTF-8; o Shoutcast v1 espera ANSI (Windows-1252)
    t = (urllib.parse.quote(title, encoding="cp1252", errors="replace") if st == SC1
         else urllib.parse.quote(title, encoding="utf-8"))
    try:
        if st == ICECAST:
            url = (f"http://{host}:{port}/admin/metadata?mount={urllib.parse.quote(_mount(cfg))}"
                   f"&mode=updinfo&song={t}&charset=UTF-8")
            _http_get(url, auth=f"{cfg.get('username') or 'source'}:{cfg['password']}")
        elif st == SC1:
            _http_get(f"http://{host}:{port}/admin.cgi?pass={urllib.parse.quote(cfg['password'])}"
                      f"&mode=updinfo&song={t}")
        else:
            _http_get(f"http://{host}:{port}/admin.cgi?sid={int(cfg.get('sid') or 1)}&mode=updinfo&song={t}",
                      auth=f"admin:{cfg.get('admin_password') or cfg['password']}")
        return True, "Título atualizado."
    except urllib.error.HTTPError as e:
        return False, f"Servidor recusou o título (HTTP {e.code})."
    except Exception as e:
        return False, f"Falha ao atualizar título: {e}"
