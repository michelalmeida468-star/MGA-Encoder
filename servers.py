"""Protocolos de fonte (Icecast / Shoutcast), estatísticas de ouvintes e metadados."""
import base64
import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
import http.server
import queue
import threading

ICECAST, SC1, SC2 = "icecast", "shoutcast1", "shoutcast2"
RADIOBOSS_CLOUD = "radioboss_cloud"
INTERNAL = "internal"


def _protocol_type(server_type):
    return ICECAST if server_type == RADIOBOSS_CLOUD else server_type
CONTENT_TYPES = {"mp3": "audio/mpeg", "aac": "audio/aac", "aac_he": "audio/aacp", "aac_he_v2": "audio/aacp", "aacplus": "audio/aacp", "vorbis": "audio/ogg", "opus": "audio/ogg"}
UA = "MGAEncoder/1.0"


class ConnectError(Exception):
    pass


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _clean(value) -> str:
    """Remove quebras de linha de valores que vão para cabeçalhos (evita injeção de cabeçalhos)."""
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()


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


def _use_tls(cfg) -> bool:
    """TLS (HTTPS) só existe no Icecast; o protocolo de fonte do Shoutcast é TCP puro."""
    return bool(cfg.get("tls")) and _protocol_type(cfg["server_type"]) == ICECAST


def _base_url(cfg) -> str:
    return f"{'https' if _use_tls(cfg) else 'http'}://{cfg['host'].strip()}:{int(cfg['port'])}"


def _open_connection(cfg, host, port) -> socket.socket:
    sock = socket.create_connection((host, port), timeout=8)
    if not _use_tls(cfg):
        return sock
    try:                                   # certificado e nome do servidor são verificados
        return ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    except ssl.SSLCertVerificationError as e:
        sock.close()
        raise ConnectError(f"certificado do servidor recusado ({e.verify_message}). "
                           "Confira o endereço e a data do computador.") from e
    except OSError:
        sock.close()
        raise


