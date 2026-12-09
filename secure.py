"""Guarda segredos (senha do e-mail, token do Telegram) protegidos pelo Windows (DPAPI): só o mesmo usuário do mesmo
computador consegue ler. Fora do Windows (testes) cai para texto marcado como 'plain:' sem proteção."""
import base64
import sys

DPAPI = "dpapi:"
PLAIN = "plain:"


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inb = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(inb), "MGA Encoder", None, None, None, 0, ctypes.byref(out))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(inb), None, None, None, None, 0, ctypes.byref(out))
    if not ok:
        raise OSError("DPAPI falhou")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(text: str) -> str:
    if not text:
        return ""
    if sys.platform == "win32":
        # Em Windows, nunca rebaixar silenciosamente para texto puro: uma falha
        # da DPAPI deve impedir o salvamento, não expor senhas e tokens no JSON.
        protected = _dpapi(text.encode("utf-8"), True)
        return DPAPI + base64.b64encode(protected).decode()
    return PLAIN + text


def unprotect(value: str) -> str:
    if not value:
        return ""
    if value.startswith(DPAPI):
        try:
            return _dpapi(base64.b64decode(value[len(DPAPI):]), False).decode("utf-8")
        except Exception:
            return ""                                  # outro usuário/computador: precisa digitar de novo
    if value.startswith(PLAIN):
        return value[len(PLAIN):]
    return value                                       # valor antigo, sem marca
