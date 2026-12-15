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

            /* Fondo ambiental profundo con halos suaves y cuadrícula fintech ultradelicada */
            section[data-testid="stMain"]::before {
                background-image:
                    radial-gradient(ellipse 56% 480px at 16% 14%, rgba(56, 189, 248, 0.115), transparent 72%),
                    radial-gradient(ellipse 46% 460px at 82% 28%, rgba(99, 102, 241, 0.105), transparent 70%),
                    radial-gradient(ellipse 40% 300px at 50% 96%, rgba(14, 165, 233, 0.055), transparent 70%) !important;
            }
            section[data-testid="stMain"]::after {
                content: "";
                position: fixed;
                inset: 0;
                pointer-events: none;
                z-index: 0;
                background-image:
                    linear-gradient(rgba(148, 163, 184, 0.028) 1px, transparent 1px),
                    linear-gradient(90deg, rgba(148, 163, 184, 0.028) 1px, transparent 1px);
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
                border-radius: 13px;
                border: 1px solid rgba(125, 211, 252, 0.42);
                background:
                    linear-gradient(#7dd3fc, #38bdf8) 10px 24px / 5px 9px no-repeat,
                    linear-gradient(#a5f3fc, #38bdf8) 19px 17px / 5px 16px no-repeat,
                    linear-gradient(#e0f7ff, #67e8f9) 28px 10px / 5px 23px no-repeat,
                    linear-gradient(145deg, #173449, #0c1a2c);
                box-shadow:
                    0 0 28px -6px rgba(56, 189, 248, 0.50),
                    inset 0 1px 0 rgba(255, 255, 255, 0.22);
                flex-shrink: 0;
            }
            .sl-brand-name {
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
                font-size: 1.68rem;
                font-weight: 800;
                letter-spacing: -0.045em;
                line-height: 1.04;
                background: linear-gradient(180deg, #ffffff 25%, #d6e4f5 100%);
                -webkit-background-clip: text;
                -webkit-text-fill-color: transparent;
                background-clip: text;
            }
            .sl-brand-sub {
                font-family: 'Inter', sans-serif;
                font-size: 0.60rem;
                font-weight: 650;
                letter-spacing: 0.20em;
                color: #7c92b0;
                text-transform: uppercase;
                margin-top: 4px;
            }
            .sl-market-pill {
                display: inline-flex;
                align-items: center;
                gap: 7px;
                padding: 5px 12px;
                border-radius: 999px;
                background: rgba(15, 23, 42, 0.55);
                border: 1px solid rgba(148, 163, 184, 0.16);
                box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.05);
                font-family: 'Inter', sans-serif;
                font-size: 0.71rem;
                font-weight: 500;
                color: #a9bbd4;
                letter-spacing: -0.005em;
            }
            .sl-market-dot {
                width: 6px;
                height: 6px;
                border-radius: 50%;
                background: #34d399;
                box-shadow: 0 0 8px rgba(52, 211, 153, 0.80);
                flex-shrink: 0;
            }

            .sl-hero-headline {
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
                font-size: clamp(2.25rem, 3.25vw, 3.18rem);
                font-weight: 800;
                line-height: 1.09;
                letter-spacing: -0.042em;
                color: #f8fafc;
                margin: 0 0 18px 0;
            }
            .sl-hero-accent {
                display: block;
                background: linear-gradient(96deg, #bae6fd 0%, #38bdf8 46%, #818cf8 100%);
                -webkit-background-clip: text;
                -webkit-text-fill-color: transparent;
                background-clip: text;
            }
            .sl-hero-copy {
                font-family: 'Inter', sans-serif;
                font-size: 1.00rem;
                font-weight: 400;
                line-height: 1.65;
                color: #9cb0c9;
                margin: 0 0 28px 0;
                max-width: 640px;
            }

            /* Cuadrícula 2x2 refinada con iconos SVG sutiles */
            .sl-feat-grid {
                display: grid;
                grid-template-columns: repeat(2, minmax(0, 1fr));
                gap: 15px;
                margin-bottom: 24px;
            }
            @media (max-width: 640px) {
                .sl-feat-grid { grid-template-columns: 1fr; }
            }
            .sl-feat-card {
                background: linear-gradient(160deg, rgba(19, 30, 49, 0.64) 0%, rgba(10, 16, 28, 0.86) 100%);
                border: 1px solid rgba(148, 163, 184, 0.11);
                border-radius: 15px;
                padding: 18px 20px;
                min-height: 112px;
                display: flex;
                flex-direction: column;
                justify-content: flex-start;
                position: relative;
                overflow: hidden;
                box-shadow: 0 6px 20px -10px rgba(0, 0, 0, 0.50), inset 0 1px 0 rgba(255, 255, 255, 0.055);
                transition: border-color 220ms cubic-bezier(0.22, 1, 0.36, 1), transform 220ms cubic-bezier(0.22, 1, 0.36, 1), background 220ms ease, box-shadow 220ms ease;
            }
            .sl-feat-card:hover {
                border-color: rgba(56, 189, 248, 0.28);
                background: linear-gradient(160deg, rgba(23, 36, 58, 0.78) 0%, rgba(12, 19, 33, 0.92) 100%);
                box-shadow: 0 12px 28px -12px rgba(0, 0, 0, 0.58), 0 0 24px -14px rgba(56, 189, 248, 0.30), inset 0 1px 0 rgba(255, 255, 255, 0.09);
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
                border-radius: 8px;
                display: inline-flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;
            }
            .sl-feat-title {
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
                font-size: 0.87rem;
                font-weight: 700;
                color: #f1f5f9;
                letter-spacing: -0.015em;
            }
            .sl-feat-desc {
                font-family: 'Inter', sans-serif;
                font-size: 0.795rem;
                color: #93a7c2;
                line-height: 1.54;
            }

            /* Barra horizontal de métricas de confianza (cápsula sutil con divisores) */
            .sl-metrics-bar {
                display: grid;
                grid-template-columns: repeat(3, minmax(0, 1fr));
                gap: 0;
                padding: 16px 20px;
                border-radius: 15px;
                background: linear-gradient(180deg, rgba(15, 23, 42, 0.52) 0%, rgba(10, 16, 28, 0.72) 100%);
                border: 1px solid rgba(148, 163, 184, 0.11);
                box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.045);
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
                border-left: 1px solid rgba(148, 163, 184, 0.11);
            }
            .sl-metric-val {
                font-family: 'JetBrains Mono', monospace;
                font-size: 1.18rem;
                font-weight: 700;
                color: #f1f5f9;
                letter-spacing: -0.03em;
            }
            .sl-metric-lbl {
                font-family: 'Inter', sans-serif;
                font-size: 0.73rem;
                color: #7d92ae;
                line-height: 1.35;
            }

            /* ── Columna Derecha: Tarjeta Glassmorphic Premium de Acceso ── */
            .st-key-sl_auth_card {
                max-width: 472px !important;
                width: 100% !important;
                margin-left: auto !important;
                background:
                    radial-gradient(ellipse 82% 130px at 50% -12%, rgba(56, 189, 248, 0.10), transparent 72%),
                    linear-gradient(168deg, rgba(19, 29, 48, 0.88) 0%, rgba(10, 15, 27, 0.96) 100%) !important;
                backdrop-filter: blur(20px) !important;
                -webkit-backdrop-filter: blur(20px) !important;
                border: 1px solid rgba(148, 163, 184, 0.16) !important;
                border-radius: 22px !important;
                padding: 24px 28px 14px 28px !important;
                min-height: 410px !important;
                box-shadow:
                    0 28px 64px -18px rgba(0, 0, 0, 0.72),
                    0 0 42px -18px rgba(56, 189, 248, 0.22),
                    inset 0 1px 0 rgba(255, 255, 255, 0.09) !important;
                position: relative !important;
                overflow: hidden !important;
            }
            .st-key-sl_auth_card::before {
                content: "";
                position: absolute;
                top: 0;
                left: 14%;
                right: 14%;
                height: 1px;
                background: linear-gradient(90deg, transparent, rgba(125, 211, 252, 0.75), rgba(129, 140, 248, 0.55), transparent);
                pointer-events: none;
            }
            .sl-card-title {
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
                font-size: 1.32rem;
                font-weight: 750;
                color: #f8fafc;
                letter-spacing: -0.03em;
                margin-bottom: 4px;
            }
            .sl-card-sub {
                font-family: 'Inter', sans-serif;
                font-size: 0.84rem;
                color: #93a7c2;
                line-height: 1.48;
                margin-bottom: 18px;
            }

            /* Botón Google satinado (suave, táctil y ligero) */
            .sl-google-btn {
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 10px;
                width: 100%;
                height: 45px;
                padding: 0 16px;
                border-radius: 12px;
                background: linear-gradient(180deg, rgba(255, 255, 255, 0.085) 0%, rgba(255, 255, 255, 0.045) 100%);
                color: #f8fafc !important;
                text-decoration: none !important;
                font-family: 'Inter', sans-serif;
                font-weight: 550;
                font-size: 0.88rem;
                letter-spacing: -0.01em;
                border: 1px solid rgba(255, 255, 255, 0.14);
                box-shadow:
                    0 2px 10px rgba(0, 0, 0, 0.24),
                    inset 0 1px 0 rgba(255, 255, 255, 0.11);
                transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 180ms ease, background 180ms ease, border-color 180ms ease;
                margin-bottom: 12px;
            }
            .sl-google-btn:hover {
                transform: translateY(-1px);
                background: linear-gradient(180deg, rgba(255, 255, 255, 0.13) 0%, rgba(255, 255, 255, 0.075) 100%);
                border-color: rgba(125, 211, 252, 0.42);
                box-shadow:
                    0 8px 22px -6px rgba(0, 0, 0, 0.42),
                    0 0 20px -8px rgba(56, 189, 248, 0.35),
                    inset 0 1px 0 rgba(255, 255, 255, 0.16);
            }
            .sl-google-btn:active {
                transform: translateY(0) scale(0.992);
            }
            .sl-auth-or {
                display: flex;
                align-items: center;
                gap: 12px;
                color: #7084a1;
                font-family: 'Inter', sans-serif;
                font-size: 0.72rem;
                font-weight: 500;
                letter-spacing: 0.02em;
                margin: 12px 0 14px 0;
            }
            .sl-auth-or::before {
                content: "";
                flex: 1;
                height: 1px;
                background: linear-gradient(90deg, rgba(148, 163, 184, 0.05), rgba(148, 163, 184, 0.24));
            }
            .sl-auth-or::after {
                content: "";
                flex: 1;
                height: 1px;
                background: linear-gradient(90deg, rgba(148, 163, 184, 0.24), rgba(148, 163, 184, 0.05));
            }

            /* Selector segmentado tipo cápsula (suave, limpio, sin bordes residuales al cambiar) */
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-list"] {
                background: rgba(6, 10, 19, 0.72) !important;
                border: 1px solid rgba(148, 163, 184, 0.11) !important;
                border-radius: 12px !important;
                padding: 4px !important;
                gap: 4px !important;
                box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.40) !important;
                overflow: visible !important;
            }
            .st-key-sl_auth_card .stTabs button[aria-label*="Scroll tabs"] {
                display: none !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"] {
                flex: 1 1 0 !important;
                min-width: 0 !important;
                justify-content: center !important;
                border-radius: 9px !important;
                border: 1px solid transparent !important;
                outline: none !important;
                box-shadow: none !important;
                font-family: 'Inter', sans-serif !important;
                font-size: clamp(0.74rem, 0.88vw, 0.81rem) !important;
                font-weight: 550 !important;
                letter-spacing: -0.01em !important;
                padding: 8px 4px !important;
                color: #879ab6 !important;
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
                color: #879ab6 !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"][aria-selected="false"]:hover {
                color: #e2e8f0 !important;
                background: rgba(255, 255, 255, 0.04) !important;
                border-color: transparent !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab"][aria-selected="true"] {
                background: linear-gradient(180deg, rgba(32, 48, 76, 0.94) 0%, rgba(21, 33, 54, 0.96) 100%) !important;
                border: 1px solid rgba(148, 163, 184, 0.24) !important;
                color: #f8fafc !important;
                font-weight: 600 !important;
                box-shadow:
                    0 3px 10px -2px rgba(0, 0, 0, 0.42),
                    inset 0 1px 0 rgba(255, 255, 255, 0.13) !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-highlight"],
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-border"] {
                display: none !important;
            }
            .st-key-sl_auth_card .stTabs [data-baseweb="tab-panel"] {
                padding-top: 8px !important;
            }

            /* ── Campos de texto ultraligeros y unificados (BaseWeb sin costuras) ── */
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
                font-family: 'Inter', sans-serif !important;
                font-size: 0.79rem !important;
                font-weight: 500 !important;
                letter-spacing: -0.005em !important;
                color: #cbd5e1 !important;
                text-transform: none !important;
            }
            /* Contenedor exterior único (envuelve input + icono ojo sin bordes dobles) */
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] {
                background: rgba(7, 12, 22, 0.74) !important;
                border: 1px solid rgba(148, 163, 184, 0.17) !important;
                border-radius: 12px !important;
                min-height: 44px !important;
                height: 44px !important;
                padding: 0 4px !important;
                box-shadow:
                    inset 0 1px 2px rgba(0, 0, 0, 0.34),
                    0 1px 0 rgba(255, 255, 255, 0.03) !important;
                transition: border-color 200ms cubic-bezier(0.22, 1, 0.36, 1), background-color 200ms ease, box-shadow 200ms cubic-bezier(0.22, 1, 0.36, 1) !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"]:hover {
                border-color: rgba(148, 163, 184, 0.32) !important;
                background: rgba(10, 17, 30, 0.86) !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"]:focus-within {
                border-color: rgba(56, 189, 248, 0.68) !important;
                background: rgba(9, 15, 28, 0.96) !important;
                box-shadow:
                    0 0 0 3.5px rgba(56, 189, 248, 0.13),
                    0 6px 18px -6px rgba(56, 189, 248, 0.24),
                    inset 0 1px 2px rgba(0, 0, 0, 0.25) !important;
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
                font-family: 'Inter', sans-serif !important;
                font-size: 0.90rem !important;
                font-weight: 450 !important;
                color: #f8fafc !important;
                caret-color: #38bdf8 !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] input::placeholder {
                color: #556985 !important;
                font-weight: 400 !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] input:-webkit-autofill,
            .st-key-sl_auth_card div[data-testid="stTextInput"] input:-webkit-autofill:hover,
            .st-key-sl_auth_card div[data-testid="stTextInput"] input:-webkit-autofill:focus {
                -webkit-text-fill-color: #f8fafc !important;
                -webkit-box-shadow: 0 0 0 1000px #0a1120 inset !important;
                transition: background-color 9999s ease-in-out 0s !important;
            }
            /* Icono ojo de contraseña integrado suavemente sin caja separada */
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] button {
                background: transparent !important;
                border: none !important;
                box-shadow: none !important;
                color: #6b7f9d !important;
                padding: 0 10px !important;
                transition: color 180ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] button:hover {
                color: #cbd5e1 !important;
                background: transparent !important;
            }
            .st-key-sl_auth_card div[data-testid="stTextInput"] [data-baseweb="input"] button svg {
                width: 17px !important;
                height: 17px !important;
                fill: currentColor !important;
            }
            /* Oculta el aviso flotante "Press Enter to submit form" dentro de los inputs */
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
                font-family: 'Inter', sans-serif !important;
                font-size: 0.78rem !important;
                color: #93a7c2 !important;
                text-transform: none !important;
                letter-spacing: 0 !important;
                line-height: 1.46 !important;
            }

            /* Nota explicativa suave para Enlace directo */
            .sl-magic-note {
                font-family: 'Inter', sans-serif;
                font-size: 0.80rem;
                line-height: 1.52;
                color: #95a9c4;
                background: rgba(56, 189, 248, 0.06);
                border: 1px solid rgba(56, 189, 248, 0.16);
                border-radius: 11px;
                padding: 10px 13px;
                margin-bottom: 10px;
            }

            /* Botón primario sedoso de alto contraste (azul oceánico-índigo sereno y elegante) */
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] {
                margin-top: 4px !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button,
            .st-key-sl_auth_card button[kind="primary"],
            .st-key-sl_auth_card button[data-testid="stBaseButton-primary"],
            .st-key-sl_auth_card button[data-testid="stBaseButton-primaryFormSubmit"] {
                background: linear-gradient(135deg, #0284c7 0%, #2563eb 54%, #4f46e5 100%) !important;
                border: 1px solid rgba(186, 230, 253, 0.26) !important;
                color: #ffffff !important;
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif !important;
                font-weight: 650 !important;
                font-size: 0.90rem !important;
                letter-spacing: -0.012em !important;
                height: 45px !important;
                border-radius: 12px !important;
                box-shadow:
                    0 2px 6px rgba(0, 0, 0, 0.34),
                    0 10px 26px -8px rgba(37, 99, 235, 0.52),
                    inset 0 1px 0 rgba(255, 255, 255, 0.24) !important;
                transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 180ms ease, filter 180ms ease, border-color 180ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button p,
            .st-key-sl_auth_card button[kind="primary"] p {
                font-family: inherit !important;
                font-weight: inherit !important;
                font-size: inherit !important;
                color: #ffffff !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button:hover,
            .st-key-sl_auth_card button[kind="primary"]:hover,
            .st-key-sl_auth_card button[data-testid="stBaseButton-primary"]:hover,
            .st-key-sl_auth_card button[data-testid="stBaseButton-primaryFormSubmit"]:hover {
                filter: brightness(1.09) !important;
                border-color: rgba(186, 230, 253, 0.48) !important;
                box-shadow:
                    0 4px 12px rgba(0, 0, 0, 0.38),
                    0 14px 32px -8px rgba(56, 189, 248, 0.56),
                    inset 0 1px 0 rgba(255, 255, 255, 0.32) !important;
                transform: translateY(-1px) !important;
            }
            .st-key-sl_auth_card div[data-testid="stFormSubmitButton"] button:active,
            .st-key-sl_auth_card button[kind="primary"]:active {
                transform: translateY(0) scale(0.992) !important;
                filter: brightness(0.98) !important;
            }

            /* Expander ultraligero "¿Problemas para acceder?" (discreto, sin salto de color al abrir) */
            .st-key-sl_auth_card div[data-testid="stExpander"] {
                margin-top: 4px !important;
                background: transparent !important;
                border: none !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] details {
                background: rgba(255, 255, 255, 0.02) !important;
                border: 1px solid rgba(148, 163, 184, 0.11) !important;
                border-radius: 12px !important;
                transition: border-color 180ms ease, background 180ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] details:hover,
            .st-key-sl_auth_card div[data-testid="stExpander"] details[open] {
                background: rgba(11, 18, 32, 0.62) !important;
                border-color: rgba(148, 163, 184, 0.22) !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] summary,
            .st-key-sl_auth_card div[data-testid="stExpander"] summary:focus,
            .st-key-sl_auth_card div[data-testid="stExpander"] summary:focus-visible,
            .st-key-sl_auth_card div[data-testid="stExpander"] details[open] > summary {
                padding: 10px 14px !important;
                background: transparent !important;
                outline: none !important;
                box-shadow: none !important;
                color: #8da2bf !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] summary:hover {
                background: rgba(255, 255, 255, 0.025) !important;
                color: #e2e8f0 !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] details[open] > summary {
                color: #cbd5e1 !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] summary p {
                font-family: 'Inter', sans-serif !important;
                font-size: 0.80rem !important;
                font-weight: 500 !important;
                color: inherit !important;
            }
            .st-key-sl_auth_card div[data-testid="stExpander"] [data-testid="stExpanderDetails"] {
                padding: 2px 14px 12px 14px !important;
            }
            /* Botones secundarios dentro del expander o recuperación */
            .st-key-sl_auth_card div[data-testid="stButton"] button:not([kind="primary"]) {
                background: rgba(255, 255, 255, 0.045) !important;
                border: 1px solid rgba(148, 163, 184, 0.18) !important;
                border-radius: 10px !important;
                height: 38px !important;
                color: #cbd5e1 !important;
                font-family: 'Inter', sans-serif !important;
                font-size: 0.78rem !important;
                font-weight: 550 !important;
                transition: background 180ms ease, border-color 180ms ease, color 180ms ease !important;
            }
            .st-key-sl_auth_card div[data-testid="stButton"] button:not([kind="primary"]):hover {
                background: rgba(255, 255, 255, 0.09) !important;
                border-color: rgba(56, 189, 248, 0.38) !important;
                color: #ffffff !important;
            }

            /* Alertas integradas con bordes suaves */
            .st-key-sl_auth_card div[data-testid="stAlert"] {
                border-radius: 12px !important;
                font-size: 0.82rem !important;
            }

            /* Sello discreto de privacidad al pie de la tarjeta */
            .sl-guest-divider {
                display: flex;
                align-items: center;
                gap: 10px;
                color: #647896;
                font-family: 'Inter', sans-serif;
                font-size: 0.70rem;
                font-weight: 500;
                letter-spacing: 0.02em;
                margin: 10px 0 8px 0;
            }
            .sl-guest-divider::before {
                content: "";
                flex: 1;
                height: 1px;
                background: linear-gradient(90deg, rgba(148, 163, 184, 0.04), rgba(148, 163, 184, 0.20));
            }
            .sl-guest-divider::after {
                content: "";
                flex: 1;
                height: 1px;
                background: linear-gradient(90deg, rgba(148, 163, 184, 0.20), rgba(148, 163, 184, 0.04));
            }
            .st-key-sl_auth_card .st-key-sl_auth_guest_btn button {
                background: rgba(15, 23, 42, 0.56) !important;
                border: 1px solid rgba(148, 163, 184, 0.22) !important;
                border-radius: 11px !important;
                height: 40px !important;
                color: #cbd5e1 !important;
                font-family: 'Inter', sans-serif !important;
                font-size: 0.82rem !important;
                font-weight: 550 !important;
                transition: background 180ms ease, border-color 180ms ease, color 180ms ease, box-shadow 180ms ease !important;
            }
            .st-key-sl_auth_card .st-key-sl_auth_guest_btn button:hover {
                background: rgba(56, 189, 248, 0.10) !important;
                border-color: rgba(56, 189, 248, 0.45) !important;
                color: #f0f9ff !important;
                box-shadow: 0 0 18px -8px rgba(56, 189, 248, 0.45) !important;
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
                border-top: 1px solid rgba(148, 163, 184, 0.09);
                font-family: 'Inter', sans-serif;
                font-size: 0.72rem;
                line-height: 1.25;
                color: #6b7f9d;
            }

            /* Pie institucional simétrico con aire cómodo respecto al borde inferior */
            .sl-auth-footer {
                margin-top: 0;
                padding: 0.85rem 0 0.25rem 0;
                border-top: 1px solid rgba(148, 163, 184, 0.11);
                display: flex;
                justify-content: space-between;
                align-items: center;
                flex-wrap: wrap;
                gap: 8px 20px;
                font-family: 'Inter', sans-serif;
                font-size: 0.72rem;
                color: #667a96;
            }

            /* Cabecera de marca compacta exclusiva para móvil (oculta en escritorio) */
            .sl-mobile-brand-bar {
                display: none;
            }
            .sl-mobile-brand-mark {
                width: 32px;
                height: 32px;
                border-radius: 9px;
                border: 1px solid rgba(125, 211, 252, 0.42);
                background:
                    linear-gradient(#7dd3fc, #38bdf8) 7px 17px / 4px 7px no-repeat,
                    linear-gradient(#a5f3fc, #38bdf8) 14px 12px / 4px 12px no-repeat,
                    linear-gradient(#e0f7ff, #67e8f9) 21px 7px / 4px 17px no-repeat,
                    linear-gradient(145deg, #173449, #0c1a2c);
                box-shadow:
                    0 0 18px -4px rgba(56, 189, 248, 0.46),
                    inset 0 1px 0 rgba(255, 255, 255, 0.20);
                flex-shrink: 0;
            }
            .sl-mobile-brand-name {
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
                font-size: 1.18rem;
                font-weight: 800;
                letter-spacing: -0.045em;
                line-height: 1.05;
                background: linear-gradient(180deg, #ffffff 25%, #d6e4f5 100%);
                -webkit-background-clip: text;
                -webkit-text-fill-color: transparent;
                background-clip: text;
            }
            .sl-mobile-brand-sub {
                font-family: 'Inter', sans-serif;
                font-size: 0.49rem;
                font-weight: 650;
                letter-spacing: 0.16em;
                color: #7c92b0;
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
                    font-family: 'Inter', sans-serif;
                    font-size: 0.66rem;
                    font-weight: 700;
                    letter-spacing: 0.18em;
                    color: #38bdf8;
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
                    <span class="sl-feat-icon" style="background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.26);color:#38bdf8;">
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
                    <span class="sl-feat-icon" style="background:rgba(52,211,153,0.12);border:1px solid rgba(52,211,153,0.26);color:#34d399;">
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
                    <span class="sl-feat-icon" style="background:rgba(251,191,36,0.12);border:1px solid rgba(251,191,36,0.26);color:#fbbf24;">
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
                    <span class="sl-feat-icon" style="background:rgba(167,139,250,0.12);border:1px solid rgba(167,139,250,0.26);color:#a78bfa;">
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
                <span>StockLab · Plataforma independiente de análisis y seguimiento bursátil · <a href="/app/static/privacidad.html" target="_blank" rel="noopener" style="color:#7dd3fc;text-decoration:none;">Privacidad</a> · <a href="/app/static/condiciones.html" target="_blank" rel="noopener" style="color:#7dd3fc;text-decoration:none;">Condiciones</a></span>
                <span>Contenido estrictamente informativo; no constituye asesoramiento financiero ni recomendación de inversión.</span>
            </div>
            """
        )
