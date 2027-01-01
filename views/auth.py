"""
views/auth.py — Portada y Puerta de Acceso Multiusuario de StockLab (Obsidian Neon)

Soporta:
  - Inicio de sesión con Google (OAuth PKCE S256, `target="_blank"` compatible con Streamlit Cloud)
  - Inicio de sesión y registro con correo electrónico y contraseña
  - Acceso sin contraseña mediante Enlace Mágico (Magic Link)
  - Reenvío de correo de confirmación de cuenta
  - Flujo completo de recuperación y establecimiento de nueva contraseña (`type=recovery`)
"""

from __future__ import annotations

import html as _html
import streamlit as st
from services.auth_service import (
    complete_google_direct_oauth,
    complete_oauth_from_pkce_code,
    complete_oauth_from_tokens,
    enter_guest_mode,
    get_google_oauth_url,
    resend_confirmation_email,
    send_magic_link,
    send_password_reset,
    sign_in_email,
    sign_up_email,
    update_password_with_token,
)


def _procesar_callback_oauth() -> None:
    """
    Procesa los callbacks de retorno OAuth (Google directo o Supabase Auth):
      1) Google OAuth directo (`?code=...&state=slg_...`) → intercambia por `id_token` en Supabase.
      2) PKCE S256 de Supabase (`?code=...`): fallback OAuth o enlaces PKCE.
      3) Flujo de recuperación de contraseña (`auth_type=recovery` + `auth_at`).
      4) Fallback implícito (`?auth_at=...` / `#access_token=...`) para Magic Link o enlaces de email.
    """
    qp = st.query_params

    # 1. Callback OAuth con código de autorización (Google directo o Supabase PKCE)
    pkce_code = qp.get("code")
    oauth_state = str(qp.get("state") or "")
    oauth_s = str(qp.get("oauth_s") or "")
    if pkce_code:
        try:
            for k in (
                "code",
                "state",
                "oauth_s",
                "scope",
                "authuser",
                "prompt",
                "hd",
                "error",
                "error_description",
                "error_code",
            ):
                if k in st.query_params:
                    del st.query_params[k]
        except Exception:
            pass
        if oauth_state.startswith("slg_"):
            ok, msg = complete_google_direct_oauth(str(pkce_code), oauth_state)
        else:
            ok, msg = complete_oauth_from_pkce_code(str(pkce_code), oauth_s)
        if ok:
            st.rerun()
        else:
            st.session_state["_auth_flash_error"] = msg
        return

    # Error devuelto por proveedor OAuth
    oauth_err = qp.get("error_description") or qp.get("error")
    if oauth_err:
        try:
            for k in ("error", "error_description", "error_code", "state", "oauth_s", "scope", "authuser", "prompt", "hd"):
                if k in st.query_params:
                    del st.query_params[k]
        except Exception:
            pass
        if str(oauth_err).strip().lower() == "access_denied":
            st.session_state["_auth_flash_error"] = "Has cancelado el inicio de sesión con Google."
        else:
            st.session_state["_auth_flash_error"] = f"Error de acceso: {oauth_err}"
        return

    # 2. Callback de tokens (Magic Link, confirmación o recuperación de contraseña)
    at = qp.get("auth_at")
    rt = qp.get("auth_rt", "")
    exp_raw = qp.get("auth_exp", "3600")
    auth_type = str(qp.get("auth_type") or "").lower()

    if at:
        try:
            exp_i = int(exp_raw)
        except Exception:
            exp_i = 3600
        try:
            for k in ("auth_at", "auth_rt", "auth_exp", "auth_type"):
                if k in st.query_params:
                    del st.query_params[k]
        except Exception:
            pass

        if auth_type == "recovery":
            st.session_state["_sl_recovery_token"] = str(at)
            st.rerun()
            return

        ok, msg = complete_oauth_from_tokens(str(at), str(rt), exp_i)
        if ok:
            st.rerun()
        else:
            st.session_state["_auth_flash_error"] = msg
        return

    # Puente JS ligero solo si hay #access_token=... en la URL (Magic Link / Recovery)
    st.components.v1.html(
        """
        <script>
        (function() {
            try {
                const win = window.parent || window;
                const hash = win.location.hash || "";
                if (hash.includes("access_token=")) {
                    const p = new URLSearchParams(hash.replace(/^#/, ""));
                    const at = p.get("access_token");
                    const rt = p.get("refresh_token") || "";
                    const exp = p.get("expires_in") || "3600";
                    const tp = p.get("type") || "";
                    if (at) {
                        const url = new URL(win.location.href);
                        url.hash = "";
                        url.searchParams.set("auth_at", at);
                        if (rt) url.searchParams.set("auth_rt", rt);
                        url.searchParams.set("auth_exp", exp);
                        if (tp) url.searchParams.set("auth_type", tp);
                        win.location.replace(url.toString());
                    }
                }
            } catch (e) {}
        })();
        </script>
        """,
        height=0,
    )


def _render_html(markup: str) -> None:
    """Inyecta HTML puro sin sangrías ni líneas en blanco (evita bloques de código CommonMark en Streamlit)."""
    clean = "\n".join(line.strip() for line in markup.splitlines() if line.strip())
    st.markdown(clean, unsafe_allow_html=True)


