"""
services/monetization.py — Gestión Segura de Monetización y Modo sin_anuncios (Fase 2)
======================================================================================
Controla de forma estricta y fail-safe cuándo StockLab puede cargar un banner discreto
de Google AdSense, garantizando riesgo CERO de tráfico inválido:

  1. Cuentas SIEMPRE exentas (`sin_anuncios = True`, 0 bytes de script AdSense):
       - Cuenta del propietario (`rubenda340@gmail.com`)
       - Cuentas con `public.profiles.sin_anuncios = TRUE` o `plan IN ('pro', 'admin')`
       - Correos listados en la variable de entorno `AD_FREE_EMAILS` (separados por coma)
       - Cuentas sintéticas/QA o de agente automatizado (`@stocklab.test`, `@example.com`,
         prefijo `agente.` o `robot.`) — regla crítica anti-baneo de AdSense
       - Entorno local (sin autenticación nube activa)

  2. Activación controlada por variables de entorno en Cloud Run:
       - `ADSENSE_CLIENT_ID`   (ej. "ca-pub-1234567890123456")
       - `ADSENSE_SLOT_FOOTER` (ID numérico del bloque responsive creado en AdSense)
       - `ADSENSE_ENABLED`     ("true" solo cuando Google AdSense haya aprobado el dominio)
       - `AD_FREE_EMAILS`      (opcional, correos extra separados por coma sin anuncios)
       - `SUPPORT_URL`         (opcional, enlace Ko-fi / Buy Me a Coffee)
"""

from __future__ import annotations

import html as _html
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

import streamlit as st

_DEFAULT_ADSENSE_CLIENT_ID = "ca-pub-8214309501209879"
_DEFAULT_IMPACT_VERIFICATION = "c1e6578a-bab7-4f5f-919a-60223353f45c"
_EDITORIAL_STATIC_PAGES = (
    "inicio.html",
    "guia-bolsa-espanola.html",
    "fiscalidad-bolsa-espana.html",
    "dividendos-ibex-35.html",
    "analisis-fundamental-ratios.html",
    "tasa-tobin-espana.html",
    "ordenes-y-gestion-riesgo.html",
    "sobre-stocklab.html",
)
_OWNER_AD_FREE_EMAILS = {"rubenda340@gmail.com"}
_BOT_OR_QA_DOMAINS = ("@stocklab.test", "@example.com", "@example.invalid", "@localhost")
_BOT_OR_QA_PREFIXES = ("agente.", "robot.", "qa_stocklab")
_PROFILE_CACHE_TTL_S = 300.0
_CLIENT_ID_RE = re.compile(r"^ca-pub-(\d{10,20})$")
_SLOT_ID_RE = re.compile(r"^\d{6,16}$")
_META_MARKER_RE = re.compile(
    r'\s*<meta\s+name="google-adsense-account"\s+content="[^"]*"\s*/?>',
    re.IGNORECASE,
)
_IMPACT_MARKER_RE = re.compile(
    r"""\s*<meta\s+name=['"]impact-site-verification['"]\s+(?:value|content)=['"][^'"]*['"]\s*/?>""",
    re.IGNORECASE,
)
_SCRIPT_MARKER_RE = re.compile(
    r'\s*<!-- sl-adsense-verify-start -->.*?<!-- sl-adsense-verify-end -->',
    re.DOTALL,
)


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def obtener_adsense_client_id() -> str:
    """Devuelve `ca-pub-...` válido o cadena vacía si no está configurado."""
    cid = _env("ADSENSE_CLIENT_ID")
    return cid if _CLIENT_ID_RE.match(cid) else ""


def obtener_adsense_slot_footer() -> str:
    """Devuelve el slot numérico de pie de página o cadena vacía."""
    slot = _env("ADSENSE_SLOT_FOOTER")
    return slot if _SLOT_ID_RE.match(slot) else ""


def adsense_activado() -> bool:
    """True solo si ADSENSE_ENABLED=true y hay client_id + slot válidos."""
    flag = _env("ADSENSE_ENABLED", "false").lower() in ("1", "true", "yes", "on")
    return bool(flag and obtener_adsense_client_id() and obtener_adsense_slot_footer())


def obtener_url_apoyo() -> str:
    """Enlace opcional de apoyo voluntario (Ko-fi / Buy Me a Coffee)."""
    url = _env("SUPPORT_URL")
    return url if url.startswith(("https://", "http://")) else ""