def connect_source(cfg) -> socket.socket:
    """Abre a conexão de fonte e devolve o socket pronto para receber áudio."""
    st = _protocol_type(cfg["server_type"])
    host = cfg["host"].strip()
    port = int(cfg["port"])
    ctype = CONTENT_TYPES[cfg["format"]]
    name = _clean(cfg.get("station_name")) or "Radio"
    genre = _clean(cfg.get("genre")) or "Various"
    description, site = _clean(cfg.get("description")), _clean(cfg.get("url"))
    pub = 1 if cfg.get("public") else 0
    br = int(cfg["bitrate"])
    try:
        if st == ICECAST:
            sock = _open_connection(cfg, host, port)
            user = cfg.get("username") or "source"
            lines = [
                f"PUT {_mount(cfg)} HTTP/1.1",
                f"Host: {host}:{port}",
                f"Authorization: Basic {_b64(user + ':' + cfg['password'])}",
                f"User-Agent: {UA}",
                f"Content-Type: {ctype}",
                f"ice-name: {name}",
                f"ice-genre: {genre}",
                f"ice-description: {description}",
                f"ice-url: {site}",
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
            hdr = [f"icy-name:{name}", f"icy-genre:{genre}", f"icy-url:{site}",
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
    st = _protocol_type(cfg["server_type"])
    host, port = cfg["host"].strip(), int(cfg["port"])
    if st == ICECAST:
        data = json.loads(_http_get(f"{_base_url(cfg)}/status-json.xsl"))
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
    st = _protocol_type(cfg["server_type"])
    host, port = cfg["host"].strip(), int(cfg["port"])
    # Icecast e Shoutcast v2 aceitam UTF-8; o Shoutcast v1 espera ANSI (Windows-1252)
    t = (urllib.parse.quote(title, encoding="cp1252", errors="replace") if st == SC1
         else urllib.parse.quote(title, encoding="utf-8"))
    try:
        if st == ICECAST:
            url = (f"{_base_url(cfg)}/admin/metadata?mount={urllib.parse.quote(_mount(cfg))}"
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



class _LocalBroadcastHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _OggHeaders:
    """Guarda as páginas de cabeçalho do fluxo Ogg (Vorbis/Opus) para novos ouvintes."""

    def __init__(self):
        self.buf, self.head, self.done = b"", b"", False

    def feed(self, data: bytes):
        self.buf += data
        while True:
            if len(self.buf) < 27:
                return
            if self.buf[:4] != b"OggS":
                i = self.buf.find(b"OggS", 1)
                self.buf = self.buf[i:] if i > 0 else self.buf[-3:]
                continue
            hl = 27 + self.buf[26]
            if len(self.buf) < hl:
                return
            size = hl + sum(self.buf[27:hl])
            if len(self.buf) < size:
                return
            page, self.buf = self.buf[:size], self.buf[size:]
            granule = int.from_bytes(page[6:14], "little", signed=True)
            if page[5] & 2:                      # BOS: começou um novo fluxo (ex.: FFmpeg reiniciou)
                self.head, self.done = b"", False
            if not self.done:
                if granule <= 0:
                    self.head += page
                else:
                    self.done = True


class InternalStreamServer:
    """Servidor HTTP interno simples para distribuir o fluxo codificado aos ouvintes."""

    def __init__(self, bind_host, port, mount, max_listeners, audio_format, station_name, bitrate):
        self.bind_host = bind_host or "0.0.0.0"
        self.port = int(port)
        self.mount = _mount({"mount": mount})
        self.max_listeners = max(1, int(max_listeners or 100))
        self.audio_format = audio_format
        self.station_name = station_name or "Rádio MGA"
        self.bitrate = int(bitrate or 128)
        self._clients = set()
        self._ogg = _OggHeaders() if audio_format in ("vorbis", "opus") else None
        self._lock = threading.Lock()
        self._server = None
        self._thread = None
        self.publisher = self._Publisher(self)

    class _Publisher:
        def __init__(self, owner):
            self.owner = owner

        def sendall(self, data):
            self.owner.publish(data)

        def close(self):
            return

    def start(self):
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"
            timeout = 30        # escrita travada não pode prender a vaga do ouvinte para sempre

            def log_message(self, *_args):
                return

            def do_GET(self):
                requested = urllib.parse.urlsplit(self.path).path
                if requested != owner.mount:
                    self.send_error(404, "Caminho de transmissão não encontrado")
                    return
                client_queue = queue.Queue(maxsize=128)
                with owner._lock:
                    if len(owner._clients) >= owner.max_listeners:
                        self.send_error(503, "Limite de ouvintes atingido")
                        return
                    if owner._ogg is not None and owner._ogg.done:
                        client_queue.put_nowait(owner._ogg.head)
                    owner._clients.add(client_queue)
                try:
                    content_type = CONTENT_TYPES.get(owner.audio_format, "application/octet-stream")
                    self.send_response(200, "OK")
                    self.send_header("Content-Type", content_type)
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "close")
                    self.send_header("icy-name", owner.station_name)
                    self.send_header("icy-br", str(owner.bitrate))
                    self.end_headers()
                    self.wfile.flush()
                    while True:
                        try:
                            chunk = client_queue.get(timeout=15.0)
                        except queue.Empty:
                            continue
                        if chunk is None:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with owner._lock:
                        owner._clients.discard(client_queue)

        self._server = _LocalBroadcastHTTPServer((self.bind_host, self.port), Handler)
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever,
                                         name=f"MGA-ServidorInterno-{self.port}", daemon=True)
        self._thread.start()
        return self

    def publish(self, chunk):
        if not chunk:
            return
        with self._lock:
            if self._ogg is not None:
                self._ogg.feed(bytes(chunk))
            clients = tuple(self._clients)
        for client_queue in clients:
            try:
                client_queue.put_nowait(bytes(chunk))
            except queue.Full:
                # Ouvinte lento: descartar bytes soltos corromperia o fluxo dele.
                # Esvazia a fila e o desconecta; o player reconecta num ponto limpo.
                while True:
                    try:
                        client_queue.get_nowait()
                    except queue.Empty:
                        break
                try:
                    client_queue.put_nowait(None)
                except queue.Full:
                    pass

    @property
    def listener_count(self):
        with self._lock:
            return len(self._clients)

    def close(self):
        server, self._server = self._server, None
        if server is not None:
            with self._lock:
                clients = tuple(self._clients)
            for client_queue in clients:
                try:
                    client_queue.put_nowait(None)
                except queue.Full:
                    try:
                        client_queue.get_nowait()
                        client_queue.put_nowait(None)
                    except queue.Empty:
                        pass
            server.shutdown()
            server.server_close()
        thread, self._thread = self._thread, None
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