def _inyectar_estilos_auth() -> None:
    _render_html(
        """
        <style>
            /* Contenedor editorial centrado verticalmente con margin:auto seguro (nunca recorta arriba si hay scroll) */
            section[data-testid="stMain"] [data-testid="stMainBlockContainer"] {
                max-width: 1400px !important;
                margin: 0 auto !important;
                min-height: 100dvh !important;
                display: flex !important;
                flex-direction: column !important;
                justify-content: flex-start !important;
                padding: clamp(0.75rem, 2vh, 1.85rem) clamp(1.5rem, 4.2vw, 3.5rem) clamp(0.9rem, 2.2vh, 2rem) !important;
                box-sizing: border-box !important;
            }
            section[data-testid="stMain"] [data-testid="stMainBlockContainer"] > * {
                margin-top: auto !important;
                margin-bottom: auto !important;
            }
            section[data-testid="stMain"] [data-testid="stMainBlockContainer"] > div[data-testid="stVerticalBlock"],
            section[data-testid="stMain"] [data-testid="stMainBlockContainer"] > div > div[data-testid="stVerticalBlock"] {
                flex: 0 0 auto !important;
                display: flex !important;
                flex-direction: column !important;
            }
            /* Pie institucional integrado con separación equilibrada bajo las tarjetas (visible sin scroll en 1440x900) */
            section[data-testid="stMain"] [data-testid="stVerticalBlock"] > :has(.st-key-sl_auth_footer_wrap),
            section[data-testid="stMain"] .st-key-sl_auth_footer_wrap {
                margin-top: clamp(0.75rem, 1.8vh, 1.65rem) !important;
                padding-top: 0 !important;
            }

            /* Fondo ambiental sobrio en obsidiana mate con cuadrícula arquitectónica neutra */
            section[data-testid="stMain"]::before {
                background-image:
                    radial-gradient(ellipse 58% 340px at 22% 8%, rgba(216, 163, 72, 0.048), transparent 72%),
                    radial-gradient(ellipse 42% 280px at 82% 22%, rgba(216, 163, 72, 0.028), transparent 70%) !important;
            }
            section[data-testid="stMain"]::after {
                content: "";
                position: fixed;
                inset: 0;
                pointer-events: none;
                z-index: 0;
                background-image:
                    linear-gradient(rgba(255, 255, 255, 0.022) 1px, transparent 1px),
                    linear-gradient(90deg, rgba(255, 255, 255, 0.022) 1px, transparent 1px);
                background-size: 52px 52px;
                mask-image: radial-gradient(ellipse 84% 74% at 50% 42%, #000 12%, transparent 86%);
            }

            /* ── Columna Izquierda: Identidad Institucional ────────────── */
            .sl-brand-row {
                display: flex;
                align-items: center;
                flex-wrap: wrap;
                gap: 14px 18px;
                margin-top: 6px;
                margin-bottom: 24px;
            }
            .sl-brand-lockup {
                display: inline-flex;
                align-items: center;
                gap: 14px;
            }
            .sl-brand-mark {
                width: 44px;
                height: 44px;
                border-radius: 7px;
                border: 1px solid rgba(216, 163, 72, 0.56);
                background:
                    linear-gradient(#9e7227, #9e7227) 10px 24px / 5px 9px no-repeat,
                    linear-gradient(#d8a348, #d8a348) 19px 17px / 5px 16px no-repeat,
                    linear-gradient(#f3d999, #f3d999) 28px 10px / 5px 23px no-repeat,
                    #121215;
                box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06);
                flex-shrink: 0;
            }
            .sl-brand-name {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 1.56rem;
                font-weight: 700;
                letter-spacing: -0.035em;
                line-height: 1.04;
                color: #f4f3ee;
            }
            .sl-brand-sub {
                font-family: 'IBM Plex Mono', monospace;
                font-size: 0.56rem;
                font-weight: 500;
                letter-spacing: 0.18em;
                color: #85858e;
                text-transform: uppercase;
                margin-top: 4px;
            }
            .sl-market-pill {
                display: inline-flex;
                align-items: center;
                gap: 7px;
                padding: 5px 11px;
                border-radius: 4px;
                background: #111115;
                border: 1px solid #26262d;
                box-shadow: none;
                font-family: 'IBM Plex Mono', monospace;
                font-size: 0.69rem;
                font-weight: 500;
                color: #a1a1aa;
                letter-spacing: 0.02em;
            }
            .sl-market-dot {
                width: 6px;
                height: 6px;
                border-radius: 50%;
                background: #d8a348;
                box-shadow: none;
                flex-shrink: 0;
            }

            .sl-hero-headline {
                font-family: 'Newsreader', Georgia, serif;
                font-size: clamp(2.35rem, 3.4vw, 3.25rem);
                font-weight: 500;
                line-height: 1.08;
                letter-spacing: -0.024em;
                color: #f4f3ee;
                margin: 0 0 18px 0;
            }
            .sl-hero-accent {
                display: block;
                font-style: italic;
                color: #e7bc6a;
            }
            .sl-hero-copy {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.98rem;
                font-weight: 400;
                line-height: 1.65;
                color: #a1a1aa;
                margin: 0 0 28px 0;
                max-width: 620px;
            }

            /* Cuadrícula 2x2 institucional con iconos dorados unificados */
            .sl-feat-grid {
                display: grid;
                grid-template-columns: repeat(2, minmax(0, 1fr));
                gap: 14px;
                margin-bottom: 22px;
            }
            @media (max-width: 640px) {
                .sl-feat-grid { grid-template-columns: 1fr; }
            }
            .sl-feat-card {
                background: #0f0f12;
                border: 1px solid #222227;
                border-radius: 7px;
                padding: 18px 20px;
                min-height: 112px;
                display: flex;
                flex-direction: column;
                justify-content: flex-start;
                position: relative;
                overflow: hidden;
                box-shadow: none;
                transition: border-color 180ms cubic-bezier(0.22, 1, 0.36, 1), transform 180ms cubic-bezier(0.22, 1, 0.36, 1), background 180ms ease;
            }
            .sl-feat-card:hover {
                border-color: rgba(216, 163, 72, 0.44);
                background: #131317;
                transform: translateY(-2px);
            }
            .sl-feat-head {
                display: flex;
                align-items: center;
                gap: 10px;
                margin-bottom: 8px;
            }
            .sl-feat-icon {
                width: 28px;
                height: 28px;
                border-radius: 5px;
                display: inline-flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;
            }
            .sl-feat-title {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.87rem;
                font-weight: 600;
                color: #f4f3ee;
                letter-spacing: -0.01em;
            }
            .sl-feat-desc {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.795rem;
                color: #a1a1aa;
                line-height: 1.54;
            }

            /* Barra horizontal de métricas de confianza (cinta continua institucional) */
            .sl-metrics-bar {
                display: grid;
                grid-template-columns: repeat(3, minmax(0, 1fr));
                gap: 0;
                padding: 16px 20px;
                border-radius: 7px;
                background: #0e0e11;
                border: 1px solid #222227;
                box-shadow: none;
            }
            .sl-metric-item {
                display: flex;
                flex-direction: column;
                gap: 3px;
                padding: 0 14px;
            }
            .sl-metric-item:first-child {
                padding-left: 2px;
            }
            .sl-metric-item + .sl-metric-item {
                border-left: 1px solid #222227;
            }
            .sl-metric-val {
                font-family: 'IBM Plex Mono', monospace;
                font-size: 1.18rem;
                font-weight: 600;
                color: #f4f3ee;
                letter-spacing: -0.03em;
            }
            .sl-metric-lbl {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.73rem;
                color: #85858e;
                line-height: 1.35;
            }

            /* ── Columna Derecha: Tarjeta Obsidiana & Oro de Acceso ── */
            .st-key-sl_auth_card {
                max-width: 472px !important;
                width: 100% !important;
                margin-left: auto !important;
                background: #0f0f12 !important;
                border: 1px solid #26262d !important;
                border-top: 2px solid #d8a348 !important;
                border-radius: 10px !important;
                padding: 24px 28px 14px 28px !important;
                min-height: 410px !important;
                box-shadow: 0 24px 56px rgba(0, 0, 0, 0.70) !important;
                position: relative !important;
                overflow: hidden !important;
            }
            .st-key-sl_auth_card::before {
                content: none !important;
            }
            .sl-card-title {
                font-family: 'Newsreader', Georgia, serif;
                font-size: 1.48rem;
                font-weight: 500;
                color: #f4f3ee;
                letter-spacing: -0.02em;
                margin-bottom: 4px;
            }
            .sl-card-sub {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.84rem;
                color: #a1a1aa;
                line-height: 1.48;
                margin-bottom: 18px;
            }

            /* Botón Google sobrio en carbón mate */
            .sl-google-btn {
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 10px;
                width: 100%;
                height: 44px;
                padding: 0 16px;
                border-radius: 6px;
                background: #16161b;
                color: #f4f3ee !important;
                text-decoration: none !important;
                font-family: 'IBM Plex Sans', sans-serif;
                font-weight: 500;
                font-size: 0.88rem;
                letter-spacing: -0.008em;
                border: 1px solid #2e2e36;
                box-shadow: none;
                transition: transform 160ms ease, background 160ms ease, border-color 160ms ease;
                margin-bottom: 12px;
            }
            .sl-google-btn:hover {
                transform: translateY(-1px);
                background: #1b1b21;
                border-color: rgba(216, 163, 72, 0.52);
            }
            .sl-google-btn:active {
                transform: translateY(0) scale(0.992);
            }
            .sl-auth-or {
                display: flex;
                align-items: center;
                gap: 12px;
                color: #71717a;
                font-family: 'IBM Plex Mono', monospace;
                font-size: 0.69rem;
                font-weight: 500;
                letter-spacing: 0.04em;
                text-transform: uppercase;
                margin: 12px 0 14px 0;
            }
            .sl-auth-or::before {
                content: "";
                flex: 1;
                height: 1px;
                background: #222227;
            }
            .sl-auth-or::after {
                content: "";
                flex: 1;
                height: 1px;
                background: #222227;
            }

            /* Selector segmentado sobrio en obsidiana */
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-list"] {
                background: #0a0a0d !important;
                border: 1px solid #222227 !important;
                border-radius: 6px !important;
                padding: 4px !important;
                gap: 4px !important;
                box-shadow: none !important;
                overflow: visible !important;
            }
            .st-key-sl_auth_card .stTabs button[aria-label*="Scroll tabs"] {
                display: none !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"] {
                flex: 1 1 0 !important;
                min-width: 0 !important;
                justify-content: center !important;
                border-radius: 4px !important;
                border: 1px solid transparent !important;
                outline: none !important;
                box-shadow: none !important;
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: clamp(0.74rem, 0.88vw, 0.81rem) !important;
                font-weight: 500 !important;
                letter-spacing: -0.008em !important;
                padding: 8px 4px !important;
                color: #85858e !important;
                white-space: nowrap !important;
                transition: color 120ms ease, background 140ms ease !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"] p {
                font-size: inherit !important;
                font-weight: inherit !important;
                margin: 0 !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"]:focus,
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"]:focus-visible {
                outline: none !important;
                box-shadow: none !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"][aria-selected="false"] {
                background: transparent !important;
                border-color: transparent !important;
                box-shadow: none !important;
                color: #85858e !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"][aria-selected="false"]:hover {
                color: #e4e3dd !important;
                background: rgba(255, 255, 255, 0.03) !important;
                border-color: transparent !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"][aria-selected="true"] {
                background: #19191f !important;
                border: 1px solid rgba(216, 163, 72, 0.40) !important;
                color: #f4f3ee !important;
                font-weight: 600 !important;
                box-shadow: none !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-highlight"],
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-border"] {
                display: none !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-panel"] {
                padding-top: 8px !important;
            }

            /* ── Campos de texto limpios y precisos ── */
            .st-key-sl_auth_card div[data-testid="stForm"] {
                background: transparent !important;
                border: none !important;
                padding: 2px 0 0 0 !important;
            }
            .st-key-sl_auth_card div[data-testid="stForm"] [data-testid="stVerticalBlock"] {
                gap: 0.72rem !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] {
                margin-bottom: 0 !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] label {
                margin-bottom: 4px !important;
                min-height: 0 !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] label p {
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: 0.79rem !important;
                font-weight: 500 !important;
                letter-spacing: -0.005em !important;
                color: #d4d4d8 !important;
                text-transform: none !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] {
                background: #0a0a0d !important;
                border: 1px solid #26262d !important;
                border-radius: 6px !important;
                min-height: 44px !important;
                height: 44px !important;
                padding: 0 4px !important;
                box-shadow: none !important;
                transition: border-color 180ms ease, background-color 180ms ease, box-shadow 180ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"]:hover {
                border-color: #3a3a44 !important;
                background: #0d0d11 !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"]:focus-within {
                border-color: rgba(216, 163, 72, 0.72) !important;
                background: #0c0c10 !important;
                box-shadow: 0 0 0 2px rgba(216, 163, 72, 0.16) !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="base-input"] {
                background: transparent !important;
                border: none !important;
                box-shadow: none !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] input {
                background: transparent !important;
                border: none !important;
                box-shadow: none !important;
                outline: none !important;
                height: 42px !important;
                padding: 0 12px !important;
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: 0.90rem !important;
                font-weight: 450 !important;
                color: #f4f3ee !important;
                caret-color: #d8a348 !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] input::placeholder {
                color: #52525b !important;
                font-weight: 400 !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] input:-webkit-autofill,
            .st-key-sl_auth_card div[data-testid="stTextInput"] input:-webkit-autofill:hover,
            .st-key-sl_auth_card div[data-testid="stTextInput"] input:-webkit-autofill:focus {
                -webkit-text-fill-color: #f4f3ee !important;
                -webkit-box-shadow: 0 0 0 1000px #0a0a0d inset !important;
                transition: background-color 9999s ease-in-out 0s !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] button {
                background: transparent !important;
                border: none !important;
                box-shadow: none !important;
                color: #71717a !important;
                padding: 0 10px !important;
                transition: color 160ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] button:hover {
                color: #e4e3dd !important;
                background: transparent !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] button svg {
                width: 17px !important;
                height: 17px !important;
                fill: currentColor !important;
            }
            .st-key-sl_auth_card div[data-testid="InputInstructions"] {
                display: none !important;
            }

            /* Checkbox refinado */
            .st-key-sl_auth_card div[data-testid="stCheckbox"] {
                margin: 2px 0 2px 0 !important;
            }
            .st-key-sl_auth_card div[data-testid="stCheckbox"] label {
                align-items: flex-start !important;
                gap: 10px !important;
            }
            .st-key-sl_auth_card div[data-testid="stCheckbox"] label p {
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: 0.78rem !important;
                color: #a1a1aa !important;
                text-transform: none !important;
                letter-spacing: 0 !important;
                line-height: 1.46 !important;
            }

            /* Nota explicativa sobria para Enlace directo */
            .sl-magic-note {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.80rem;
                line-height: 1.52;
                color: #a1a1aa;
                background: #141418;
                border: 1px solid #26262d;
                border-top: 2px solid #d8a348;
                border-radius: 6px;
                padding: 10px 13px;
                margin-bottom: 10px;
            }

            /* Botón primario sólido Marfil institucional (100% coherente con el portal) */
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] {
                margin-top: 4px !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button,
            .st-key-sl_auth_card button[kind="primary"],
            .st-key-sl_auth_card button[data-testid="stBaseButton-primary"],
            .st-key-sl_auth_card button[data-testid="stBaseButton-primaryFormSubmit"] {
                background: #f4f3ee !important;
                border: 1px solid #f4f3ee !important;
                color: #09090b !important;
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-weight: 600 !important;
                font-size: 0.90rem !important;
                letter-spacing: -0.01em !important;
                height: 44px !important;
                border-radius: 6px !important;
                box-shadow: none !important;
                transition: transform 160ms ease, background 160ms ease, border-color 160ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button p,
            .st-key-sl_auth_card button[kind="primary"] p {
                font-family: inherit !important;
                font-weight: inherit !important;
                font-size: inherit !important;
                color: #09090b !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button:hover,
            .st-key-sl_auth_card button[kind="primary"]:hover,
            .st-key-sl_auth_card button[data-testid="stBaseButton-primary"]:hover,
            .st-key-sl_auth_card button[data-testid="stBaseButton-primaryFormSubmit"]:hover {
                background: #e7bc6a !important;
                border-color: #e7bc6a !important;
                color: #09090b !important;
                box-shadow: none !important;
                transform: translateY(-1px) !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button:active,
            .st-key-sl_auth_card button[kind="primary"]:active {
                transform: translateY(0) scale(0.992) !important;
            }

            /* Expander ultraligero "¿Problemas para acceder?" */
            .st-key-sl_auth_card div[data-testid="stExpander"] {
                margin-top: 4px !important;
                background: transparent !important;
                border: none !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] details {
                background: #121216 !important;
                border: 1px solid #222227 !important;
                border-radius: 6px !important;
                transition: border-color 160ms ease, background 160ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] details:hover,
            .st-key-sl_auth_card div[data-testid="stExpander"] details[open] {
                background: #15151a !important;
                border-color: #32323a !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] summary,
            .st-key-sl_auth_card div[data-testid="stExpander"] summary:focus,
            .st-key-sl_auth_card div[data-testid="stExpander"] summary:focus-visible,
            .st-key-sl_auth_card div[data-testid="stExpander"] details[open] > summary {
                padding: 10px 14px !important;
                background: transparent !important;
                outline: none !important;
                box-shadow: none !important;
                color: #a1a1aa !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] summary:hover {
                background: rgba(255, 255, 255, 0.025) !important;
                color: #f4f3ee !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] details[open] > summary {
                color: #e4e3dd !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] summary p {
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: 0.80rem !important;
                font-weight: 500 !important;
                color: inherit !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] [data-testid="stExpanderDetails"] {
                padding: 2px 14px 12px 14px !important;
            }
            /* Botones secundarios dentro del expander o recuperación */
            .st-key-sl_auth_card div[data-testid="stButton"] button:not([kind="primary"]) {
                background: #15151a !important;
                border: 1px solid #2b2b32 !important;
                border-radius: 6px !important;
                height: 38px !important;
                color: #e4e3dd !important;
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: 0.78rem !important;
                font-weight: 500 !important;
                transition: background 160ms ease, border-color 160ms ease, color 160ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stButton"] button:not([kind="primary"]):hover {
                background: #1b1b21 !important;
                border-color: rgba(216, 163, 72, 0.52) !important;
                color: #f4f3ee !important;
            }

            /* Alertas integradas */
            .st-key-sl_auth_card div[data-testid="stAlert"] {
                border-radius: 6px !important;
                font-size: 0.82rem !important;
            }

            /* Sello discreto de privacidad al pie de la tarjeta */
            .sl-guest-divider {
                display: flex;
                align-items: center;
                gap: 10px;
                color: #71717a;
                font-family: 'IBM Plex Mono', monospace;
                font-size: 0.68rem;
                font-weight: 500;
                letter-spacing: 0.04em;
                text-transform: uppercase;
                margin: 10px 0 8px 0;
            }
            .sl-guest-divider::before {
                content: "";
                flex: 1;
                height: 1px;
                background: #222227;
            }
            .sl-guest-divider::after {
                content: "";
                flex: 1;
                height: 1px;
                background: #222227;
            }
            .st-key-sl_auth_card .st-key-sl_auth_guest_btn button {
                background: #121216 !important;
                border: 1px solid #2b2b32 !important;
                border-radius: 6px !important;
                height: 40px !important;
                color: #d4d4d8 !important;
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: 0.82rem !important;
                font-weight: 500 !important;
                transition: background 160ms ease, border-color 160ms ease, color 160ms ease !important;
            }
            .st-key-sl_auth_card .st-key-sl_auth_guest_btn button:hover {
                background: rgba(216, 163, 72, 0.08) !important;
                border-color: rgba(216, 163, 72, 0.50) !important;
                color: #f3d999 !important;
                box-shadow: none !important;
            }
            .st-key-sl_auth_card [data-testid="stMarkdownContainer"]:has(.sl-card-trust) {
                margin-bottom: 0 !important;
            }
            .sl-card-trust {
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 7px;
                margin-top: 10px;
                padding: 14px 0 0 0;
                border-top: 1px solid #222227;
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.72rem;
                line-height: 1.25;
                color: #71717a;
            }

            /* Pie institucional simétrico */
            .sl-auth-footer {
                margin-top: 0;
                padding: 0.85rem 0 0.25rem 0;
                border-top: 1px solid #222227;
                display: flex;
                justify-content: space-between;
                align-items: center;
                flex-wrap: wrap;
                gap: 8px 20px;
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.72rem;
                color: #71717a;
            }

            /* Cabecera de marca compacta exclusiva para móvil (oculta en escritorio) */
            .sl-mobile-brand-bar {
                display: none;
            }
            .sl-mobile-brand-mark {
                width: 32px;
                height: 32px;
                border-radius: 5px;
                border: 1px solid rgba(216, 163, 72, 0.56);
                background:
                    linear-gradient(#9e7227, #9e7227) 7px 17px / 4px 7px no-repeat,
                    linear-gradient(#d8a348, #d8a348) 14px 12px / 4px 12px no-repeat,
                    linear-gradient(#f3d999, #f3d999) 21px 7px / 4px 17px no-repeat,
                    #121215;
                box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06);
                flex-shrink: 0;
            }
            .sl-mobile-brand-name {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 1.16rem;
                font-weight: 700;
                letter-spacing: -0.035em;
                line-height: 1.05;
                color: #f4f3ee;
            }
            .sl-mobile-brand-sub {
                font-family: 'IBM Plex Mono', monospace;
                font-size: 0.48rem;
                font-weight: 500;
                letter-spacing: 0.16em;
                color: #85858e;
                text-transform: uppercase;
                margin-top: 2px;
            }

            /* Ajustes exclusivamente móviles (<= 768px): 0 impacto en escritorio */
            @media (max-width: 768px) {
                section[data-testid="stMain"] [data-testid="stMainBlockContainer"] {
                    min-height: auto !important;
                    justify-content: flex-start !important;
                    padding: 0.9rem 0.9rem 1.25rem !important;
                }
                section[data-testid="stMain"] [data-testid="stMainBlockContainer"] > * {
                    margin-top: 0 !important;
                    margin-bottom: 0 !important;
                }
                /* Invierte solo el contenedor principal para mostrar el acceso primero en móvil */
                section[data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.st-key-sl_auth_card) {
                    display: flex !important;
                    flex-direction: column-reverse !important;
                    flex-wrap: nowrap !important;
                    gap: 2.35rem !important;
                    width: 100% !important;
                }
                section[data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.st-key-sl_auth_card) > [data-testid="stColumn"] {
                    width: 100% !important;
                    max-width: 100% !important;
                    min-width: 0 !important;
                    flex: none !important;
                    height: auto !important;
                }
                /* Bloque informativo separado visualmente como sección independiente debajo del acceso */
                section[data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.st-key-sl_auth_card) > [data-testid="stColumn"]:nth-child(1) {
                    padding-top: 2rem !important;
                    border-top: 1px solid rgba(148, 163, 184, 0.16) !important;
                }
                section[data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.st-key-sl_auth_card) > [data-testid="stColumn"]:nth-child(2) {
                    display: none !important;
                }
                .sl-mobile-brand-bar {
                    display: flex !important;
                    align-items: center;
                    justify-content: space-between;
                    gap: 10px;
                    padding-bottom: 13px;
                    margin-bottom: 13px;
                    border-bottom: 1px solid rgba(148, 163, 184, 0.12);
                }
                .sl-mobile-brand-bar .sl-brand-lockup {
                    gap: 10px;
                }
                .sl-mobile-brand-bar .sl-market-pill {
                    padding: 4px 9px;
                    font-size: 0.65rem;
                    gap: 5px;
                    white-space: nowrap;
                }
                .st-key-sl_auth_card {
                    max-width: 100% !important;
                    margin-left: 0 !important;
                    margin-right: 0 !important;
                    padding: 18px 18px 14px 18px !important;
                    border-radius: 18px !important;
                    min-height: 0 !important;
                }
                .sl-card-title {
                    font-size: 1.20rem;
                }
                .sl-card-sub {
                    font-size: 0.80rem;
                    margin-bottom: 14px;
                }
                .st-key-sl_auth_card .stTabs [data-baseweb="tab"] {
                    font-size: 0.72rem !important;
                    padding: 7px 3px !important;
                }
                /* En móvil, el bloque informativo queda debajo sin repetir el logotipo */
                .sl-brand-row {
                    display: none !important;
                }
                .sl-hero-headline {
                    font-size: 1.65rem !important;
                    margin-bottom: 12px !important;
                }
                .sl-hero-headline::before {
                    content: "QUÉ OFRECE STOCKLAB";
                    display: block;
                    font-family: 'IBM Plex Mono', monospace;
                    font-size: 0.66rem;
                    font-weight: 600;
                    letter-spacing: 0.18em;
                    color: #d8a348;
                    margin-bottom: 10px;
                }
                .sl-hero-copy {
                    font-size: 0.88rem !important;
                    margin-bottom: 16px !important;
                }
                .sl-feat-grid {
                    grid-template-columns: 1fr !important;
                    gap: 11px !important;
                    margin-bottom: 16px !important;
                }
                .sl-feat-card {
                    padding: 14px 16px !important;
                    min-height: 0 !important;
                }
                .sl-metrics-bar {
                    padding: 12px 8px !important;
                }
                .sl-metric-item {
                    padding: 0 5px !important;
                }
                .sl-metric-val {
                    font-size: 1.00rem !important;
                }
                .sl-metric-lbl {
                    font-size: 0.63rem !important;
                    word-break: normal !important;
                    overflow-wrap: normal !important;
                }
                .sl-auth-footer {
                    flex-direction: column;
                    align-items: flex-start;
                    gap: 6px;
                    font-size: 0.69rem;
                }
            }
        </style>
        """
    )