def _emails_exentos_env() -> set[str]:
    raw = _env("AD_FREE_EMAILS")
    if not raw:
        return set()
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def _es_email_exento_estatico(email: str) -> bool:
    e = (email or "").strip().lower()
    if not e:
        return False
    if e in _OWNER_AD_FREE_EMAILS or e in _emails_exentos_env():
        return True
    if any(e.endswith(dom) for dom in _BOT_OR_QA_DOMAINS):
        return True
    local = e.split("@", 1)[0]
    if any(local.startswith(pref) for pref in _BOT_OR_QA_PREFIXES):
        return True
    return False


def _leer_flags_perfil_usuario(user: dict[str, Any]) -> dict[str, Any]:
    """Lee `sin_anuncios` y `plan` de `public.profiles` con caché en session_state (5 min)."""
    uid = str((user or {}).get("id") or "")
    if not uid:
        return {"sin_anuncios": False, "plan": "free"}

    cache_key = "_sl_profile_ad_flags"
    cached = st.session_state.get(cache_key)
    now = time.monotonic()
    if (
        isinstance(cached, dict)
        and cached.get("uid") == uid
        and (now - float(cached.get("ts") or 0.0)) < _PROFILE_CACHE_TTL_S
    ):
        return cached["data"]

    data = {"sin_anuncios": False, "plan": "free"}
    try:
        from services.auth_service import supabase_rest
        ok, rows = supabase_rest(
            "GET",
            "profiles",
            params={"id": f"eq.{uid}", "select": "plan,sin_anuncios", "limit": 1},
        )
        if ok and isinstance(rows, list) and rows:
            row = rows[0]
            data = {
                "sin_anuncios": bool(row.get("sin_anuncios", False)),
                "plan": str(row.get("plan") or "free").strip().lower(),
            }
        else:
            # Si aún no se ejecutó la migración SQL de `sin_anuncios`, fallback limpio leyendo solo `plan`
            ok2, rows2 = supabase_rest(
                "GET",
                "profiles",
                params={"id": f"eq.{uid}", "select": "plan", "limit": 1},
            )
            if ok2 and isinstance(rows2, list) and rows2:
                data["plan"] = str(rows2[0].get("plan") or "free").strip().lower()
    except Exception:
        # Ante error transitorio, fail-safe: no arriesgar tráfico inválido
        data["sin_anuncios"] = True

    st.session_state[cache_key] = {"uid": uid, "ts": now, "data": data}
    return data


def usuario_sin_anuncios() -> bool:
    """
    True si la sesión actual está exenta de anuncios (no cargará jamás scripts de AdSense).
    - Local dev (sin auth nube): True (nunca carga anuncios en localhost).
    - Modo Invitado: False (pueden mostrarse anuncios si AdSense está activo).
    - Usuario autenticado: True si es propietario, está en AD_FREE_EMAILS, es cuenta
      bot/QA, o tiene `profiles.sin_anuncios = True` / `plan IN ('pro', 'admin')`.
    """
    try:
        from services.auth_service import (
            get_current_user,
            is_cloud_auth_enabled,
            is_guest_mode,
        )
    except Exception:
        return True

    if not is_cloud_auth_enabled():
        return True

    if is_guest_mode():
        return False

    user = get_current_user()
    if not user:
        return True  # En la puerta de login nunca mostramos anuncios

    email = str(user.get("email") or "").strip().lower()
    if _es_email_exento_estatico(email):
        return True

    flags = _leer_flags_perfil_usuario(user)
    if flags.get("sin_anuncios") or flags.get("plan") in ("pro", "admin"):
        return True

    return False


def debe_mostrar_anuncios() -> bool:
    """True únicamente si AdSense está aprobado/activo y la cuenta actual NO está exenta."""
    return adsense_activado() and (not usuario_sin_anuncios())


def render_banner_adsense_discreto() -> None:
    """
    Renderiza un único bloque publicitario discreto en la zona inferior (encima del pie).
    - No renderiza absolutamente nada (0 bytes de JS) si `debe_mostrar_anuncios()` es False.
    - Totalmente compatible con `@st.fragment` de la barra live (sin recargas de página).
    """
    if not debe_mostrar_anuncios():
        return

    client_id = _html.escape(obtener_adsense_client_id())
    slot_id = _html.escape(obtener_adsense_slot_footer())

    st.html(
        f"""
        <div style="margin:26px auto 4px auto;max-width:970px;padding:10px 12px 8px 12px;
                    border-radius:12px;background:rgba(15,23,38,0.55);
                    border:1px solid rgba(148,163,184,0.11);text-align:center;">
          <div style="font-family:'Inter',sans-serif;font-size:0.62rem;letter-spacing:0.12em;
                      text-transform:uppercase;color:#64748b;margin-bottom:6px;">
            Publicidad
          </div>
          <script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={client_id}"
                  crossorigin="anonymous"></script>
          <ins class="adsbygoogle"
               style="display:block;min-height:70px;max-height:110px;"
               data-ad-client="{client_id}"
               data-ad-slot="{slot_id}"
               data-ad-format="horizontal"
               data-full-width-responsive="true"></ins>
          <script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>
        </div>
        """,
        unsafe_allow_javascript=True,
    )


