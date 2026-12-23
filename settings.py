"""Configurações, predefinições de qualidade e início com o Windows."""
import copy
import json
import os
import sys
import uuid

import secure
from pathlib import Path

APP = "MGAEncoder"
LEGACY_APPS = ("RadioEncoder",)            # nome antigo: configurações e início com o Windows são aproveitados
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CUSTOM = "Personalizado"

# (nome exibido, parâmetros)
PRESETS = [
    ("Economia – MP3 32 kbps mono", dict(format="mp3", bitrate=32, samplerate=22050, channels=1)),
    ("Voz/Fala – MP3 64 kbps mono", dict(format="mp3", bitrate=64, samplerate=44100, channels=1)),
    ("Voz/Fala – AAC 48 kbps mono", dict(format="aac", bitrate=48, samplerate=44100, channels=1)),
    ("Padrão – MP3 128 kbps estéreo", dict(format="mp3", bitrate=128, samplerate=44100, channels=2)),
    ("Boa – AAC-LC 128 kbps estéreo", dict(format="aac", bitrate=128, samplerate=44100, channels=2)),
    ("AAC-LC – 96 kbps estéreo", dict(format="aac", bitrate=96, samplerate=44100, channels=2)),
    ("Alta – MP3 192 kbps estéreo", dict(format="mp3", bitrate=192, samplerate=44100, channels=2)),
    ("Máxima – MP3 320 kbps estéreo", dict(format="mp3", bitrate=320, samplerate=44100, channels=2)),
    ("Vorbis 128 kbps estéreo (Icecast)", dict(format="vorbis", bitrate=128, samplerate=44100, channels=2)),
    ("Opus 64 kbps estéreo (Icecast)", dict(format="opus", bitrate=64, samplerate=48000, channels=2)),
    ("Opus 128 kbps estéreo (Icecast)", dict(format="opus", bitrate=128, samplerate=48000, channels=2)),
]
PRESET_MAP = dict(PRESETS)

DEST_DEFAULTS = {
    "id": "",
    "name": "Transmissão 1",
    "auto_start": True,            # entra em "Iniciar todas" e no início automático por sinal
    # servidor
    "server_type": "icecast",      # icecast | shoutcast1 | shoutcast2 | radioboss_cloud | internal
    "host": "localhost",
    "port": 8000,
    "tls": False,                      # Icecast: conexão segura (HTTPS); exige a porta TLS do servidor
    "auto_loudness": False,            # nivela o volume da estação para o alvo de LUFS (Opções)
    "bind_host": "0.0.0.0",
    "max_listeners": 100,
    "auto_reconnect": True,
    "reconnect_interval": 5,
    "username": "source",
    "password": "",
    "mount": "/stream",
    "sid": 1,
    "admin_password": "",
    "station_name": "Minha Rádio",
    "genre": "Various",
    "description": "",
    "url": "",
    "public": False,
    # qualidade
    "preset": "Padrão – MP3 128 kbps estéreo",
    "format": "mp3",
    "bitrate": 128,
    "samplerate": 44100,
    "channels": 2,
    "output_gain_db": 0.0,          # fader exclusivo desta transmissão, depois do processamento
    "station_vst_plugins": [],
    "station_vst_initialized": False,
    "station_meta_mode": "manual",
    "station_meta_manual": "",
    "station_meta_file": "",
    "station_meta_url": "",
    "station_meta_interval": 5,
    "station_meta_format": "auto",
    "station_meta_template": "",
    "station_meta_separator": "~",
    "station_meta_fallback": "",
    "station_alert_grace_s": None,
    "station_alert_repeat_min": None,
    "station_alert_silence_min": None,
    "station_alert_tray": True, "station_alert_email": False, "station_alert_tg": False,
    "station_smtp_host": "", "station_smtp_port": 465, "station_smtp_security": "ssl",
    "station_smtp_user": "", "station_smtp_pass": "", "station_mail_from": "", "station_mail_to": "",
    "station_tg_token": "", "station_tg_chat": "",
    # Cada estação escolhe uma fonte própria: entrada física ou saída/alto-falante.
    "audio_source_mode": "input",
    "audio_input_device": "",
    "audio_output_device": "",
    "peak": 0,
}
DEST_KEYS = tuple(k for k in DEST_DEFAULTS if k not in ("id", "name", "auto_start", "peak"))

