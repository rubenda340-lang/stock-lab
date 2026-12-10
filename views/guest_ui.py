"""
views/guest_ui.py — Tarjetas de bloqueo elegantes (Obsidian Neon) para Modo Invitado.

Muestra un panel oscuro con candado y beneficios claros cuando un visitante
sin cuenta accede a funciones privadas (Watchlist, Mi Cartera, Chat IA, Alertas).
"""

from __future__ import annotations

import html as _html
import streamlit as st
from services.auth_service import exit_guest_mode


def _inyectar_estilos_guest_lock() -> None:
    st.markdown(
        """
        <style>
            .sl-guest-lock-card {
                position: relative;
                max-width: 720px;
                margin: 18px auto 14px auto;
                padding: 28px 28px 24px 28px;
                border-radius: 18px;
                background:
                    radial-gradient(ellipse 72% 140px at 50% -18%, rgba(56, 189, 248, 0.14), transparent 72%),
                    linear-gradient(168deg, rgba(16, 24, 41, 0.92) 0%, rgba(9, 14, 25, 0.97) 100%);
                border: 1px solid rgba(148, 163, 184, 0.18);
                box-shadow:
                    0 24px 54px -20px rgba(0, 0, 0, 0.72),
                    0 0 36px -18px rgba(56, 189, 248, 0.24),
                    inset 0 1px 0 rgba(255, 255, 255, 0.08);
                text-align: center;
                overflow: hidden;
                box-sizing: border-box;
            }
            .sl-guest-lock-card.compact {
                max-width: 860px;
                margin: 8px auto 14px auto;
                padding: 20px 22px 18px 22px;
            }
            .sl-guest-lock-card::before {
                content: "";
                position: absolute;
                top: 0;
                left: 16%;
                right: 16%;
                height: 1px;
                background: linear-gradient(90deg, transparent, rgba(125, 211, 252, 0.65), rgba(129, 140, 248, 0.45), transparent);
                pointer-events: none;
            }
            .sl-guest-lock-icon {
                width: 46px;
                height: 46px;
                margin: 0 auto 14px auto;
                border-radius: 13px;
                display: inline-flex;
                align-items: center;
                justify-content: center;
                background: linear-gradient(145deg, rgba(56, 189, 248, 0.16), rgba(99, 102, 241, 0.12));
                border: 1px solid rgba(56, 189, 248, 0.36);
                color: #7dd3fc;
                box-shadow: 0 0 24px -6px rgba(56, 189, 248, 0.45);
            }
            .sl-guest-lock-card.compact .sl-guest-lock-icon {
                width: 38px;
                height: 38px;
                margin-bottom: 10px;
                border-radius: 11px;
            }
            .sl-guest-lock-eyebrow {
                display: inline-flex;
                align-items: center;
                gap: 6px;
                padding: 3px 11px;
                border-radius: 999px;
                background: rgba(56, 189, 248, 0.10);
                border: 1px solid rgba(56, 189, 248, 0.28);
                font-family: 'JetBrains Mono', monospace;
                font-size: 0.65rem;
                font-weight: 700;
                letter-spacing: 0.10em;
                text-transform: uppercase;
                color: #7dd3fc;
                margin-bottom: 12px;
            }
            .sl-guest-lock-title {
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
                font-size: 1.28rem;
                font-weight: 800;
                letter-spacing: -0.03em;
                color: #f8fafc;
                margin: 0 0 8px 0;
                line-height: 1.25;
            }
            .sl-guest-lock-card.compact .sl-guest-lock-title {
                font-size: 1.08rem;
            }
            .sl-guest-lock-desc {
                font-family: 'Inter', sans-serif;
                font-size: 0.88rem;
                color: #9cb0c9;
                line-height: 1.58;
                max-width: 560px;
                margin: 0 auto 16px auto;
            }
            .sl-guest-lock-card.compact .sl-guest-lock-desc {
                font-size: 0.83rem;
                margin-bottom: 12px;
            }
            .sl-guest-lock-list {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
                gap: 10px;
                text-align: left;
                margin: 0 auto 4px auto;
            }
            .sl-guest-lock-item {
                display: flex;
                align-items: flex-start;
                gap: 8px;
                padding: 10px 12px;
                border-radius: 11px;
                background: rgba(8, 13, 24, 0.62);
                border: 1px solid rgba(148, 163, 184, 0.11);
                font-family: 'Inter', sans-serif;
                font-size: 0.78rem;
                color: #cbd5e1;
                line-height: 1.42;
            }
            .sl-guest-lock-check {
                color: #34d399;
                font-weight: 800;
                flex-shrink: 0;
                margin-top: 1px;
            }
            .sl-guest-lock-note {
                margin-top: 12px;
                font-family: 'Inter', sans-serif;
                font-size: 0.74rem;
                color: #6b7f9d;
            }
            div[class*="st-key-sl_guest_cta_"] {
                max-width: 340px !important;
                margin: 0 auto 12px auto !important;
            }
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button,
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button[kind="primary"],
            section[data-testid="stMain"] div[data-testid="stElementContainer"][class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button[kind="primary"] {
                height: 44px !important;
                min-height: 44px !important;
                padding: 0 20px !important;
                border-radius: 12px !important;
                background: linear-gradient(135deg, #0ea5e9 0%, #3b82f6 52%, #6366f1 100%) !important;
                background-size: 100% 100% !important;
                border: 1px solid rgba(125, 211, 252, 0.55) !important;
                color: #ffffff !important;
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif !important;
                font-size: 0.88rem !important;
                font-weight: 700 !important;
                letter-spacing: -0.01em !important;
                box-shadow: 0 10px 26px -8px rgba(14, 165, 233, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.22) !important;
                transition: transform 180ms ease, box-shadow 180ms ease, filter 180ms ease !important;
                animation: none !important;
            }
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button:hover,
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button[kind="primary"]:hover,
            section[data-testid="stMain"] div[data-testid="stElementContainer"][class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button[kind="primary"]:hover {
                background: linear-gradient(135deg, #38bdf8 0%, #3b82f6 52%, #6366f1 100%) !important;
                border-color: rgba(186, 230, 253, 0.72) !important;
                color: #ffffff !important;
                transform: translateY(-1px) !important;
                filter: brightness(1.05) !important;
                box-shadow: 0 14px 30px -8px rgba(56, 189, 248, 0.65), inset 0 1px 0 rgba(255, 255, 255, 0.28) !important;
            }
            @media (max-width: 780px) {
                .sl-guest-lock-card {
                    margin: 10px 0 12px 0;
                    padding: 20px 16px 18px 16px;
                    border-radius: 15px;
                }
                .sl-guest-lock-card.compact {
                    padding: 16px 14px 14px 14px;
                }
                .sl-guest-lock-title {
                    font-size: 1.12rem;
                }
                .sl-guest-lock-desc {
                    font-size: 0.82rem;
                }
                .sl-guest-lock-list {
                    grid-template-columns: 1fr;
                    gap: 8px;
                }
                div[class*="st-key-sl_guest_cta_"] {
                    max-width: 100% !important;
                }
            }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_guest_lock_card(
    titulo: str,
    descripcion: str,
    beneficios: list[str],
    key: str,
    compacto: bool = False,
    nota_pie: str = "",
) -> None:
    """Renderiza una pantalla oscura elegante con acceso directo a registro/inicio de sesión."""
    _inyectar_estilos_guest_lock()

    cls = "sl-guest-lock-card compact" if compacto else "sl-guest-lock-card"
    items_html = "".join(
        f'<div class="sl-guest-lock-item"><span class="sl-guest-lock-check">✓</span><span>{_html.escape(b)}</span></div>'
        for b in beneficios
    )
    list_block = f'<div class="sl-guest-lock-list">{items_html}</div>' if items_html else ""
    note_block = f'<div class="sl-guest-lock-note">{_html.escape(nota_pie)}</div>' if nota_pie else ""

    st.markdown(
        f"""
        <div class="{cls}">
            <div class="sl-guest-lock-icon">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="3" y="11" width="18" height="11" rx="2"/>
                    <path d="M7 11V7a5 5 0 0 1 10 0v4"/>
                </svg>
            </div>
            <div><span class="sl-guest-lock-eyebrow">Modo Invitado · Requiere cuenta gratuita</span></div>
            <div class="sl-guest-lock-title">{_html.escape(titulo)}</div>
            <div class="sl-guest-lock-desc">{_html.escape(descripcion)}</div>
            {list_block}
            {note_block}
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.button(
        "Iniciar sesión o crear cuenta gratis",
        key=f"sl_guest_cta_{key}",
        type="primary",
        use_container_width=True,
    ):
        exit_guest_mode()
        st.rerun()