def _inject_adsense_head_tags(
    html_path: Path,
    client_id: str,
    include_script: bool = False,
    impact_token: str = "",
) -> None:
    if not html_path.exists():
        return
    try:
        raw = html_path.read_text(encoding="utf-8")
        cleaned = _META_MARKER_RE.sub("", raw)
        cleaned = _IMPACT_MARKER_RE.sub("", cleaned)
        cleaned = _SCRIPT_MARKER_RE.sub("", cleaned)

        injection = f'\n  <meta name="google-adsense-account" content="{client_id}" />'
        if impact_token:
            injection += f"\n  <meta name='impact-site-verification' value='{impact_token}'>"
        if include_script:
            injection += (
                "\n  <!-- sl-adsense-verify-start -->\n"
                f'  <script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={client_id}" '
                'crossorigin="anonymous"></script>\n'
                "  <!-- sl-adsense-verify-end -->"
            )

        if "</head>" in cleaned:
            updated = cleaned.replace("</head>", f"{injection}\n</head>", 1)
            if updated != raw:
                html_path.write_text(updated, encoding="utf-8")
    except Exception as exc:
        print(f"[MONETIZATION BOOTSTRAP WARN] No se pudo actualizar {html_path}: {exc}")


def bootstrap_archivos_raiz_y_meta() -> int:
    """
    Copia `ads.txt`, `robots.txt` y `sitemap.xml` al directorio estático raíz de Streamlit
    (servidos en /, /ads.txt, /robots.txt, /sitemap.xml) e inyecta `<meta name="google-adsense-account">`
    en `index.html`, `inicio.html` y `guia-bolsa-espanola.html`.
    Seguro en build Docker y en arranque de contenedor (nunca falla fatalmente).
    """
    app_root = Path(__file__).resolve().parent.parent
    app_static = app_root / "static"

    try:
        st_static = Path(st.__file__).resolve().parent / "static"
    except Exception as exc:
        print(f"[MONETIZATION BOOTSTRAP WARN] Streamlit static dir no localizado: {exc}")
        return 0

    for fname in ("robots.txt", "sitemap.xml", "ads.txt"):
        src = app_static / fname
        if src.exists() and st_static.is_dir():
            try:
                shutil.copyfile(src, st_static / fname)
            except Exception as exc:
                print(f"[MONETIZATION BOOTSTRAP WARN] No se pudo copiar {fname}: {exc}")

    client_id = (_env("ADSENSE_CLIENT_ID") or _DEFAULT_ADSENSE_CLIENT_ID).strip()
    m = _CLIENT_ID_RE.match(client_id)
    if m:
        pub_num = m.group(1)
        ads_txt_content = f"google.com, pub-{pub_num}, DIRECT, f08c47fec0942fa0\n"
        for target in (st_static / "ads.txt", app_static / "ads.txt"):
            try:
                target.write_text(ads_txt_content, encoding="utf-8")
            except Exception as exc:
                print(f"[MONETIZATION BOOTSTRAP WARN] No se pudo escribir {target}: {exc}")

        # En páginas editoriales ricas mantenemos la etiqueta de AdSense activa por defecto;
        # en el terminal Streamlit (/terminal/) y páginas legales NUNCA inyectamos script global.
        editorial_script = _env("ADSENSE_EDITORIAL_SCRIPT", "true").lower() in ("1", "true", "yes", "on")
        impact_token = (_env("IMPACT_SITE_VERIFICATION") or _DEFAULT_IMPACT_VERIFICATION).strip()
        _inject_adsense_head_tags(
            st_static / "index.html",
            client_id,
            include_script=False,
            impact_token=impact_token,
        )
        for static_page in _EDITORIAL_STATIC_PAGES:
            _inject_adsense_head_tags(
                app_static / static_page,
                client_id,
                include_script=editorial_script,
                impact_token=impact_token,
            )
        print(
            f"[MONETIZATION BOOTSTRAP OK] ads.txt/robots.txt/sitemap.xml + meta pub-{pub_num} "
            f"+ {len(_EDITORIAL_STATIC_PAGES)} páginas editoriales listos (editorial_script={editorial_script})"
        )

    return 0