DEFAULTS = {
    "destinations": [],
    # fonte de áudio
    "input_source": "input",       # input = entrada | output = saída (alto-falantes)
    "input_device": "",
    "output_device": "",
    "input_gain_db": 0,
    # processamento
    "dsp_preset": "Neutro (sem processamento)",
    "dsp_eq": [[100.0, 0.0, 0.8], [1000.0, 0.0, 0.9], [4500.0, 0.0, 0.8]],
    "dsp_deesser": None,
    "vst_enabled": True,
    "vst_plugins": [],
    "winamp_plugins": [],
    "plugin_folders": [],          # pastas de plugins escolhidas pelo usuário
    "splitter_sizes": [],
    "page_geoms": {},              # posição/tamanho de cada janela de configuração
    # opções
    "auto_start_on_signal": False,
    "signal_threshold_db": -45,
    "signal_hold_ms": 500,
    "start_with_windows": False,
    "start_minimized": False,
    "minimize_to_tray": True,
    "light_mode": None,            # None = automático (liga em computadores com 2 núcleos ou menos)
    "connect_on_open": False,
    # Retoma somente as estações que estavam transmitindo antes de uma queda inesperada.
    "resume_on_launch": False,
    "resume_destination_ids": [],
    "now_playing": "",
    "theme": "MGA Studio",
    "meter_mode": "peak",   # peak | truepeak | rms
    "lufs_target": -16.0,   # alvo da faixa colorida de LUFS
    "window_geometry": "",
    # RDS / título da música
    "rds_mode": "manual",          # manual | file | url
    "rds_file": "",
    "rds_url": "",
    "rds_program": "Automático (recomendado)",
    "rds_format": "auto",          # auto | text | lines | columns | xml | json
    "rds_template": "",
    "rds_separator": "~",
    "rds_interval": 5,
    "rds_fallback": "",
    # avisos (alertas)
    "alerts_enabled": False,
    "alert_grace_s": 30,           # tempo fora do ar antes de avisar
    "alert_recovered": True,       # avisar também quando voltar
    "alert_repeat_min": 30,        # lembrete enquanto continuar fora do ar (0 = não repetir)
    "alert_silence_min": 0,        # avisar se ficar sem áudio por X minutos (0 = desligado)
    "alert_tray": True,
    "alert_email": False,
    "smtp_provider": "Outro (preencha os campos abaixo)",
    "smtp_host": "",
    "smtp_port": 465,
    "smtp_security": "ssl",        # ssl | starttls | none
    "smtp_user": "",
    "smtp_pass": "",
    "mail_from": "",
    "mail_to": "",
    "alert_tg": False,
    "tg_token": "",
    "tg_chat": "",
    # estatísticas
    "peak_listeners": 0,
}

# não entram nos perfis
NON_PROFILE = {"start_with_windows", "start_minimized", "peak_listeners", "minimize_to_tray", "connect_on_open",
               "theme", "window_geometry", "light_mode", "splitter_sizes", "plugin_folders", "page_geoms",
               "dsp_eq", "dsp_deesser", "meter_mode", "lufs_target"} | {
    "alerts_enabled", "alert_grace_s", "alert_recovered", "alert_repeat_min", "alert_silence_min", "alert_tray",
    "alert_email", "smtp_provider", "smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_pass", "mail_from",
    "mail_to", "alert_tg", "tg_token", "tg_chat"}
SECRET_KEYS = ("smtp_pass", "tg_token")        # guardados protegidos pelo Windows (DPAPI)


def new_destination(existing=None, **over):
    d = copy.deepcopy(DEST_DEFAULTS)
    d["id"] = uuid.uuid4().hex[:8]
    n = len(existing or []) + 1
    d["name"] = f"Transmissão {n}"
    d.update(over)
    return d


def data_dir() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home()
    p = root / APP if base else root / ("." + APP.lower())
    first_time = not p.exists()
    p.mkdir(parents=True, exist_ok=True)
    if first_time:                                   # primeira execução: traz as configurações da versão "Radio Encoder"
        for legacy in LEGACY_APPS:
            old = root / legacy if base else root / ("." + legacy.lower())
            for name in ("config.json", "eventos.log"):
                try:
                    if (old / name).exists() and not (p / name).exists():
                        (p / name).write_bytes((old / name).read_bytes())
                except OSError:
                    pass
    return p


