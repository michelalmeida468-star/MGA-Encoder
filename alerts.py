"""Avisos quando uma transmissão cai (ou volta): balão do Windows, e-mail (SMTP) e Telegram."""
import json
import smtplib
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from email.message import EmailMessage

TELEGRAM_API = "https://api.telegram.org"

SMTP_PRESETS = [
    ("Gmail (precisa de “senha de app”)", "smtp.gmail.com", 465, "ssl"),
    ("Outlook / Hotmail", "smtp-mail.outlook.com", 587, "starttls"),
    ("Yahoo", "smtp.mail.yahoo.com", 465, "ssl"),
    ("UOL", "smtps.uol.com.br", 465, "ssl"),
    ("Outro (preencha os campos abaixo)", "", 587, "starttls"),
]


def friendly_error(e: Exception) -> str:
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return "usuário ou senha recusados pelo servidor de e-mail (no Gmail use uma “senha de app”)"
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return "o servidor recusou o endereço de destino"
    if isinstance(e, smtplib.SMTPSenderRefused):
        return "o servidor recusou o remetente (o campo “De” deve ser o seu e-mail)"
    if isinstance(e, (socket.gaierror,)):
        return "não encontrei o servidor (confira o endereço e a internet)"
    if isinstance(e, (ConnectionRefusedError, TimeoutError, socket.timeout)):
        return "não consegui conectar ao servidor (confira porta, segurança e a internet)"
    if isinstance(e, ssl.SSLError):
        return "falha de segurança na conexão (confira se “SSL” ou “STARTTLS” está certo para essa porta)"
    return f"{type(e).__name__}: {e}"


def _recipients(text):
    return [a.strip() for a in text.replace(";", ",").split(",") if a.strip()]


def send_email(cfg, subject, body):
    to = _recipients(cfg.get("mail_to", ""))
    if not cfg.get("smtp_host") or not to:
        raise ValueError("preencha o servidor de e-mail e o endereço de destino")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.get("mail_from") or cfg.get("smtp_user") or "mga-encoder@localhost"
    msg["To"] = ", ".join(to)
    msg.set_content(body)
    host, port, sec = cfg["smtp_host"], int(cfg.get("smtp_port") or 465), cfg.get("smtp_security", "ssl")
    if sec not in ("ssl", "starttls"):
        raise ValueError("segurança do e-mail deve ser SSL ou STARTTLS (login em texto puro não é permitido)")
    ctx = ssl.create_default_context()
    if sec == "ssl":
        s = smtplib.SMTP_SSL(host, port, timeout=20, context=ctx)
    else:
        s = smtplib.SMTP(host, port, timeout=20)
    try:
        if sec == "starttls":
            s.starttls(context=ctx)
        if cfg.get("smtp_user"):
            s.login(cfg["smtp_user"], cfg.get("smtp_pass", ""))
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:
            pass


