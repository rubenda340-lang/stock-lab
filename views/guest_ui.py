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
                border-radius: 8px;
                background: #0f0f12;
                border: 1px solid #24242b;
                border-top: 2px solid #d8a348;
                box-shadow: 0 20px 48px rgba(0, 0, 0, 0.65);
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
                content: none;
            }
            .sl-guest-lock-icon {
                width: 44px;
                height: 44px;
                margin: 0 auto 14px auto;
                border-radius: 7px;
                display: inline-flex;
                align-items: center;
                justify-content: center;
                background: rgba(216, 163, 72, 0.09);
                border: 1px solid rgba(216, 163, 72, 0.36);
                color: #e7bc6a;
                box-shadow: none;
            }
            .sl-guest-lock-card.compact .sl-guest-lock-icon {
                width: 38px;
                height: 38px;
                margin-bottom: 10px;
                border-radius: 6px;
            }
            .sl-guest-lock-eyebrow {
                display: inline-flex;
                align-items: center;
                gap: 6px;
                padding: 3px 10px;
                border-radius: 4px;
                background: rgba(216, 163, 72, 0.08);
                border: 1px solid rgba(216, 163, 72, 0.30);
                font-family: 'IBM Plex Mono', monospace;
                font-size: 0.65rem;
                font-weight: 600;
                letter-spacing: 0.10em;
                text-transform: uppercase;
                color: #e7bc6a;
                margin-bottom: 12px;
            }
            .sl-guest-lock-title {
                font-family: 'Newsreader', Georgia, serif;
                font-size: 1.42rem;
                font-weight: 500;
                letter-spacing: -0.02em;
                color: #f4f3ee;
                margin: 0 0 8px 0;
                line-height: 1.25;
            }
            .sl-guest-lock-card.compact .sl-guest-lock-title {
                font-size: 1.18rem;
            }
            .sl-guest-lock-desc {
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.88rem;
                color: #a1a1aa;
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
                border-radius: 6px;
                background: #0b0b0e;
                border: 1px solid #222227;
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.78rem;
                color: #d4d4d8;
                line-height: 1.42;
            }
            .sl-guest-lock-check {
                color: #e7bc6a;
                font-weight: 700;
                flex-shrink: 0;
                margin-top: 1px;
            }
            .sl-guest-lock-note {
                margin-top: 12px;
                font-family: 'IBM Plex Sans', sans-serif;
                font-size: 0.74rem;
                color: #71717a;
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
                border-radius: 6px !important;
                background: #f4f3ee !important;
                background-size: 100% 100% !important;
                border: 1px solid #f4f3ee !important;
                color: #09090b !important;
                font-family: 'IBM Plex Sans', sans-serif !important;
                font-size: 0.88rem !important;
                font-weight: 600 !important;
                letter-spacing: -0.008em !important;
                box-shadow: none !important;
                transition: transform 160ms ease, background 160ms ease, border-color 160ms ease !important;
                animation: none !important;
            }
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button p,
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button span {
                color: #09090b !important;
            }
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button:hover,
            section[data-testid="stMain"] div[class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button[kind="primary"]:hover,
            section[data-testid="stMain"] div[data-testid="stElementContainer"][class*="st-key-sl_guest_cta_"] div[data-testid="stButton"] button[kind="primary"]:hover {
                background: #e7bc6a !important;
                border-color: #e7bc6a !important;
                color: #09090b !important;
                transform: translateY(-1px) !important;
                box-shadow: none !important;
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

    extra_blocks = f"{list_block}{note_block}"
    st.markdown(
        f"""<div class="{cls}">
<div class="sl-guest-lock-icon">
<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
</div>
<div><span class="sl-guest-lock-eyebrow">Modo Invitado · Requiere cuenta gratuita</span></div>
<div class="sl-guest-lock-title">{_html.escape(titulo)}</div>
<div class="sl-guest-lock-desc">{_html.escape(descripcion)}</div>
{extra_blocks}
</div>""",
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