class Settings:
    def __init__(self, path=None):
        self.path = Path(path) if path else data_dir() / "config.json"
        self.data = copy.deepcopy(DEFAULTS)
        self.profiles = {}
        self.active_profile = None
        self.load()

    def load(self):
        """Carrega a configuração principal; se estiver inválida, tenta a última cópia íntegra."""
        self.load_error = None
        candidates = (self.path, self.path.with_suffix(".bak"))
        errors = []
        for candidate in candidates:
            if not candidate.exists():
                continue
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or not isinstance(raw.get("current", {}), dict):
                    raise ValueError("estrutura de configuração inválida")
                cur = raw.get("current", {})
                data = copy.deepcopy(DEFAULTS)
                data.update(cur)
                profiles = raw.get("profiles", {})
                if not isinstance(profiles, dict):
                    raise ValueError("estrutura de perfis inválida")
                if cur.get("rds_json_field") and not data.get("rds_template"):
                    data["rds_template"] = cur["rds_json_field"]
                active = raw.get("active_profile")
                active_profile = active if isinstance(active, str) and active in profiles else None
                for k in SECRET_KEYS:
                    data[k] = secure.unprotect(data.get(k, ""))
                legacy_title = str(data.get("now_playing", "") or "").strip()
                raw_destinations = data.get("destinations", [])
                if not isinstance(raw_destinations, list):
                    raise ValueError("lista de estações inválida")
                for raw_dest in raw_destinations:
                    if raw_dest.get("station_meta_mode") == "inherit" and not raw_dest.get("station_meta_manual"):
                        raw_dest["station_meta_manual"] = legacy_title
                data["destinations"] = [self._complete(d) for d in raw_destinations]
                for d in data["destinations"]:
                    for key in ("station_smtp_pass", "station_tg_token"):
                        d[key] = secure.unprotect(d.get(key, ""))
                if not data["destinations"] and "host" in cur:
                    data["destinations"] = [self._from_legacy(cur)]
                for name, prof in list(profiles.items()):
                    if not isinstance(prof, dict):
                        raise ValueError("perfil inválido: " + str(name))
                    if not prof.get("destinations") and "host" in prof:
                        prof["destinations"] = [self._from_legacy(prof)]
                    prof["destinations"] = [self._complete(d) for d in prof.get("destinations", [])]
                self.data, self.profiles, self.active_profile = data, profiles, active_profile
                if candidate != self.path:
                    self.load_error = "O arquivo principal estava inválido; as configurações foram recuperadas da cópia de segurança."
                return
            except Exception as exc:
                errors.append(f"{candidate.name}: {exc}")
        if errors:
            self.load_error = "Não foi possível ler as configurações: " + " | ".join(errors)
        # Arquivo ausente em primeira execução é normal; não gera alerta.

    @staticmethod
    def _complete(d):
        out = copy.deepcopy(DEST_DEFAULTS)
        out.update(d)
        # Metadados agora são independentes por estação; o modo herdado legado vira manual.
        if out.get("station_meta_mode") == "inherit":
            out["station_meta_mode"] = "manual"
            if not out.get("station_meta_manual"):
                out["station_meta_manual"] = out.get("station_meta_text", "")
        if out.get("station_meta_mode") == "xml_file":
            out["station_meta_mode"] = "file"
            out["station_meta_format"] = "auto"
        # Migra configurações AAC+ antigas para AAC-LC, único perfil AAC distribuído.
        if out.get("format") in ("aacplus", "aac_he", "aac_he_v2"):
            out["format"] = "aac"
            out["preset"] = CUSTOM
        # Remove opções de DSP interno descontinuadas; o áudio usa plugins VST.
        for legacy_key in ("station_dsp_enabled", "station_dsp_preset", "station_dsp_eq", "station_dsp_deesser"):
            out.pop(legacy_key, None)
        if not out["id"]:
            out["id"] = uuid.uuid4().hex[:8]
        return out

    @staticmethod
    def _from_legacy(old):
        d = {k: old[k] for k in DEST_KEYS if k in old}
        d.update(id=uuid.uuid4().hex[:8], name="Transmissão 1")
        return Settings._complete(d)

    _last_saved = None

    def save(self):
        """Grava atomicamente e preserva uma cópia íntegra anterior para recuperação."""
        tmp = self.path.with_suffix(".tmp")
        backup = self.path.with_suffix(".bak")
        backup_tmp = self.path.with_suffix(".bak.tmp")
        self.last_error = None
        try:
            cur = copy.deepcopy(self.data)
            for k in SECRET_KEYS:
                cur[k] = secure.protect(cur.get(k, ""))
            cur["destinations"] = copy.deepcopy(cur.get("destinations", []))
            for d in cur["destinations"]:
                for key in ("station_smtp_pass", "station_tg_token"):
                    d[key] = secure.protect(d.get(key, ""))
            payload = json.dumps({
                "current": cur,
                "profiles": self.profiles,
                "active_profile": self.active_profile,
            }, ensure_ascii=False, indent=2).encode("utf-8")
            try:                                   # nada mudou desde a última gravação: evita 2 fsync a cada 15 s
                if payload == self._last_saved and self.path.exists() and self.path.stat().st_size == len(payload):
                    return True
            except OSError:
                pass

            def durable_write(path, content):
                with path.open("wb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())

            # Só substitui o backup se o arquivo atual ainda for JSON válido.
            if self.path.exists():
                try:
                    existing = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(existing, dict) and isinstance(existing.get("current", {}), dict):
                        durable_write(backup_tmp, self.path.read_bytes())
                        backup_tmp.replace(backup)
                except (OSError, ValueError, TypeError):
                    pass
            durable_write(tmp, payload)
            # Valida o conteúdo antes da troca atômica.
            json.loads(tmp.read_text(encoding="utf-8"))
            tmp.replace(self.path)
            # Persiste a entrada do diretório quando o sistema operacional permite.
            self._last_saved = payload
            if os.name != "nt":
                try:
                    fd = os.open(str(self.path.parent), os.O_RDONLY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                except OSError:
                    pass
            return True
        except Exception as exc:
            self.last_error = str(exc)
            for leftover in (tmp, backup_tmp):
                try:
                    if leftover.exists():
                        leftover.unlink()
                except OSError:
                    pass
            return False

    def save_profile(self, name):
        profile = {k: copy.deepcopy(v) for k, v in self.data.items() if k not in NON_PROFILE}
        # Segredos por estação também precisam ser protegidos nos perfis, não apenas
        # na configuração ativa. Evita gravar senhas SMTP e tokens Telegram em claro.
        profile["destinations"] = copy.deepcopy(profile.get("destinations", []))
        for dest in profile["destinations"]:
            for key in ("station_smtp_pass", "station_tg_token"):
                dest[key] = secure.protect(dest.get(key, ""))
        self.profiles[name] = profile

    def load_profile(self, name):
        if name in self.profiles:
            profile = copy.deepcopy(self.profiles[name])
            profile["destinations"] = [self._complete(d) for d in profile.get("destinations", [])]
            for dest in profile["destinations"]:
                for key in ("station_smtp_pass", "station_tg_token"):
                    dest[key] = secure.unprotect(dest.get(key, ""))
            self.data.update(profile)

    def delete_profile(self, name):
        self.profiles.pop(name, None)


# ---------------------------------------------------------------- Windows startup
def _launch_command(minimized: bool) -> str:
    if getattr(sys, "frozen", False):
        cmd = f'"{sys.executable}"'
    else:
        py = sys.executable
        pyw = py.replace("python.exe", "pythonw.exe")
        script = os.path.abspath(sys.argv[0])
        cmd = f'"{pyw if os.path.exists(pyw) else py}" "{script}"'
    return cmd + (" --minimized" if minimized else "")


def get_windows_startup() -> tuple[bool, bool]:
    """(ligado, minimizado) conforme a chave Run do usuário (inclui o que o instalador gravou)."""
    if sys.platform != "win32":
        return False, False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            for name in (APP,) + LEGACY_APPS:
                try:
                    val, _ = winreg.QueryValueEx(key, name)
                    return True, "--minimized" in str(val)
                except FileNotFoundError:
                    continue
    except OSError:
        pass
    return False, False


def set_windows_startup(enabled: bool, minimized: bool = True) -> tuple[bool, str]:
    """Liga/desliga a inicialização junto com o Windows (chave HKCU\\...\\Run)."""
    if sys.platform != "win32":
        return False, "Disponível apenas no Windows."
    try:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            for legacy in LEGACY_APPS:                         # remove a entrada do nome antigo (evita abrir duas vezes)
                try:
                    winreg.DeleteValue(key, legacy)
                except FileNotFoundError:
                    pass
            if enabled:
                winreg.SetValueEx(key, APP, 0, winreg.REG_SZ, _launch_command(minimized))
            else:
                try:
                    winreg.DeleteValue(key, APP)
                except FileNotFoundError:
                    pass
        return True, ""
    except Exception as e:
        return False, str(e)