def send_telegram(cfg, text):
    token, chat = cfg.get("tg_token", "").strip(), cfg.get("tg_chat", "").strip()
    if not token or not chat:
        raise ValueError("preencha o token do bot e o ID do chat")
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    req = urllib.request.Request(f"{TELEGRAM_API}/bot{token}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=15) as r:
        resp = json.loads(r.read().decode("utf-8", "replace"))
    if not resp.get("ok"):
        raise RuntimeError(resp.get("description", "o Telegram recusou a mensagem"))


def _hms(sec):
    sec = int(max(0, sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return (f"{h} h " if h else "") + (f"{m} min " if (m or h) else "") + f"{s} s"


def _clock(ts):
    return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(ts))


class AlertManager:
    """Vigia as transmissões e avisa. check() é chamado a cada atualização da interface (barato)."""

    def __init__(self, engine, get_cfg, tray_cb=None, log_cb=None):
        self.engine, self.get_cfg = engine, get_cfg
        self.tray_cb = tray_cb or (lambda title, body: None)
        self.log = log_cb or (lambda msg: None)
        self._st = {}                       # id da transmissão -> estado
        self._silent_since = None
        self._silent_alerted = False
        self.sent = []                      # (assunto, corpo) — útil nos testes e no log

    # ---------------------------------------------------------------- envio
    def notify(self, subject, body, sync=False, cfg=None):
        cfg = dict(cfg if cfg is not None else self.get_cfg())
        self.sent.append((subject, body))
        self.log(f"AVISO: {subject}")
        if cfg.get("alert_tray", True):
            self.tray_cb(subject, body.split("\n")[0])
        jobs = []
        if cfg.get("alert_email"):
            jobs.append(("e-mail", lambda: send_email(cfg, subject, body)))
        if cfg.get("alert_tg"):
            jobs.append(("Telegram", lambda: send_telegram(cfg, subject + "\n\n" + body)))
        for name, fn in jobs:
            def run(name=name, fn=fn):
                try:
                    fn()
                    self.log(f"Aviso enviado por {name}.")
                except Exception as e:
                    self.log(f"Falha ao enviar o aviso por {name}: {friendly_error(e)}")
            if sync:
                run()
            else:
                threading.Thread(target=run, daemon=True).start()

    def test(self):
        """Envia um aviso de teste e devolve {'e-mail': (ok, msg), 'Telegram': (ok, msg)} dos canais ligados."""
        cfg, res = self.get_cfg(), {}
        text = f"Teste do MGA Encoder em {_clock(time.time())}. Se você recebeu isto, os avisos estão funcionando."
        for name, on, fn in (("e-mail", cfg.get("alert_email"), lambda: send_email(cfg, "[MGA Encoder] Teste de aviso", text)),
                             ("Telegram", cfg.get("alert_tg"), lambda: send_telegram(cfg, text))):
            if on:
                try:
                    fn()
                    res[name] = (True, "enviado")
                except Exception as e:
                    res[name] = (False, friendly_error(e))
        if cfg.get("alert_tray", True):
            self.tray_cb("MGA Encoder — teste", text)
            res["balão do Windows"] = (True, "exibido")
        return res

    # ---------------------------------------------------------------- vigilância
    def _describe(self, d):
        c = d.cfg
        srv = {"icecast": "Icecast", "shoutcast1": "Shoutcast v1", "shoutcast2": "Shoutcast v2"}.get(c["server_type"], c["server_type"])
        mount = c["mount"] if c["server_type"] == "icecast" else ""
        return f"{srv} · {c['host']}:{c['port']}{mount}"

    def check(self, now=None):
        global_cfg = self.get_cfg()
        now = time.time() if now is None else now
        grace = max(5, int(global_cfg.get("alert_grace_s", 30)))
        repeat = int(global_cfg.get("alert_repeat_min", 30)) * 60
        host = socket.gethostname()
        for d in list(self.engine.dests.values()):
            cfg = dict(global_cfg)
            override = d.cfg.get("station_alerts_enabled", None)
            if override is not None:
                cfg["alerts_enabled"] = bool(override)
            if not cfg.get("alerts_enabled"):
                continue
            # Overrides completos por estação; None/ausente herda a configuração global.
            for key in ("alert_grace_s", "alert_repeat_min", "alert_silence_min", "alert_recovered",
                        "alert_tray", "alert_email", "alert_tg", "smtp_provider", "smtp_host",
                        "smtp_port", "smtp_security", "smtp_user", "smtp_pass", "mail_from",
                        "mail_to", "tg_token", "tg_chat"):
                station_key = "station_" + key
                if d.cfg.get(station_key) is not None:
                    cfg[key] = d.cfg[station_key]
            grace = max(5, int(cfg.get("alert_grace_s", 30)))
            repeat = int(cfg.get("alert_repeat_min", 30)) * 60
            s = self._st.setdefault(d.id, {"down_since": None, "alerted_at": None, "ever_live": False, "n": 0})
            name = d.cfg.get("name", "?")
            if not d.running:                                   # parada pelo usuário: nada de aviso
                s.update(down_since=None, alerted_at=None, ever_live=False, n=0)
                continue
            if d.connected:
                if s["alerted_at"] is not None and cfg.get("alert_recovered", True):
                    gone = now - s["down_since"] if s["down_since"] else 0
                    self.notify(f"[MGA Encoder] Transmissão “{name}” voltou ao ar",
                                f"Transmissão: {name}\nServidor: {self._describe(d)}\nVoltou ao ar às {_clock(now)}.\n"
                                f"Ficou fora do ar por {_hms(gone)}.\nComputador: {host}", cfg=cfg)
                s.update(down_since=None, alerted_at=None, ever_live=True, n=0)
                continue
            if s["down_since"] is None:
                s["down_since"] = getattr(d, "disconnected_at", None) or now      # horário real da queda
            down = now - s["down_since"]
            if down < grace:
                continue
            due = s["alerted_at"] is None or (repeat > 0 and now - s["alerted_at"] >= repeat)
            if due:
                first = s["alerted_at"] is None
                s["alerted_at"] = now
                s["n"] += 1
                what = "caiu" if s["ever_live"] else "não conseguiu conectar"
                title = (f"[MGA Encoder] Transmissão “{name}” {what}" if first
                         else f"[MGA Encoder] Transmissão “{name}” continua fora do ar")
                self.notify(title, f"Transmissão: {name}\nServidor: {self._describe(d)}\n"
                                   f"Fora do ar desde {_clock(s['down_since'])} (há {_hms(down)}).\n"
                                   f"Situação: {d.status}\nÚltimo erro: {d.last_error or '—'}\nComputador: {host}", cfg=cfg)
        # silêncio (sem áudio) enquanto transmite
        # Silêncio é monitorado separadamente por destino, respeitando sua fonte e seus canais.
        for d in list(self.engine.dests.values()):
            cfg = dict(global_cfg)
            override = d.cfg.get("station_alerts_enabled", None)
            if override is not None:
                cfg["alerts_enabled"] = bool(override)
            for key in ("alert_silence_min", "alert_recovered", "alert_tray",
                        "alert_email", "alert_tg", "smtp_host", "smtp_port", "smtp_security",
                        "smtp_user", "smtp_pass", "mail_from", "mail_to", "tg_token", "tg_chat"):
                sk = "station_" + key
                if d.cfg.get(sk) is not None:
                    cfg[key] = d.cfg[sk]
            state = self._st.setdefault(d.id, {})
            state.setdefault("silent_since", None)
            state.setdefault("silent_alerted", False)
            smin = int(cfg.get("alert_silence_min", 0)) if cfg.get("alerts_enabled") else 0
            live = d.running and d.connected
            levels = getattr(d, "level_dbfs", self.engine.in_level)
            silent = live and max(levels or [-90.0]) < -70.0
            if smin > 0 and silent:
                state["silent_since"] = state["silent_since"] or now
                if not state["silent_alerted"] and now - state["silent_since"] >= smin * 60:
                    state["silent_alerted"] = True
                    self.notify(f"[MGA Encoder] Sem áudio em {d.cfg.get('name', '?')}",
                                f"Transmissão: {d.cfg.get('name', '?')}\nSem áudio há {_hms(now-state['silent_since'])}.\nComputador: {host}", cfg=cfg)
            else:
                if state["silent_alerted"] and cfg.get("alert_recovered", True) and live:
                    self.notify(f"[MGA Encoder] Áudio voltou em {d.cfg.get('name', '?')}",
                                f"O áudio da estação {d.cfg.get('name', '?')} voltou às {_clock(now)}.\nComputador: {host}", cfg=cfg)
                state["silent_since"], state["silent_alerted"] = None, False

        # Clipping por estação: observa o contador acumulado do DSP e alerta apenas
        # quando surgem novas amostras excedentes. O aviso não depende da conexão cair.
        for d in list(self.engine.dests.values()):
            cfg = dict(global_cfg)
            override = d.cfg.get("station_alerts_enabled", None)
            if override is not None:
                cfg["alerts_enabled"] = bool(override)
            for key in ("alert_repeat_min", "alert_recovered", "alert_tray", "alert_email", "alert_tg",
                        "smtp_provider", "smtp_host", "smtp_port", "smtp_security", "smtp_user",
                        "smtp_pass", "mail_from", "mail_to", "tg_token", "tg_chat"):
                station_key = "station_" + key
                if d.cfg.get(station_key) is not None:
                    cfg[key] = d.cfg[station_key]
            state = self._st.setdefault(d.id, {})
            current = int(getattr(d, "output_clip_samples", 0) or 0)
            previous = int(state.get("clip_samples_seen", current) or 0)
            state["clip_samples_seen"] = current
            live = bool(d.running and d.connected)
            if not cfg.get("alerts_enabled") or not live:
                # Mantém a referência atualizada para não disparar aviso atrasado
                # quando o operador reativar alertas ou reconectar a estação.
                state["clip_samples_seen"] = current
                state["clip_last_seen"] = None
                state["clip_alerted_at"] = None
                state["clip_alerted"] = False
                continue
            if current > previous:
                state["clip_last_seen"] = now
                last_alert = state.get("clip_alerted_at")
                repeat_s = max(0, int(cfg.get("alert_repeat_min", 30) or 0)) * 60
                due = last_alert is None or (repeat_s > 0 and now - last_alert >= repeat_s)
                if due:
                    delta = current - previous
                    state["clip_alerted_at"] = now
                    state["clip_alerted"] = True
                    self.notify(
                        f"[MGA Encoder] Sobrecarga de áudio em {d.cfg.get('name', '?')}",
                        f"Estação: {d.cfg.get('name', '?')}\n"
                        f"Novas amostras acima de 0 dBFS antes do limitador: {delta}\n"
                        f"Total acumulado nesta sessão: {current}\n"
                        f"Horário: {_clock(now)}\nComputador: {host}", cfg=cfg)
            elif state.get("clip_alerted") and state.get("clip_last_seen") is not None:
                # Considera recuperado após 60 segundos sem novas amostras excedentes.
                if now - state["clip_last_seen"] >= 60:
                    if cfg.get("alert_recovered", True):
                        self.notify(
                            f"[MGA Encoder] Sobrecarga cessou em {d.cfg.get('name', '?')}",
                            f"A estação {d.cfg.get('name', '?')} está há 60 segundos sem novas amostras acima de 0 dBFS.\n"
                            f"Horário: {_clock(now)}\nComputador: {host}", cfg=cfg)
                    state["clip_alerted"] = False
                    state["clip_alerted_at"] = None
                    state["clip_last_seen"] = None
