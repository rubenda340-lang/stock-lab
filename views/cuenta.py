"""
views/cuenta.py — Modal de Mi Cuenta, Preferencias de Alertas por Correo y Privacidad (RGPD)
"""

from __future__ import annotations

import html as _html
import streamlit as st
from database import guardar_preferencias_alertas, obtener_preferencias_alertas
from services.auth_service import (
    delete_all_user_data,
    exit_guest_mode,
    get_current_user,
    is_cloud_auth_enabled,
    is_cloud_user_authenticated,
    is_guest_mode,
    send_password_reset,
    sign_out,
)


@st.dialog("Mi Cuenta y Alertas", width="large")
def mostrar_modal_cuenta() -> None:
    """Diálogo centrado para gestionar perfil, avisos por correo y privacidad RGPD."""
    en_invitado = is_guest_mode()
    en_nube = is_cloud_auth_enabled() and is_cloud_user_authenticated()
    user = get_current_user() if en_nube else None

    if en_invitado:
        nombre_u = "Modo Invitado"
        email_u = "Exploración sin registro · Sin correo vinculado"
        badge_modo = (
            '<span style="padding:3px 9px;border-radius:999px;font-size:0.70rem;font-weight:700;'
            'background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.34);color:#7dd3fc;">'
            'Solo Exploración</span>'
        )
    elif en_nube and user:
        nombre_u = _html.escape(str(user.get("name") or "Usuario"))
        email_u = _html.escape(str(user.get("email") or ""))
        prov_u = _html.escape(str(user.get("provider") or "email").capitalize())
        badge_modo = (
            '<span style="padding:3px 9px;border-radius:999px;font-size:0.70rem;font-weight:700;'
            'background:rgba(16,185,129,0.12);border:1px solid rgba(16,185,129,0.32);color:#34d399;">'
            f'Nube · Privado ({prov_u})</span>'
        )
    else:
        nombre_u = "Sesión Local"
        email_u = "Base de datos local SQLite (stocklab.db)"
        badge_modo = (
            '<span style="padding:3px 9px;border-radius:999px;font-size:0.70rem;font-weight:700;'
            'background:rgba(56,189,248,0.12);border:1px solid rgba(56,189,248,0.32);color:#38bdf8;">'
            'Modo Local</span>'
        )

    st.markdown(
        """
        <style>
            div[data-testid="stDialog"] div[data-testid="stForm"] {
                background: rgba(11, 17, 30, 0.72) !important;
                border: 1px solid rgba(148, 163, 184, 0.14) !important;
                border-radius: 14px !important;
                padding: 18px 20px !important;
            }
            div[data-testid="stDialog"] button[kind="primaryFormSubmit"],
            div[data-testid="stDialog"] div[data-testid="stFormSubmitButton"] button {
                background: linear-gradient(135deg, rgba(56, 189, 248, 0.24), rgba(99, 102, 241, 0.20)) !important;
                border: 1px solid rgba(56, 189, 248, 0.55) !important;
                color: #e0f6ff !important;
                font-weight: 700 !important;
                border-radius: 10px !important;
                box-shadow: 0 0 20px -6px rgba(56, 189, 248, 0.45) !important;
            }
            div[data-testid="stDialog"] button[kind="primaryFormSubmit"]:hover,
            div[data-testid="stDialog"] div[data-testid="stFormSubmitButton"] button:hover {
                background: linear-gradient(135deg, rgba(56, 189, 248, 0.34), rgba(99, 102, 241, 0.28)) !important;
                border-color: rgba(125, 211, 252, 0.78) !important;
                color: #ffffff !important;
            }
            div[data-testid="stDialog"] .st-key-cuenta_btn_logout button {
                background: rgba(239, 68, 68, 0.11) !important;
                border: 1px solid rgba(248, 113, 113, 0.36) !important;
                color: #fca5a5 !important;
                font-weight: 600 !important;
                border-radius: 10px !important;
            }
            div[data-testid="stDialog"] .st-key-cuenta_btn_logout button:hover {
                background: rgba(239, 68, 68, 0.20) !important;
                border-color: rgba(248, 113, 113, 0.62) !important;
                color: #fecaca !important;
            }
            div[data-testid="stDialog"] button[aria-label="Close"] {
                color: #cbd5e1 !important;
                opacity: 1 !important;
                background: rgba(148, 163, 184, 0.12) !important;
                border: 1px solid rgba(148, 163, 184, 0.24) !important;
                border-radius: 8px !important;
            }
            div[data-testid="stDialog"] button[aria-label="Close"]:hover {
                color: #ffffff !important;
                background: rgba(56, 189, 248, 0.18) !important;
                border-color: rgba(56, 189, 248, 0.48) !important;
            }
            div[data-testid="stDialog"] div[data-testid="stCheckbox"] label,
            div[data-testid="stDialog"] div[data-testid="stCheckbox"] label p,
            div[data-testid="stDialog"] div[data-testid="stToggle"] label,
            div[data-testid="stDialog"] div[data-testid="stToggle"] label p {
                text-transform: none !important;
                letter-spacing: 0 !important;
                font-size: 0.86rem !important;
                font-weight: 500 !important;
                color: #e2e8f0 !important;
            }
            div[data-testid="stDialog"] .st-key-cuenta_guest_login_btn div[data-testid="stButton"] button,
            div[data-testid="stDialog"] .st-key-cuenta_guest_login_btn div[data-testid="stButton"] button[kind="primary"] {
                background: linear-gradient(135deg, #0ea5e9 0%, #3b82f6 52%, #6366f1 100%) !important;
                border: 1px solid rgba(125, 211, 252, 0.55) !important;
                color: #ffffff !important;
                font-family: 'Plus Jakarta Sans', 'Inter', sans-serif !important;
                font-weight: 700 !important;
                border-radius: 12px !important;
                box-shadow: 0 10px 26px -8px rgba(14, 165, 233, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.22) !important;
            }
            div[data-testid="stDialog"] .st-key-cuenta_guest_login_btn div[data-testid="stButton"] button:hover,
            div[data-testid="stDialog"] .st-key-cuenta_guest_login_btn div[data-testid="stButton"] button[kind="primary"]:hover {
                background: linear-gradient(135deg, #38bdf8 0%, #3b82f6 52%, #6366f1 100%) !important;
                border-color: rgba(186, 230, 253, 0.72) !important;
                color: #ffffff !important;
                box-shadow: 0 14px 30px -8px rgba(56, 189, 248, 0.65), inset 0 1px 0 rgba(255, 255, 255, 0.28) !important;
            }
            @media (max-width: 780px) {
                div[data-testid="stDialog"],
                div[data-testid="stDialog"] > div[data-baseweb="modal"] {
                    position: fixed !important;
                    inset: 0 !important;
                    width: 100vw !important;
                    max-width: 100vw !important;
                    height: 100dvh !important;
                    margin: 0 !important;
                    padding: 12px !important;
                    display: flex !important;
                    align-items: center !important;
                    justify-content: center !important;
                    background: rgba(3, 6, 14, 0.80) !important;
                    backdrop-filter: blur(6px) !important;
                    -webkit-backdrop-filter: blur(6px) !important;
                    box-sizing: border-box !important;
                    z-index: 999999 !important;
                }
                div[data-testid="stDialog"] div[data-baseweb="modal"] > div {
                    width: 100% !important;
                    max-width: 100% !important;
                    margin: 0 !important;
                    padding: 0 !important;
                    background: transparent !important;
                    border: none !important;
                    box-shadow: none !important;
                    display: flex !important;
                    align-items: center !important;
                    justify-content: center !important;
                }
                div[data-testid="stDialog"] div[role="dialog"] {
                    position: relative !important;
                    width: 100% !important;
                    max-width: 460px !important;
                    max-height: calc(100dvh - 24px) !important;
                    margin: 0 auto !important;
                    padding: 18px 16px 20px 16px !important;
                    background: #0d121c !important;
                    border: 1px solid rgba(56, 189, 248, 0.28) !important;
                    border-radius: 16px !important;
                    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.88) !important;
                    overflow-y: auto !important;
                    overflow-x: hidden !important;
                    box-sizing: border-box !important;
                }
                div[data-testid="stDialog"] div[role="dialog"] > div {
                    width: 100% !important;
                    max-width: 100% !important;
                    padding: 0 !important;
                    margin: 0 !important;
                    box-sizing: border-box !important;
                }
                div[data-testid="stDialog"] div[role="dialog"] > div:first-child {
                    padding: 0 40px 10px 0 !important;
                }
                div[data-testid="stDialog"] button[aria-label="Close"] {
                    position: absolute !important;
                    top: 14px !important;
                    right: 14px !important;
                    width: 32px !important;
                    height: 32px !important;
                    z-index: 10 !important;
                }
                div[data-testid="stDialog"] div[data-testid="stForm"] {
                    padding: 14px 14px !important;
                    box-sizing: border-box !important;
                }
                div[data-testid="stDialog"] [data-testid="stHorizontalBlock"] {
                    row-gap: 10px !important;
                }
            }
        </style>
        """,
        unsafe_allow_html=True,
    )

    badge_adfree = ""
    if en_nube and user:
        try:
            from services.monetization import usuario_sin_anuncios
            if usuario_sin_anuncios():
                badge_adfree = (
                    '<span style="font-size:0.70rem;font-weight:700;color:#6ee7b7;'
                    'background:rgba(16,185,129,0.12);border:1px solid rgba(52,211,153,0.34);'
                    'border-radius:999px;padding:3px 9px;white-space:nowrap;">Sin anuncios</span>'
                )
        except Exception:
            pass

    st.markdown(
        f"""
        <div style="padding:14px 16px;border-radius:12px;background:rgba(15,23,42,0.75);
                    border:1px solid rgba(148,163,184,0.16);display:flex;justify-content:space-between;
                    align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:16px;">
            <div>
                <div style="font-family:'Plus Jakarta Sans',sans-serif;font-weight:700;font-size:1.0rem;color:#f8fafc;">
                    {nombre_u}
                </div>
                <div style="font-family:'Inter',sans-serif;font-size:0.80rem;color:#94a3b8;margin-top:2px;">
                    {email_u}
                </div>
            </div>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                {badge_adfree}
                {badge_modo}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ── Configuración de Alertas Automáticas por Correo ──────────────────
    if en_invitado:
        st.markdown(
            """
            <div style="position:relative;min-height:235px;border-radius:14px;overflow:hidden;border:1px solid rgba(148,163,184,0.16);
                        background:rgba(8,13,24,0.86);margin-bottom:16px;display:flex;align-items:center;justify-content:center;">
                <div style="position:absolute;inset:0;padding:18px 20px;opacity:0.20;filter:blur(2px);pointer-events:none;user-select:none;">
                    <div style="font-family:'Plus Jakarta Sans',sans-serif;font-weight:700;font-size:0.95rem;color:#f8fafc;margin-bottom:6px;">
                        Alertas Automáticas por Correo
                    </div>
                    <div style="font-size:0.80rem;color:#94a3b8;margin-bottom:14px;">
                        Horario bursátil BME (L–V, 09:00–17:45) · Resumen diario al cierre (18:35)
                    </div>
                    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;">
                        <div style="padding:10px 12px;border-radius:10px;border:1px solid rgba(148,163,184,0.18);background:rgba(15,23,42,0.7);font-size:0.78rem;color:#cbd5e1;">
                            ☑ Radar Watchlist · Precio objetivo
                        </div>
                        <div style="padding:10px 12px;border-radius:10px;border:1px solid rgba(148,163,184,0.18);background:rgba(15,23,42,0.7);font-size:0.78rem;color:#cbd5e1;">
                            ☑ Seguimiento de Cartera Real y Simulada
                        </div>
                    </div>
                </div>
                <div style="position:relative;z-index:2;width:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;
                            text-align:center;padding:22px 18px;background:linear-gradient(180deg,rgba(7,11,21,0.68),rgba(7,11,21,0.88));">
                    <div style="width:40px;height:40px;border-radius:12px;display:inline-flex;align-items:center;justify-content:center;
                                background:rgba(56,189,248,0.14);border:1px solid rgba(56,189,248,0.38);color:#7dd3fc;margin-bottom:10px;">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
                            <rect x="3" y="11" width="18" height="11" rx="2"/>
                            <path d="M7 11V7a5 5 0 0 1 10 0v4"/>
                        </svg>
                    </div>
                    <div style="font-family:'Plus Jakarta Sans',sans-serif;font-weight:750;font-size:0.98rem;color:#f8fafc;margin-bottom:5px;">
                        Alertas por correo y espacio privado bloqueados
                    </div>
                    <div style="font-family:'Inter',sans-serif;font-size:0.80rem;color:#9cb0c9;line-height:1.5;max-width:440px;">
                        Para activar avisos automáticos a tu correo electrónico, guardar tu Watchlist, gestionar tu Cartera y usar el Chat IA, inicia sesión o crea una cuenta gratuita.
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        col_gi1, col_gi2 = st.columns([1.6, 1.0], gap="small")
        with col_gi1:
            if st.button("Iniciar sesión o crear cuenta gratis", key="cuenta_guest_login_btn", type="primary", use_container_width=True):
                exit_guest_mode()
                st.rerun()
        with col_gi2:
            if st.button("Seguir como invitado", key="cuenta_guest_close_btn", use_container_width=True):
                st.rerun()
        return

    st.markdown("##### Alertas Automáticas por Correo")
    st.caption(
        "Comprobación instantánea al guardar tus reglas y seguimiento continuo en horario bursátil BME "
        "(L–V, 09:00–17:45). Máximo 6 correos de alerta al día por cuenta (+1 resumen diario opcional al cierre)."
    )

    prefs = obtener_preferencias_alertas()
    with st.form("sl_form_prefs_alertas"):
        email_activo = st.toggle(
            "Activar envío de alertas por correo electrónico",
            value=bool(prefs.get("email_activo", True)),
        )
        email_dest = st.text_input(
            "CORREO DE RECEPCIÓN",
            value=str(prefs.get("email_destino") or (user.get("email") if user else "")),
            placeholder="tu@correo.com",
            disabled=not email_activo,
        )

        c1, c2 = st.columns(2, gap="large")
        with c1:
            st.markdown("**Radar Watchlist**")
            wl_alc = st.checkbox(
                "Avisar cuando un activo alcance el precio objetivo",
                value=bool(prefs.get("avisar_wl_alcanzado", True)),
                disabled=not email_activo,
            )
            wl_cerca = st.checkbox(
                "Avisar cuando se acerque al precio objetivo",
                value=bool(prefs.get("avisar_wl_cerca", False)),
                disabled=not email_activo,
            )
            umbral_cerca = st.number_input(
                "MARGEN DE CERCANÍA (%)",
                min_value=0.5,
                max_value=25.0,
                step=0.5,
                value=float(prefs.get("umbral_wl_cerca_pct", 3.0)),
                disabled=not (email_activo and wl_cerca),
            )

        with c2:
            st.markdown("**Seguimiento de Cartera**")
            av_real = st.checkbox(
                "Vigilar posiciones de Cartera Real",
                value=bool(prefs.get("avisar_cartera_real", True)),
                disabled=not email_activo,
            )
            av_sim = st.checkbox(
                "Vigilar posiciones de Cartera Simulada",
                value=bool(prefs.get("avisar_cartera_simulada", False)),
                disabled=not email_activo,
            )
            u_gan = st.number_input(
                "AVISAR SUBIDA ACUMULADA >= (%)",
                min_value=1.0,
                max_value=500.0,
                step=1.0,
                value=float(prefs.get("umbral_ganancia_pct", 15.0)),
                disabled=not (email_activo and (av_real or av_sim)),
            )
            u_per = st.number_input(
                "AVISAR CAÍDA ACUMULADA <= (%)",
                min_value=-95.0,
                max_value=-1.0,
                step=1.0,
                value=float(prefs.get("umbral_perdida_pct", -8.0)),
                disabled=not (email_activo and (av_real or av_sim)),
            )
            u_intra = st.number_input(
                "AVISAR MOVIMIENTO HOY >= (±%)",
                min_value=1.0,
                max_value=50.0,
                step=0.5,
                value=float(prefs.get("umbral_intradia_pct", 5.0)),
                disabled=not (email_activo and (av_real or av_sim)),
            )

        st.markdown("<div style='height:4px;border-top:1px solid rgba(148,163,184,0.10);margin:10px 0 6px 0;'></div>", unsafe_allow_html=True)
        resumen_diario = st.toggle(
            "Enviar resumen diario al cierre BME (18:35)",
            value=bool(prefs.get("resumen_diario", False)),
            disabled=not email_activo,
        )

        guardar_btn = st.form_submit_button("Guardar Preferencias", type="primary", use_container_width=True)

    if guardar_btn:
        ok_p, msg_p = guardar_preferencias_alertas({
            "email_activo": email_activo,
            "email_destino": email_dest,
            "avisar_wl_alcanzado": wl_alc,
            "avisar_wl_cerca": wl_cerca,
            "umbral_wl_cerca_pct": umbral_cerca,
            "avisar_cartera_real": av_real,
            "avisar_cartera_simulada": av_sim,
            "umbral_ganancia_pct": u_gan,
            "umbral_perdida_pct": u_per,
            "umbral_intradia_pct": u_intra,
            "resumen_diario": resumen_diario,
        })
        if ok_p:
            st.success(msg_p)
            if en_nube and user and email_activo:
                try:
                    from services.instant_alerts import disparar_evaluacion_instantanea_usuario
                    disparar_evaluacion_instantanea_usuario(user)
                except Exception:
                    pass
        else:
            st.error(msg_p)

    # ── Botón de comprobación instantánea de correo (máx. 1/día por cuenta) ─
    if en_nube and user:
        if st.button(
            "Enviar correo de prueba ahora (máx. 1/día)",
            key="cuenta_btn_test_email",
            use_container_width=True,
            disabled=not email_activo,
        ):
            from services.instant_alerts import enviar_correo_prueba_usuario
            with st.spinner("Enviando correo de prueba..."):
                ok_t, msg_t = enviar_correo_prueba_usuario(
                    user,
                    email_destino=email_dest or user.get("email", ""),
                )
            if ok_t:
                st.success(msg_t)
            else:
                st.info(msg_t)

    # ── Acciones de cuenta y RGPD (solo cuando la sesión nube está activa) ─
    if en_nube and user:
        st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
        es_email_auth = str(user.get("provider") or "email").lower() == "email"
        if es_email_auth:
            col_a1, col_a2, col_a3 = st.columns([1.4, 1.0, 0.8], gap="small")
            with col_a1:
                if st.button("Enviar correo para cambiar contraseña", key="cuenta_btn_pwd", use_container_width=True):
                    ok_r, msg_r = send_password_reset(user.get("email", ""))
                    if ok_r:
                        st.success(msg_r)
                    else:
                        st.error(msg_r)
            with col_a2:
                if st.button("Cerrar Sesión", key="cuenta_btn_logout", use_container_width=True):
                    sign_out()
                    st.rerun()
            with col_a3:
                if st.button("Cerrar", key="cuenta_btn_close", use_container_width=True):
                    st.rerun()
        else:
            col_g1, col_g2 = st.columns([1.6, 1.0], gap="small")
            with col_g1:
                if st.button("Cerrar Sesión", key="cuenta_btn_logout", use_container_width=True):
                    sign_out()
                    st.rerun()
            with col_g2:
                if st.button("Cerrar", key="cuenta_btn_close", use_container_width=True):
                    st.rerun()

        with st.expander("Zona de Privacidad (RGPD) — Borrar todos mis datos", expanded=False):
            st.warning(
                "Esta acción eliminará permanentemente todas tus operaciones de Cartera (Real y Simulada), "
                "tu Watchlist, tus preferencias de alertas y tu historial de consumo."
            )
            conf_del = st.text_input(
                "ESCRIBE 'BORRAR' PARA CONFIRMAR",
                key="cuenta_confirm_delete_txt",
            )
            if st.button("Eliminar todos mis datos permanentemente", type="secondary", use_container_width=True):
                if conf_del.strip().upper() == "BORRAR":
                    ok_d, msg_d = delete_all_user_data()
                    if ok_d:
                        st.success(msg_d)
                        sign_out()
                        st.rerun()
                    else:
                        st.error(msg_d)
                else:
                    st.error("Escribe exactamente BORRAR para confirmar.")
    else:
        st.info(
            "Cuando añadas `SUPABASE_URL` y `SUPABASE_ANON_KEY` en tus variables de entorno o Streamlit Secrets, "
            "se activará automáticamente el inicio de sesión con Google/Email y el aislamiento multiusuario."
        )
