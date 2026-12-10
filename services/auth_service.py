"""
services/auth_service.py — Autenticación Multiusuario y Cliente REST Supabase (RLS)

Provee autenticación real (Google OAuth + Email/Contraseña + Recuperación de clave)
y acceso REST autenticado por JWT contra Supabase PostgREST, aplicando Row-Level
Security (RLS) a nivel de motor PostgreSQL (`auth.uid() = user_id`).

Modo dual sin romper desarrollo local ni los tests congelados:
  - Si `SUPABASE_URL` y `SUPABASE_ANON_KEY` están configurados (entorno o st.secrets),
    activa el modo nube multiusuario con login obligatorio.
  - Si NO están configurados, StockLab opera en modo local SQLite sin cambios.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time
from typing import Any, Optional
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv

load_dotenv()

_SESSION_USER_KEY = "_sl_auth_user"
_SESSION_GUEST_KEY = "_sl_guest_mode"
_COOKIE_RT_NAME = "sl_rt"
_COOKIE_MAX_AGE_S = 60 * 60 * 24 * 7  # 7 días
_HTTP_TIMEOUT = 12

_ERR_MAP_ES = {
    "invalid login credentials": "Correo electrónico o contraseña incorrectos.",
    "email not confirmed": "Debes confirmar tu correo electrónico desde el enlace recibido antes de entrar.",
    "user already registered": "Ya existe una cuenta registrada con este correo electrónico.",
    "password should be at least": "La contraseña debe tener al menos 8 caracteres.",
    "unable to validate email address": "El formato del correo electrónico no es válido.",
    "email rate limit exceeded": "Has superado el límite temporal de envíos de correo. Espera unos minutos.",
    "signup is disabled": "El registro de nuevas cuentas está desactivado temporalmente.",
}


def _leer_config(clave: str, default: str = "") -> str:
    """Lee una variable de entorno o de st.secrets sin lanzar error si no existe."""
    val = os.getenv(clave)
    if val and val.strip():
        return val.strip()
    try:
        import streamlit as st
        if clave in st.secrets:
            s_val = str(st.secrets[clave]).strip()
            if s_val:
                return s_val
    except Exception:
        pass
    return default


def get_supabase_url() -> str:
    return _leer_config("SUPABASE_URL").rstrip("/")


def get_supabase_anon_key() -> str:
    return _leer_config("SUPABASE_ANON_KEY")


def get_app_public_url() -> str:
    return _leer_config("APP_PUBLIC_URL", "http://localhost:8501").rstrip("/")


def get_google_client_id() -> str:
    return _leer_config("GOOGLE_CLIENT_ID")


def get_google_client_secret() -> str:
    return _leer_config("GOOGLE_CLIENT_SECRET")


def is_cloud_auth_enabled() -> bool:
    """True si Supabase Auth + PostgreSQL multiusuario están configurados."""
    url = get_supabase_url()
    anon = get_supabase_anon_key()
    return bool(url.startswith("https://") and len(anon) >= 20)


def is_direct_google_oauth_enabled() -> bool:
    """
    True si GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET están configurados,
    habilitando Google OAuth directo contra APP_PUBLIC_URL + Supabase `grant_type=id_token`
    (muestra tu URL pública en la pantalla de Google en lugar de `<ref>.supabase.co`).
    """
    cid = get_google_client_id()
    csec = get_google_client_secret()
    app_url = get_app_public_url()
    return bool(
        is_cloud_auth_enabled()
        and len(cid) >= 20
        and len(csec) >= 10
        and app_url.startswith(("https://", "http://"))
    )


def _traducir_error_auth(resp_json: Any, fallback: str) -> str:
    msg = ""
    if isinstance(resp_json, dict):
        msg = str(
            resp_json.get("error_description")
            or resp_json.get("msg")
            or resp_json.get("message")
            or resp_json.get("error")
            or ""
        ).strip()
    low = msg.lower()
    for patron, texto_es in _ERR_MAP_ES.items():
        if patron in low:
            return texto_es
    return msg if msg else fallback


def _auth_headers(access_token: Optional[str] = None) -> dict[str, str]:
    anon = get_supabase_anon_key()
    hdrs = {
        "apikey": anon,
        "Content-Type": "application/json",
    }
    if access_token:
        hdrs["Authorization"] = f"Bearer {access_token}"
    elif anon.startswith("eyJ"):
        # Solo enviar Authorization: Bearer con claves JWT clásicas (anon);
        # las nuevas claves `sb_publishable_...` se envían únicamente en `apikey`.
        hdrs["Authorization"] = f"Bearer {anon}"
    return hdrs


def _construir_sesion_usuario(data: dict) -> Optional[dict]:
    """Normaliza la respuesta de Supabase Auth en un dict de sesión consistente."""
    access_token = data.get("access_token")
    user_obj = data.get("user") or {}
    uid = user_obj.get("id")
    if not access_token or not uid:
        return None

    meta = user_obj.get("user_metadata") or {}
    email = str(user_obj.get("email") or "").strip().lower()
    full_name = str(
        meta.get("full_name")
        or meta.get("name")
        or (email.split("@")[0] if email else "Usuario")
    ).strip()
    expires_in = int(data.get("expires_in") or 3600)
    return {
        "id": str(uid),
        "email": email,
        "name": full_name,
        "avatar_url": str(meta.get("avatar_url") or meta.get("picture") or ""),
        "provider": str((user_obj.get("app_metadata") or {}).get("provider") or "email"),
        "access_token": str(access_token),
        "refresh_token": str(data.get("refresh_token") or ""),
        "expires_at": int(time.time()) + max(60, expires_in),
    }


def _guardar_sesion_en_estado(user_dict: dict) -> None:
    try:
        import streamlit as st
        st.session_state[_SESSION_USER_KEY] = user_dict
        rt = str(user_dict.get("refresh_token") or "").strip()
        if rt:
            st.session_state["_sl_pending_cookie_rt"] = rt
        st.session_state.pop("_sl_clear_cookie", None)
        st.session_state.pop("_sl_logged_out", None)
        st.session_state.pop(_SESSION_GUEST_KEY, None)
    except Exception:
        pass


def _intentar_restaurar_desde_cookie() -> Optional[dict]:
    """
    Restaura automáticamente la sesión tras pulsar F5 leyendo la cookie `sl_rt`
    mediante `st.context.cookies` (nativo en Streamlit) y rotando el refresh_token
    en Supabase Auth. No intenta restaurar si hay un callback OAuth en curso o
    si el usuario acaba de cerrar sesión explícitamente.
    """
    try:
        import streamlit as st
        if st.session_state.get("_sl_logged_out") or st.session_state.get("_sl_cookie_restore_tried"):
            return None
        # No interferir con callbacks OAuth / Magic Link / Recovery entrantes
        qp = st.query_params
        if any(k in qp for k in ("code", "auth_at", "error", "error_description")):
            return None
        st.session_state["_sl_cookie_restore_tried"] = True

        cookies = getattr(getattr(st, "context", None), "cookies", None)
        if not cookies:
            return None
        rt = str(cookies.get(_COOKIE_RT_NAME) or "").strip()
        if not rt or len(rt) < 10:
            return None

        ok, refreshed = _refresh_session(rt)
        if ok and refreshed:
            _guardar_sesion_en_estado(refreshed)
            return refreshed

        # Token expirado o revocado: marcar limpieza de cookie en el navegador
        st.session_state["_sl_clear_cookie"] = True
    except Exception:
        pass
    return None


def sync_auth_cookie() -> None:
    """
    Sincroniza la cookie `sl_rt` en el navegador (mismo origen, SameSite=Lax, Secure en HTTPS)
    únicamente cuando la sesión acaba de iniciarse/rotarse o cuando se ha cerrado sesión.
    """
    if not is_cloud_auth_enabled():
        return
    try:
        import json as _json
        import streamlit as st
        import streamlit.components.v1 as components

        if st.session_state.pop("_sl_clear_cookie", False):
            st.session_state.pop("_sl_pending_cookie_rt", None)
            st.session_state.pop("_sl_synced_cookie_rt", None)
            components.html(
                f"""
                <script>
                (function() {{
                    try {{
                        const doc = (window.parent || window).document;
                        const sec = ((window.parent || window).location.protocol === "https:") ? "; Secure" : "";
                        doc.cookie = "{_COOKIE_RT_NAME}=; path=/; max-age=0; SameSite=Lax" + sec;
                    }} catch (e) {{}}
                }})();
                </script>
                """,
                height=0,
            )
            return

        pending_rt = str(st.session_state.get("_sl_pending_cookie_rt") or "").strip()
        synced_rt = str(st.session_state.get("_sl_synced_cookie_rt") or "").strip()
        if pending_rt and pending_rt != synced_rt:
            rt_js = _json.dumps(pending_rt)
            components.html(
                f"""
                <script>
                (function() {{
                    try {{
                        const win = window.parent || window;
                        const sec = (win.location.protocol === "https:") ? "; Secure" : "";
                        win.document.cookie = "{_COOKIE_RT_NAME}=" + encodeURIComponent({rt_js})
                            + "; path=/; max-age={_COOKIE_MAX_AGE_S}; SameSite=Lax" + sec;
                    }} catch (e) {{}}
                }})();
                </script>
                """,
                height=0,
            )
            st.session_state["_sl_synced_cookie_rt"] = pending_rt
    except Exception:
        pass


def get_current_user() -> Optional[dict]:
    """
    Devuelve el usuario autenticado actual (con restauración automática tras F5 y
    renovación automática de JWT) o None si no hay sesión iniciada.
    """
    if not is_cloud_auth_enabled():
        return None
    try:
        import streamlit as st
        user = st.session_state.get(_SESSION_USER_KEY)
    except Exception:
        return None

    if not isinstance(user, dict) or not user.get("id") or not user.get("access_token"):
        user = _intentar_restaurar_desde_cookie()
        if not isinstance(user, dict) or not user.get("id") or not user.get("access_token"):
            return None

    # Refrescar automáticamente si faltan menos de 3 minutos para expirar
    expires_at = int(user.get("expires_at") or 0)
    if expires_at > 0 and time.time() >= (expires_at - 180):
        rt = user.get("refresh_token")
        if rt:
            ok, refreshed = _refresh_session(rt)
            if ok and refreshed:
                _guardar_sesion_en_estado(refreshed)
                return refreshed
        if time.time() >= expires_at:
            sign_out()
            return None

    return user


def is_cloud_user_authenticated() -> bool:
    return get_current_user() is not None


def is_guest_mode() -> bool:
    """Devuelve True si el visitante navega en modo invitado (sin cuenta en la nube)."""
    if not is_cloud_auth_enabled():
        return False
    if is_cloud_user_authenticated():
        return False
    try:
        import streamlit as st
        return bool(st.session_state.get(_SESSION_GUEST_KEY, False))
    except Exception:
        return False


def enter_guest_mode() -> None:
    """Activa la sesión efímera de exploración como invitado sin escribir en Supabase."""
    try:
        import streamlit as st
        st.session_state[_SESSION_GUEST_KEY] = True
        st.session_state.pop("_sl_logged_out", None)
        st.session_state.pop("_sl_last_view_sig", None)
        st.session_state["menu_activo"] = "Dashboard"
    except Exception:
        pass


def exit_guest_mode() -> None:
    """Sale del modo invitado y regresa a la pantalla de acceso/registro."""
    try:
        import streamlit as st
        for k in (
            _SESSION_GUEST_KEY,
            "_sl_auth_scrolled_top",
            "_sl_last_view_sig",
            "mostrar_modal_cuenta",
            "compra_preseleccionada",
            "accion_activa",
        ):
            st.session_state.pop(k, None)
    except Exception:
        pass


def get_current_user_id() -> str:
    """Devuelve el UUID del usuario en modo nube, 'guest' en modo invitado, o 'local' en SQLite."""
    user = get_current_user()
    if user and user.get("id"):
        return str(user["id"])
    if is_guest_mode():
        return "guest"
    return "local"


def get_current_access_token() -> Optional[str]:
    user = get_current_user()
    return user.get("access_token") if user else None


def _refresh_session(refresh_token: str) -> tuple[bool, Optional[dict]]:
    base = get_supabase_url()
    if not base or not refresh_token:
        return False, None
    try:
        resp = requests.post(
            f"{base}/auth/v1/token?grant_type=refresh_token",
            headers=_auth_headers(),
            json={"refresh_token": refresh_token},
            timeout=_HTTP_TIMEOUT,
        )
        if resp.status_code == 200:
            sesion = _construir_sesion_usuario(resp.json())
            if sesion:
                return True, sesion
    except Exception:
        pass
    return False, None


def sign_in_email(email: str, password: str) -> tuple[bool, str]:
    """Inicia sesión con correo electrónico y contraseña en Supabase Auth."""
    if not is_cloud_auth_enabled():
        return False, "Supabase no está configurado en este entorno."
    email_limpio = (email or "").strip().lower()
    if not email_limpio or not password:
        return False, "Introduce tu correo electrónico y contraseña."

    try:
        resp = requests.post(
            f"{get_supabase_url()}/auth/v1/token?grant_type=password",
            headers=_auth_headers(),
            json={"email": email_limpio, "password": password},
            timeout=_HTTP_TIMEOUT,
        )
        data = resp.json() if resp.content else {}
        if resp.status_code == 200:
            sesion = _construir_sesion_usuario(data)
            if sesion:
                _guardar_sesion_en_estado(sesion)
                return True, "Sesión iniciada correctamente."
            return False, "Respuesta de autenticación incompleta."
        return False, _traducir_error_auth(data, "No se pudo iniciar sesión.")
    except requests.RequestException:
        return False, "No se pudo conectar con el servidor de autenticación. Inténtalo de nuevo."
    except Exception as e:
        return False, f"Error inesperado al iniciar sesión: {e}"


def sign_up_email(email: str, password: str, full_name: str = "") -> tuple[bool, str, bool]:
    """
    Registra una nueva cuenta con email y contraseña.
    Retorna `(ok, mensaje, requiere_confirmacion_email)`.
    """
    if not is_cloud_auth_enabled():
        return False, "Supabase no está configurado en este entorno.", False
    email_limpio = (email or "").strip().lower()
    nombre_limpio = (full_name or "").strip()
    if not email_limpio or "@" not in email_limpio:
        return False, "Introduce un correo electrónico válido.", False
    if not password or len(password) < 8:
        return False, "La contraseña debe tener al menos 8 caracteres.", False

    try:
        payload: dict[str, Any] = {
            "email": email_limpio,
            "password": password,
            "data": {"full_name": nombre_limpio} if nombre_limpio else {},
        }
        resp = requests.post(
            f"{get_supabase_url()}/auth/v1/signup",
            headers=_auth_headers(),
            json=payload,
            timeout=_HTTP_TIMEOUT,
        )
        data = resp.json() if resp.content else {}
        if resp.status_code in (200, 201):
            # Si Supabase devuelve sesión directa (confirmación desactivada)
            sesion = _construir_sesion_usuario(data)
            if sesion:
                _guardar_sesion_en_estado(sesion)
                return True, "Cuenta creada e inicio de sesión automático completado.", False
            # Confirmación por correo requerida
            if data.get("id") or (data.get("user") or {}).get("id"):
                return (
                    True,
                    "Cuenta creada. Revisa tu bandeja de entrada y confirma tu correo antes de entrar.",
                    True,
                )
        return False, _traducir_error_auth(data, "No se pudo crear la cuenta."), False
    except requests.RequestException:
        return False, "No se pudo conectar con el servidor de registro.", False
    except Exception as e:
        return False, f"Error inesperado al registrar la cuenta: {e}", False


def send_password_reset(email: str) -> tuple[bool, str]:
    """Envía un correo de restablecimiento de contraseña vía Supabase Auth."""
    if not is_cloud_auth_enabled():
        return False, "Supabase no está configurado en este entorno."
    email_limpio = (email or "").strip().lower()
    if not email_limpio or "@" not in email_limpio:
        return False, "Introduce un correo electrónico válido."

    try:
        resp = requests.post(
            f"{get_supabase_url()}/auth/v1/recover",
            headers=_auth_headers(),
            json={
                "email": email_limpio,
                "redirect_to": get_app_public_url(),
            },
            timeout=_HTTP_TIMEOUT,
        )
        if resp.status_code in (200, 204):
            return True, "Si el correo existe, recibirás un enlace para restablecer tu contraseña."
        data = resp.json() if resp.content else {}
        return False, _traducir_error_auth(data, "No se pudo enviar el correo de recuperación.")
    except requests.RequestException:
        return False, "Error de red al solicitar la recuperación de contraseña."


def send_magic_link(email: str) -> tuple[bool, str]:
    """Envía un enlace mágico de acceso directo (sin contraseña) vía Supabase Auth."""
    if not is_cloud_auth_enabled():
        return False, "Supabase no está configurado en este entorno."
    email_limpio = (email or "").strip().lower()
    if not email_limpio or "@" not in email_limpio:
        return False, "Introduce un correo electrónico válido."

    try:
        resp = requests.post(
            f"{get_supabase_url()}/auth/v1/otp",
            headers=_auth_headers(),
            json={
                "email": email_limpio,
                "create_user": True,
                "email_redirect_to": get_app_public_url(),
            },
            timeout=_HTTP_TIMEOUT,
        )
        if resp.status_code in (200, 204):
            return True, "Te hemos enviado un enlace de acceso directo a tu correo. Haz clic en él para entrar al instante."
        data = resp.json() if resp.content else {}
        return False, _traducir_error_auth(data, "No se pudo enviar el enlace de acceso directo.")
    except requests.RequestException:
        return False, "Error de red al enviar el enlace de acceso directo."


def resend_confirmation_email(email: str) -> tuple[bool, str]:
    """Reenvía el correo de verificación de cuenta a un usuario ya registrado."""
    if not is_cloud_auth_enabled():
        return False, "Supabase no está configurado en este entorno."
    email_limpio = (email or "").strip().lower()
    if not email_limpio or "@" not in email_limpio:
        return False, "Introduce un correo electrónico válido."

    try:
        resp = requests.post(
            f"{get_supabase_url()}/auth/v1/resend",
            headers=_auth_headers(),
            json={
                "type": "signup",
                "email": email_limpio,
            },
            timeout=_HTTP_TIMEOUT,
        )
        if resp.status_code in (200, 204):
            return True, "Si tu cuenta está pendiente de confirmación, hemos reenviado el enlace a tu correo."
        data = resp.json() if resp.content else {}
        return False, _traducir_error_auth(data, "No se pudo reenviar el correo de confirmación.")
    except requests.RequestException:
        return False, "Error de red al reenviar el correo de confirmación."


def update_password_with_token(access_token: str, new_password: str) -> tuple[bool, str]:
    """Actualiza la contraseña de un usuario usando el access_token recibido en el flujo de recuperación."""
    if not is_cloud_auth_enabled() or not access_token:
        return False, "Enlace de recuperación inválido o expirado."
    if not new_password or len(new_password) < 8:
        return False, "La nueva contraseña debe tener al menos 8 caracteres."

    try:
        resp = requests.put(
            f"{get_supabase_url()}/auth/v1/user",
            headers=_auth_headers(access_token),
            json={"password": new_password},
            timeout=_HTTP_TIMEOUT,
        )
        if resp.status_code == 200:
            return True, "Contraseña actualizada correctamente. Ya puedes iniciar sesión con tu nueva clave."
        data = resp.json() if resp.content else {}
        return False, _traducir_error_auth(data, "No se pudo actualizar la contraseña.")
    except requests.RequestException:
        return False, "Error de conexión al actualizar la contraseña."


def is_google_oauth_enabled() -> bool:
    """Consulta `/auth/v1/settings` (cacheado 5 min) para saber si Google OAuth está activo."""
    if not is_cloud_auth_enabled():
        return False
    try:
        import streamlit as st
        return _check_google_provider_cached(get_supabase_url(), get_supabase_anon_key())
    except Exception:
        return False


def _fetch_google_provider(base_url: str, anon_key: str) -> bool:
    try:
        hdrs = {"apikey": anon_key}
        if anon_key.startswith("eyJ"):
            hdrs["Authorization"] = f"Bearer {anon_key}"
        resp = requests.get(f"{base_url}/auth/v1/settings", headers=hdrs, timeout=6)
        if resp.status_code == 200:
            ext = (resp.json() or {}).get("external") or {}
            return bool(ext.get("google"))
    except Exception:
        pass
    return False


try:
    import streamlit as _st_auth

    @_st_auth.cache_data(ttl=300, show_spinner=False)
    def _check_google_provider_cached(base_url: str, anon_key: str) -> bool:
        return _fetch_google_provider(base_url, anon_key)

    @_st_auth.cache_resource
    def _get_pkce_store() -> dict[str, tuple[str, float]]:
        return {}

    @_st_auth.cache_resource
    def _get_google_oauth_store() -> dict[str, tuple[str, str, str, float]]:
        return {}
except Exception:
    _FALLBACK_PKCE_STORE: dict[str, tuple[str, float]] = {}
    _FALLBACK_GOOGLE_STORE: dict[str, tuple[str, str, str, float]] = {}

    def _check_google_provider_cached(base_url: str, anon_key: str) -> bool:
        return _fetch_google_provider(base_url, anon_key)

    def _get_pkce_store() -> dict[str, tuple[str, float]]:
        return _FALLBACK_PKCE_STORE

    def _get_google_oauth_store() -> dict[str, tuple[str, str, str, float]]:
        return _FALLBACK_GOOGLE_STORE


def _limpiar_pkce_expirados(store: dict[str, Any]) -> None:
    ahora = time.time()
    expirados = [k for k, vals in list(store.items()) if vals[-1] < ahora]
    for k in expirados:
        store.pop(k, None)


def _build_direct_google_oauth_url() -> str:
    """
    Construye una URL de autorización directa contra Google OAuth 2.0 (PKCE S256 + Nonce SHA-256)
    con `redirect_uri = APP_PUBLIC_URL`. Al volver el usuario, el backend intercambia el código
    por un `id_token` y abre sesión en Supabase vía `POST /auth/v1/token?grant_type=id_token`.
    """
    store = _get_google_oauth_store()
    _limpiar_pkce_expirados(store)

    redirect_uri = get_app_public_url()
    state = None
    verifier = None
    raw_nonce = None
    try:
        import streamlit as st
        st_prev = st.session_state.get("_sl_google_direct_state")
        if st_prev and st_prev in store:
            prev_ver, prev_nonce, prev_redir, prev_exp = store[st_prev]
            if prev_redir == redirect_uri and prev_exp > time.time() + 60:
                state = st_prev
                verifier = prev_ver
                raw_nonce = prev_nonce
    except Exception:
        pass

    if not state or not verifier or not raw_nonce:
        state = f"slg_{secrets.token_urlsafe(18)}"
        verifier = secrets.token_urlsafe(48)
        raw_nonce = secrets.token_urlsafe(32)
        store[state] = (verifier, raw_nonce, redirect_uri, time.time() + 600)
        try:
            import streamlit as st
            st.session_state["_sl_google_direct_state"] = state
        except Exception:
            pass

    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    # Supabase GoTrue valida nonce OIDC comparando sha256(raw_nonce) en hexadecimal minúsculas
    nonce_hash = hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()

    params = urlencode({
        "client_id": get_google_client_id(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce_hash,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"


def get_google_oauth_url() -> str:
    """
    Construye la URL de autorización OAuth de Google con PKCE S256 (RFC 7636).
    Si GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET están configurados, usa Google OAuth directo
    contra APP_PUBLIC_URL (muestra `stocklab-terminal.streamlit.app` en Google en vez de supabase.co);
    en caso contrario mantiene el fallback automático contra Supabase `/auth/v1/authorize`.
    """
    base = get_supabase_url()
    if not base or not is_google_oauth_enabled():
        return ""

    if is_direct_google_oauth_enabled():
        return _build_direct_google_oauth_url()

    store = _get_pkce_store()
    _limpiar_pkce_expirados(store)

    # Reutilizar verifier de esta sesión de Streamlit si sigue vigente
    state_id = None
    verifier = None
    try:
        import streamlit as st
        st_prev = st.session_state.get("_sl_pkce_state")
        if st_prev and st_prev in store and store[st_prev][1] > time.time() + 60:
            state_id = st_prev
            verifier = store[st_prev][0]
    except Exception:
        pass

    if not state_id or not verifier:
        state_id = secrets.token_urlsafe(16)
        verifier = secrets.token_urlsafe(48)
        store[state_id] = (verifier, time.time() + 600)
        try:
            import streamlit as st
            st.session_state["_sl_pkce_state"] = state_id
        except Exception:
            pass

    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    # Usar Site URL exacta sin query params extra (evita que Supabase los elimine en el callback)
    redirect_url = get_app_public_url()

    params = urlencode({
        "provider": "google",
        "redirect_to": redirect_url,
        "code_challenge": challenge,
        "code_challenge_method": "s256",
    })
    return f"{base}/auth/v1/authorize?{params}"


def complete_google_direct_oauth(auth_code: str, state: str) -> tuple[bool, str]:
    """
    Completa el acceso directo con Google:
      1) Valida el parámetro `state` anti-CSRF (un solo uso) y recupera PKCE verifier + nonce.
      2) Intercambia `code` en `https://oauth2.googleapis.com/token` por un `id_token` firmado.
      3) Entrega el `id_token` + `nonce` original a Supabase (`/auth/v1/token?grant_type=id_token`).
    """
    if not is_direct_google_oauth_enabled() or not auth_code or not state:
        return False, "Parámetros de autorización con Google incompletos."

    store = _get_google_oauth_store()
    _limpiar_pkce_expirados(store)

    entry = store.pop(state, None)
    try:
        import streamlit as st
        if st.session_state.get("_sl_google_direct_state") == state:
            st.session_state.pop("_sl_google_direct_state", None)
    except Exception:
        pass

    if not entry:
        return False, "La solicitud de acceso con Google ha expirado. Vuelve a pulsar «Continuar con Google»."

    verifier, raw_nonce, redirect_uri, _exp = entry

    try:
        g_resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": auth_code,
                "client_id": get_google_client_id(),
                "client_secret": get_google_client_secret(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
            timeout=_HTTP_TIMEOUT,
        )
        g_data = g_resp.json() if g_resp.content else {}
    except requests.RequestException:
        return False, "Error de conexión al validar el acceso con Google."

    if g_resp.status_code != 200 or not g_data.get("id_token"):
        err_code = str(g_data.get("error") or "").lower()
        if err_code == "redirect_uri_mismatch":
            return False, "La URL de retorno no está autorizada todavía en Google Cloud OAuth."
        return False, _traducir_error_auth(g_data, "No se pudo completar el acceso con Google.")

    id_token = str(g_data["id_token"])

    try:
        sb_resp = requests.post(
            f"{get_supabase_url()}/auth/v1/token?grant_type=id_token",
            headers=_auth_headers(),
            json={
                "provider": "google",
                "id_token": id_token,
                "nonce": raw_nonce,
            },
            timeout=_HTTP_TIMEOUT,
        )
        sb_data = sb_resp.json() if sb_resp.content else {}
    except requests.RequestException:
        return False, "Error de conexión al abrir tu sesión en StockLab."

    if sb_resp.status_code == 200:
        sesion = _construir_sesion_usuario(sb_data)
        if sesion:
            _guardar_sesion_en_estado(sesion)
            return True, "Sesión iniciada con Google."
        return False, "Respuesta de sesión incompleta tras validar con Google."

    return False, _traducir_error_auth(sb_data, "No se pudo abrir sesión con tu cuenta de Google.")


def complete_oauth_from_pkce_code(auth_code: str, state_id: str = "") -> tuple[bool, str]:
    """Intercambia un código PKCE (`?code=...`) servidor-a-servidor contra Supabase."""
    if not is_cloud_auth_enabled() or not auth_code:
        return False, "Parámetros de autorización OAuth incompletos."

    store = _get_pkce_store()
    _limpiar_pkce_expirados(store)

    # Ordenar candidatos: primero state_id exacto (si llegó), luego los más recientes
    candidatos: list[tuple[str, str]] = []
    if state_id and state_id in store:
        candidatos.append((state_id, store[state_id][0]))
    for sid, (ver, _exp) in sorted(store.items(), key=lambda kv: kv[1][1], reverse=True):
        if sid != state_id:
            candidatos.append((sid, ver))

    if not candidatos:
        return False, "La solicitud de acceso con Google ha expirado. Vuelve a pulsar «Continuar con Google»."

    ultimo_error = "No se pudo completar el acceso con Google."
    for sid, verifier in candidatos[:8]:
        try:
            resp = requests.post(
                f"{get_supabase_url()}/auth/v1/token?grant_type=pkce",
                headers=_auth_headers(),
                json={"auth_code": auth_code, "code_verifier": verifier},
                timeout=_HTTP_TIMEOUT,
            )
            data = resp.json() if resp.content else {}
            if resp.status_code == 200:
                store.pop(sid, None)
                sesion = _construir_sesion_usuario(data)
                if sesion:
                    _guardar_sesion_en_estado(sesion)
                    return True, "Sesión iniciada con Google."
                return False, "Respuesta de sesión incompleta tras validar con Google."
            ultimo_error = _traducir_error_auth(data, ultimo_error)
            # Si el código ya no existe/expiró, no seguir probando
            if resp.status_code == 404:
                break
        except requests.RequestException:
            return False, "Error de conexión al validar el acceso con Google."

    return False, ultimo_error


def complete_oauth_from_tokens(access_token: str, refresh_token: str = "", expires_in: int = 3600) -> tuple[bool, str]:
    """
    Valida un access_token OAuth directamente contra `/auth/v1/user` en Supabase
    (nunca confía en parámetros URL sin verificación del servidor) y abre sesión.
    """
    if not is_cloud_auth_enabled() or not access_token:
        return False, "Token de autenticación ausente."
    try:
        resp = requests.get(
            f"{get_supabase_url()}/auth/v1/user",
            headers=_auth_headers(access_token),
            timeout=_HTTP_TIMEOUT,
        )
        if resp.status_code != 200:
            return False, "La sesión de Google no es válida o ha expirado."
        user_obj = resp.json()
        sesion = _construir_sesion_usuario({
            "access_token": access_token,
            "refresh_token": refresh_token or "",
            "expires_in": expires_in,
            "user": user_obj,
        })
        if not sesion:
            return False, "No se pudieron obtener los datos del usuario."
        _guardar_sesion_en_estado(sesion)
        return True, "Sesión iniciada con Google."
    except requests.RequestException:
        return False, "Error de conexión al validar la sesión de Google."


def sign_out() -> None:
    """Cierra la sesión en Supabase y limpia todos los datos privados de session_state."""
    try:
        import streamlit as st
        user = st.session_state.get(_SESSION_USER_KEY)
        if isinstance(user, dict) and user.get("access_token") and is_cloud_auth_enabled():
            try:
                requests.post(
                    f"{get_supabase_url()}/auth/v1/logout",
                    headers=_auth_headers(user["access_token"]),
                    timeout=5,
                )
            except Exception:
                pass
        for k in (
            _SESSION_USER_KEY,
            "_sl_pending_cookie_rt",
            "_sl_synced_cookie_rt",
            "ia_chat_hist",
            "ia_gemini_hist",
            "ia_ultimo_ticker",
            "ia_pending",
            "mostrar_modal_cuenta",
            "compra_preseleccionada",
            "accion_activa",
            "venta_activa",
            "edicion_activa",
            "eliminacion_activa",
        ):
            st.session_state.pop(k, None)
        st.session_state["_sl_logged_out"] = True
        st.session_state["_sl_clear_cookie"] = True
    except Exception:
        pass


def supabase_rest(
    method: str,
    table: str,
    access_token: Optional[str] = None,
    params: Optional[dict[str, Any]] = None,
    payload: Any = None,
    prefer: Optional[str] = None,
) -> tuple[bool, Any]:
    """
    Cliente PostgREST autenticado por JWT (aplica Row-Level Security en Supabase).
    Retorna `(ok, data_or_error_str)`.
    """
    token = access_token or get_current_access_token()
    base = get_supabase_url()
    if not base or not token:
        return False, "Sesión de usuario no disponible."

    headers = _auth_headers(token)
    if prefer:
        headers["Prefer"] = prefer

    url = f"{base}/rest/v1/{table}"
    try:
        resp = requests.request(
            method=method.upper(),
            url=url,
            headers=headers,
            params=params,
            json=payload,
            timeout=_HTTP_TIMEOUT,
        )
        if 200 <= resp.status_code < 300:
            if resp.content:
                try:
                    return True, resp.json()
                except Exception:
                    return True, resp.text
            return True, None
        try:
            err = resp.json()
        except Exception:
            err = resp.text
        return False, f"HTTP {resp.status_code}: {err}"
    except requests.RequestException as e:
        return False, f"Error de conexión con Supabase: {e}"


def delete_all_user_data() -> tuple[bool, str]:
    """
    Borra todos los datos privados del usuario autenticado (RGPD):
    cartera, watchlist, preferencias_alertas, alertas_enviadas_log e ia_consumo_diario.
    """
    user = get_current_user()
    if not user:
        return False, "No hay ninguna sesión activa."
    uid = user["id"]
    token = user["access_token"]
    tablas = (
        "cartera",
        "watchlist",
        "preferencias_alertas",
        "alertas_enviadas_log",
        "ia_consumo_diario",
    )
    errores = []
    for tbl in tablas:
        ok, err = supabase_rest(
            "DELETE",
            tbl,
            access_token=token,
            params={"user_id": f"eq.{uid}"},
        )
        if not ok:
            errores.append(f"{tbl}: {err}")
    if errores:
        return False, "Error parcial al borrar datos: " + "; ".join(errores)
    return True, "Todos tus datos privados han sido eliminados."