def _render_panel_marca() -> None:
    _render_html(
        """
        <div class="sl-brand-row">
            <div class="sl-brand-lockup">
                <div class="sl-brand-mark"></div>
                <div>
                    <div class="sl-brand-name">StockLab</div>
                    <div class="sl-brand-sub">TERMINAL DE INVERSIÓN</div>
                </div>
            </div>
            <div class="sl-market-pill">
                <span class="sl-market-dot"></span>
                <span>Bolsa Española · IBEX 35</span>
            </div>
        </div>
        <div class="sl-hero-headline">
            Tu inversión en bolsa,
            <span class="sl-hero-accent">con claridad y control.</span>
        </div>
        <p class="sl-hero-copy">
            Gestiona tu cartera real o practica sin riesgo en modo simulado, analiza la bolsa española y recibe avisos por correo en tus precios objetivo.
        </p>
        <div class="sl-feat-grid">
            <div class="sl-feat-card">
                <div class="sl-feat-head">
                    <span class="sl-feat-icon" style="background:rgba(216,163,72,0.09);border:1px solid rgba(216,163,72,0.30);color:#e7bc6a;">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2"/></svg>
                    </span>
                    <span class="sl-feat-title">Cartera Real y Simulada</span>
                </div>
                <div class="sl-feat-desc">
                    Controla tus ganancias, dividendos, comisiones y dinero disponible, o prueba estrategias sin riesgo en modo simulado.
                </div>
            </div>
            <div class="sl-feat-card">
                <div class="sl-feat-head">
                    <span class="sl-feat-icon" style="background:rgba(216,163,72,0.09);border:1px solid rgba(216,163,72,0.30);color:#e7bc6a;">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/></svg>
                    </span>
                    <span class="sl-feat-title">Lista de Seguimiento</span>
                </div>
                <div class="sl-feat-desc">
                    Guarda las empresas que te interesan, marca el precio al que quieres entrar o salir y ve cuánto falta en tiempo real.
                </div>
            </div>
            <div class="sl-feat-card">
                <div class="sl-feat-head">
                    <span class="sl-feat-icon" style="background:rgba(216,163,72,0.09);border:1px solid rgba(216,163,72,0.30);color:#e7bc6a;">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
                    </span>
                    <span class="sl-feat-title">Alertas por Correo</span>
                </div>
                <div class="sl-feat-desc">
                    Recibe un aviso automático en tu correo cuando una acción alcance tu precio o tenga una subida o caída fuerte.
                </div>
            </div>
            <div class="sl-feat-card">
                <div class="sl-feat-head">
                    <span class="sl-feat-icon" style="background:rgba(216,163,72,0.09);border:1px solid rgba(216,163,72,0.30);color:#e7bc6a;">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
                    </span>
                    <span class="sl-feat-title">Ranking y Asistente IA</span>
                </div>
                <div class="sl-feat-desc">
                    Compara de un vistazo la salud financiera de 116 empresas españolas y resuelve cualquier duda con un asistente IA.
                </div>
            </div>
        </div>
        <div class="sl-metrics-bar">
            <div class="sl-metric-item">
                <span class="sl-metric-val">116</span>
                <span class="sl-metric-lbl">IBEX 35 y Bolsa Española</span>
            </div>
            <div class="sl-metric-item">
                <span class="sl-metric-val">24/7</span>
                <span class="sl-metric-lbl">Seguimiento automático</span>
            </div>
            <div class="sl-metric-item">
                <span class="sl-metric-val">100%</span>
                <span class="sl-metric-lbl">Espacio privado por cuenta</span>
            </div>
        </div>
        """
    )


