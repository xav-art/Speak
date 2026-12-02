"""
Windows Credential Manager (DPAPI-encrypted) secret storage for Speak.
- Uses native advapi32.dll CredWriteW / CredReadW / CredDeleteW (CRED_TYPE_GENERIC).
- Encrypted at rest by Windows DPAPI tied strictly to the current Windows user account.
- Invisible to environment variables (`env`/`set`), child processes, config.json, and logs.
- Stores one isolated vault slot per Cloud AI provider (`Speak:GeminiApiKey`,
  `Speak:OpenAIApiKey`, `Speak:ClaudeApiKey`, `Speak:DeepSeekApiKey`, `Speak:CustomApiKey`)
  with automatic transparent migration from legacy `SpeakV2:GeminiApiKey`.
"""

import ctypes
import ctypes.wintypes as wintypes
import os

from .paths import log

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2

PROVIDER_TARGETS = {
    "gemini": "Speak:GeminiApiKey",
    "openai": "Speak:OpenAIApiKey",
    "claude": "Speak:ClaudeApiKey",
    "deepseek": "Speak:DeepSeekApiKey",
    "custom": "Speak:CustomApiKey",
}
GEMINI_TARGET_NAME = PROVIDER_TARGETS["gemini"]
LEGACY_GEMINI_TARGET_NAME = "SpeakV2:GeminiApiKey"

_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_advapi32.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
_advapi32.CredReadW.restype = wintypes.BOOL
_advapi32.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
_advapi32.CredWriteW.restype = wintypes.BOOL
_advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
_advapi32.CredDeleteW.restype = wintypes.BOOL
_advapi32.CredFree.argtypes = [ctypes.c_void_p]
_advapi32.CredFree.restype = None


def target_for_provider(provider):
    key = str(provider or "gemini").strip().lower()
    return PROVIDER_TARGETS.get(key, f"Speak:{key.capitalize()}ApiKey")


def read_secret(target=GEMINI_TARGET_NAME):
    """Read a secret string from Windows Credential Manager, or return '' if absent."""
    pcred = ctypes.POINTER(CREDENTIALW)()
    if not _advapi32.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        return ""
    try:
        cred = pcred.contents
        size = int(cred.CredentialBlobSize or 0)
        if size <= 0 or not cred.CredentialBlob:
            return ""
        raw = bytes(ctypes.cast(cred.CredentialBlob, ctypes.POINTER(ctypes.c_ubyte * size)).contents)
        return raw.decode("utf-16-le", errors="ignore").strip("\x00").strip()
    finally:
        _advapi32.CredFree(pcred)


def write_secret(secret_value, target=GEMINI_TARGET_NAME, username="Speak", comment=None):
    """Write (or delete if empty) a DPAPI-encrypted secret in Windows Credential Manager."""
    val = str(secret_value or "").strip()
    if not val:
        return delete_secret(target=target)
    encoded = val.encode("utf-16-le")
    buf = (ctypes.c_ubyte * len(encoded)).from_buffer_copy(encoded)
    cred = CREDENTIALW()
    cred.Flags = 0
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.Comment = comment or "Speak opt-in Cloud AI credential (DPAPI encrypted)"
    cred.CredentialBlobSize = len(encoded)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = username
    ok = bool(_advapi32.CredWriteW(ctypes.byref(cred), 0))
    if not ok:
        err = ctypes.get_last_error()
        log(f"[Vault] CredWriteW failed (win32 error {err}).", level="warning")
    return ok


def delete_secret(target=GEMINI_TARGET_NAME):
    """Remove a credential from Windows Credential Manager."""
    ok = bool(_advapi32.CredDeleteW(target, CRED_TYPE_GENERIC, 0))
    if not ok:
        # ERROR_NOT_FOUND (1168) is a clean no-op
        if ctypes.get_last_error() == 1168:
            return True
    return ok


def scrub_plaintext_env_key():
    """Remove any plaintext GEMINI_API_KEY from HKCU\\Environment and current process env."""
    os.environ.pop("GEMINI_API_KEY", None)
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, "GEMINI_API_KEY")
            except FileNotFoundError:
                pass
    except Exception:
        pass


def migrate_legacy_gemini_vault():
    """Promote legacy SpeakV2:GeminiApiKey or plaintext HKCU\\Environment key into Speak:GeminiApiKey."""
    if read_secret(GEMINI_TARGET_NAME):
        scrub_plaintext_env_key()
        return True
    legacy = read_secret(LEGACY_GEMINI_TARGET_NAME)
    if legacy:
        if write_secret(legacy, target=GEMINI_TARGET_NAME):
            scrub_plaintext_env_key()
            return True
    found = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "GEMINI_API_KEY")
            if isinstance(val, str) and val.strip():
                found = val.strip()
    except Exception:
        pass
    if found:
        if write_secret(found, target=GEMINI_TARGET_NAME):
            scrub_plaintext_env_key()
            log("[Vault] Migrated Gemini credential into Windows Credential Manager (DPAPI).")
            return True
    return False


# Backward-compatible alias
migrate_plaintext_env_to_vault = migrate_legacy_gemini_vault