def _render_recovery_card(recovery_token: str) -> None:
    st.markdown(
        '<div class="sl-card-title">Establecer nueva contraseña</div>'
        '<div class="sl-card-sub">Define una nueva contraseña segura para recuperar el acceso a tu cuenta.</div>',
        unsafe_allow_html=True,
    )
    with st.form("sl_form_new_password"):
        p1 = st.text_input("Nueva contraseña (mín. 8 caracteres)", type="password", placeholder="Mínimo 8 caracteres", key="rec_new_p1")
        p2 = st.text_input("Repetir nueva contraseña", type="password", placeholder="Repite tu nueva contraseña", key="rec_new_p2")
        sub = st.form_submit_button("Guardar nueva contraseña", type="primary", use_container_width=True)

    if sub:
        if p1 != p2:
            st.error("Las contraseñas no coinciden.")
        else:
            ok, msg = update_password_with_token(recovery_token, p1)
            if ok:
                st.session_state.pop("_sl_recovery_token", None)
                st.session_state["_auth_flash_success"] = msg
                st.rerun()
            else:
                st.error(msg)

    if st.button("Volver al inicio de sesión", key="rec_cancel_btn", use_container_width=True):
        st.session_state.pop("_sl_recovery_token", None)
        st.rerun()


def show_auth_gate() -> None:
    """Renderiza la portada y puerta de acceso obligatoria antes de cargar el terminal StockLab."""
    _procesar_callback_oauth()
    from services.auth_service import sync_auth_cookie
    sync_auth_cookie()
    _inyectar_estilos_auth()

    st.session_state.pop("_sl_last_view_sig", None)
    if not st.session_state.get("_sl_auth_scrolled_top"):
        st.session_state["_sl_auth_scrolled_top"] = True
        import time as _sl_time
        _nonce = _sl_time.time_ns()
        st.html(
            f"""
            <script>
            /* sl-auth-top-{_nonce} */
            (function() {{
                function resetTop() {{
                    try {{ window.scrollTo({{ top: 0, left: 0, behavior: 'instant' }}); }} catch (e) {{ window.scrollTo(0, 0); }}
                    if (document.documentElement) document.documentElement.scrollTop = 0;
                    if (document.body) document.body.scrollTop = 0;
                    var sels = ['section[data-testid="stMain"]', 'div[data-testid="stAppViewContainer"]', 'div[data-testid="stApp"]'];
                    for (var i = 0; i < sels.length; i++) {{
                        var el = document.querySelector(sels[i]);
                        if (el && el.scrollTop > 0) {{
                            try {{ el.scrollTo({{ top: 0, left: 0, behavior: 'instant' }}); }} catch (e) {{ el.scrollTop = 0; }}
                        }}
                    }}
                }}
                resetTop();
                requestAnimationFrame(resetTop);
                setTimeout(resetTop, 100);
            }})();
            </script>
            """,
            unsafe_allow_javascript=True,
        )

    # Alineación superior fija: la columna izquierda nunca salta al desplegar Crear cuenta / Enlace directo
    col_left, _, col_right = st.columns([1.22, 0.10, 0.88], vertical_alignment="top")

    with col_left:
        _render_panel_marca()

    with col_right:
        with st.container(key="sl_auth_card"):
            flash_ok = st.session_state.pop("_auth_flash_success", None)
            if flash_ok:
                st.success(flash_ok)
            flash_err = st.session_state.pop("_auth_flash_error", None)
            if flash_err:
                st.error(flash_err)

            rec_tok = st.session_state.get("_sl_recovery_token")
            if rec_tok:
                _render_recovery_card(rec_tok)
            else:
                st.markdown(
                    '<div class="sl-mobile-brand-bar">'
                    '<div class="sl-brand-lockup">'
                    '<div class="sl-mobile-brand-mark"></div>'
                    '<div>'
                    '<div class="sl-mobile-brand-name">StockLab</div>'
                    '<div class="sl-mobile-brand-sub">TERMINAL DE INVERSIÓN</div>'
                    '</div>'
                    '</div>'
                    '<div class="sl-market-pill"><span class="sl-market-dot"></span><span>BME · IBEX 35</span></div>'
                    '</div>'
                    '<div class="sl-card-title">Accede a StockLab</div>'
                    '<div class="sl-card-sub">Entra con Google o con tu correo electrónico.</div>',
                    unsafe_allow_html=True,
                )

                google_url = get_google_oauth_url()
                if google_url:
                    _render_html(
                        f"""
                        <a class="sl-google-btn" href="{_html.escape(google_url)}" target="_blank" rel="noopener noreferrer">
                            <svg width="18" height="18" viewBox="0 0 24 24">
                                <path fill="#4285F4" d="M23.49 12.27c0-.79-.07-1.54-.2-2.27H12v4.3h6.45a5.52 5.52 0 0 1-2.39 3.62v3.01h3.87c2.26-2.08 3.56-5.15 3.56-8.66z"/>
                                <path fill="#34A853" d="M12 24c3.24 0 5.96-1.07 7.95-2.91l-3.87-3.01c-1.07.72-2.45 1.15-4.08 1.15-3.14 0-5.8-2.12-6.75-4.97H1.25v3.1A12 12 0 0 0 12 24z"/>
                                <path fill="#FBBC05" d="M5.25 14.26A7.21 7.21 0 0 1 4.88 12c0-.79.14-1.56.37-2.26v-3.1H1.25A12 12 0 0 0 0 12c0 1.94.46 3.77 1.25 5.36l4-3.1z"/>
                                <path fill="#EA4335" d="M12 4.77c1.76 0 3.34.61 4.59 1.8l3.44-3.44C17.95 1.19 15.23 0 12 0A12 12 0 0 0 1.25 6.64l4 3.1c.95-2.85 3.61-4.97 6.75-4.97z"/>
                            </svg>
                            Continuar con Google
                        </a>
                        <div class="sl-auth-or">o con tu correo</div>
                        """
                    )

                tab_login, tab_signup, tab_magic = st.tabs(["Iniciar sesión", "Crear cuenta", "Enlace directo"])

                with tab_login:
                    with st.form("sl_form_login", clear_on_submit=False):
                        email_in = st.text_input("Correo electrónico", placeholder="nombre@correo.com", key="auth_login_email")
                        pwd_in = st.text_input("Contraseña", type="password", placeholder="Introduce tu contraseña", key="auth_login_pwd")
                        submit_login = st.form_submit_button("Entrar en StockLab", type="primary", use_container_width=True)

                    if submit_login:
                        with st.spinner("Verificando credenciales..."):
                            ok, msg = sign_in_email(email_in, pwd_in)
                        if ok:
                            st.rerun()
                        else:
                            st.error(msg)

                    _help_open = bool(st.session_state.get("_auth_help_open", False))
                    with st.expander("¿Problemas para acceder?", expanded=_help_open):
                        email_help = st.text_input("Correo de tu cuenta", placeholder="nombre@correo.com", key="auth_help_email")
                        c_h1, c_h2 = st.columns(2)
                        help_res = None
                        with c_h1:
                            if st.button("Restablecer clave", key="auth_rec_btn", use_container_width=True):
                                st.session_state["_auth_help_open"] = True
                                help_res = send_password_reset(email_help)
                        with c_h2:
                            if st.button("Reenviar confirmación", key="auth_resend_btn", use_container_width=True):
                                st.session_state["_auth_help_open"] = True
                                help_res = resend_confirmation_email(email_help)
                        if help_res is not None:
                            st.session_state["_auth_help_feedback"] = help_res
                            st.rerun()
                        _fb = st.session_state.pop("_auth_help_feedback", None)
                        if _fb is not None:
                            ok_fb, msg_fb = _fb
                            if ok_fb:
                                st.success(msg_fb)
                            else:
                                st.error(msg_fb)

                with tab_signup:
                    with st.form("sl_form_signup", clear_on_submit=False):
                        name_up = st.text_input("Nombre", placeholder="Tu nombre", key="auth_up_name")
                        email_up = st.text_input("Correo electrónico", placeholder="nombre@correo.com", key="auth_up_email")
                        pwd_up1 = st.text_input("Contraseña (mín. 8 caracteres)", type="password", placeholder="Mínimo 8 caracteres", key="auth_up_pwd1")
                        pwd_up2 = st.text_input("Repetir contraseña", type="password", placeholder="Repite tu contraseña", key="auth_up_pwd2")
                        acepta_aviso = st.checkbox(
                            "Entiendo que StockLab es una herramienta informativa y no ofrece asesoramiento financiero.",
                            value=False,
                            key="auth_up_legal",
                        )
                        submit_up = st.form_submit_button("Crear cuenta privada", type="primary", use_container_width=True)

                    if submit_up:
                        if not acepta_aviso:
                            st.warning("Debes aceptar el aviso informativo para crear tu cuenta.")
                        elif pwd_up1 != pwd_up2:
                            st.error("Las contraseñas no coinciden.")
                        else:
                            with st.spinner("Creando tu cuenta privada..."):
                                ok_u, msg_u, req_conf = sign_up_email(email_up, pwd_up1, name_up)
                            if ok_u and not req_conf:
                                st.rerun()
                            elif ok_u:
                                st.success(msg_u)
                            else:
                                st.error(msg_u)

                with tab_magic:
                    _render_html(
                        """
                        <div class="sl-magic-note">
                            Te enviaremos un enlace personal a tu correo para entrar en un clic, sin necesidad de contraseña.
                        </div>
                        """
                    )
                    with st.form("sl_form_magic", clear_on_submit=False):
                        email_mag = st.text_input("Correo electrónico", placeholder="nombre@correo.com", key="auth_magic_email")
                        submit_mag = st.form_submit_button("Enviar enlace de acceso", type="primary", use_container_width=True)

                    if submit_mag:
                        with st.spinner("Enviando enlace de acceso..."):
                            ok_m, msg_m = send_magic_link(email_mag)
                        if ok_m:
                            st.success(msg_m)
                        else:
                            st.error(msg_m)

                _render_html('<div class="sl-guest-divider">o explora sin registro</div>')
                if st.button(
                    "Continuar como invitado",
                    key="sl_auth_guest_btn",
                    use_container_width=True,
                ):
                    enter_guest_mode()
                    st.rerun()

                _render_html(
                    """
                    <div class="sl-card-trust">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                        <span>Acceso cifrado · Tus datos y carteras son privados</span>
                    </div>
                    """
                )

    with st.container(key="sl_auth_footer_wrap"):
        _render_html(
            """
            <div class="sl-auth-footer">
                <span>StockLab · Plataforma independiente de análisis y seguimiento bursátil · <a href="/" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Portal y Guías</a> · <a href="/privacidad.html" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Privacidad</a> · <a href="/condiciones.html" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Condiciones</a></span>
                <span>Contenido estrictamente informativo; no constituye asesoramiento financiero ni recomendación de inversión.</span>
            </div>
            """
        )
