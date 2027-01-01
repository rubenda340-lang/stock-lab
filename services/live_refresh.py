"""
services/live_refresh.py — Barra Discreta de Actualización en Vivo (Opción A)
=============================================================================
Proporciona:
  - Indicador de estado del mercado BME (`L–V 09:00–17:45 Europe/Madrid`)
  - Sello real de última sincronización de cotizaciones (`Actualizado HH:MM`)
  - Botón ligero `↻ Actualizar` (sin F5, conserva fundamentales 12h, cooldown 30s)
  - Interruptor opcional `Auto 5 min` (APAGADO por defecto, solo habilitado en
    horario BME, auto-pausa tras 60 min para blindar la capa gratuita de Cloud Run
    y 100 % compatible con Google AdSense: usa @st.fragment(run_every=300) sin
    recargar nunca la página HTML del navegador).
"""

from __future__ import annotations

import datetime as dt
import threading
import time
from zoneinfo import ZoneInfo

import streamlit as st

_MADRID_TZ = ZoneInfo("Europe/Madrid")
_BME_OPEN = dt.time(9, 0)
_BME_CLOSE = dt.time(17, 45)
_BME_HALF_CLOSE = dt.time(14, 15)  # 24 dic y 31 dic (cierre oficial 14:00 + margen subasta)

_AUTO_REFRESH_INTERVAL_S = 300      # 5 minutos (alineado con TTL de precios)
_AUTO_REFRESH_MAX_DURATION_S = 3600  # Auto-pausa a los 60 min (protege Cloud Run gratis)
_MANUAL_REFRESH_COOLDOWN_S = 30.0   # Evita ráfagas manuales sobre Yahoo Finance

_STATE_LOCK = threading.Lock()
_LAST_PRICE_SYNC_DT: dt.datetime | None = None
_LAST_MANUAL_CLEAR_TS: float = 0.0

_VISTAS_CON_BARRA_LIVE = {"Dashboard", "Empresas", "Ranking", "Watchlist", "Mi Cartera"}


def ahora_madrid() -> dt.datetime:
    return dt.datetime.now(_MADRID_TZ)


def esta_mercado_bme_abierto(ahora: dt.datetime | None = None) -> bool:
    """True en horario hábil BME (respeta fines de semana, festivos oficiales y medias sesiones 24/31 dic)."""
    now = ahora or ahora_madrid()
    if now.weekday() >= 5:
        return False
    hoy = now.date()
    es_media_sesion = False
    try:
        from services.robot_engine import es_dia_habil_bme, es_media_sesion_bme
        if not es_dia_habil_bme(hoy):
            return False
        es_media_sesion = es_media_sesion_bme(hoy)
    except Exception:
        # Fallback mínimo por si el módulo no estuviera disponible
        if (hoy.month, hoy.day) in {(1, 1), (5, 1), (12, 25), (12, 26)}:
            return False
        es_media_sesion = (hoy.month == 12 and hoy.day in (24, 31))
    cierre = _BME_HALF_CLOSE if es_media_sesion else _BME_CLOSE
    t = now.time()
    return _BME_OPEN <= t <= cierre


def marcar_actualizacion_precios(momento: dt.datetime | None = None) -> None:
    """Registra la hora real (Madrid) en que se sincronizaron cotizaciones frescas."""
    global _LAST_PRICE_SYNC_DT
    with _STATE_LOCK:
        _LAST_PRICE_SYNC_DT = momento or ahora_madrid()


def obtener_hora_actualizacion_str() -> str:
    """Devuelve HH:MM (Madrid) de la última sincronización real de precios."""
    with _STATE_LOCK:
        ts = _LAST_PRICE_SYNC_DT
    if ts is None:
        ts = ahora_madrid()
    return ts.strftime("%H:%M")


def refrescar_precios_ahora() -> tuple[bool, str]:
    """
    Invalida únicamente las cachés cortas de precios (5 min), manteniendo intactas
    las cachés largas (fundamentales 12h, histórico cuantitativo 4h).
    Aplica un cooldown global de 30 s para proteger Yahoo Finance y Cloud Run.
    """
    global _LAST_MANUAL_CLEAR_TS
    now_mono = time.monotonic()
    with _STATE_LOCK:
        restante = _MANUAL_REFRESH_COOLDOWN_S - (now_mono - _LAST_MANUAL_CLEAR_TS)
        if _LAST_MANUAL_CLEAR_TS > 0 and restante > 0:
            return False, f"Cotizaciones recién actualizadas (espera {int(restante) + 1} s)."
        _LAST_MANUAL_CLEAR_TS = now_mono

    # Limpiar solo cachés cortas de cotizaciones (nunca fundamentales 12h ni parquet 4h)
    limpiadores = [
        ("services.data_provider", "get_price_batch"),
        ("market_data", "get_stock_data"),
        ("market_data", "get_price_history"),
        ("views.dashboard", "obtener_datos_pulso_mercado"),
        ("views.dashboard", "obtener_variaciones_rapidas"),
        ("views.ranking", "obtener_empresas_ranking_procesadas"),
        ("database.cartera", "obtener_precios_actuales_batch"),
        ("services.signal_engine", "calcular_radar"),
    ]
    for mod_name, fn_name in limpiadores:
        try:
            mod = __import__(mod_name, fromlist=[fn_name])
            fn = getattr(mod, fn_name, None)
            if fn is not None and hasattr(fn, "clear"):
                fn.clear()
        except Exception:
            pass

    marcar_actualizacion_precios()
    return True, "Cotizaciones actualizadas."


def _inyectar_css_barra_live() -> None:
    st.html(
        """
        <style>
        .st-key-sl_live_bar {
            margin: -4px 0 10px 0 !important;
            padding: 6px 12px !important;
            border-radius: 6px !important;
            background: #0e0e11 !important;
            border: 1px solid #222227 !important;
            box-shadow: none !important;
        }
        .st-key-sl_live_bar > div[data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        .st-key-sl_live_bar [data-testid="stHorizontalBlock"] {
            align-items: center !important;
            gap: 10px !important;
        }
        .st-key-sl_live_bar [data-testid="stMarkdownContainer"],
        .st-key-sl_live_bar [data-testid="stMarkdown"] {
            margin: 0 !important;
            padding: 0 !important;
        }
        .sl-live-status {
            display: inline-flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 8px 10px;
            font-family: 'IBM Plex Sans', system-ui, sans-serif;
            font-size: 0.76rem;
            color: #a1a1aa;
            line-height: 1.3;
        }
        .sl-live-dot {
            width: 7px;
            height: 7px;
            border-radius: 50%;
            display: inline-block;
            flex-shrink: 0;
        }
        .sl-live-dot-open {
            background: #3fb984;
            box-shadow: 0 0 6px rgba(63, 185, 132, 0.55);
        }
        .sl-live-dot-closed {
            background: #52525b;
        }
        .sl-live-mkt {
            font-weight: 600;
            color: #e4e3dd;
        }
        .sl-live-time {
            font-family: 'IBM Plex Mono', monospace;
            font-size: 0.72rem;
            color: #e7bc6a;
            background: rgba(216, 163, 72, 0.08);
            border: 1px solid rgba(216, 163, 72, 0.28);
            border-radius: 4px;
            padding: 1px 8px;
            white-space: nowrap;
        }
        .sl-live-pause-note {
            font-size: 0.71rem;
            color: #d8a348;
        }
        .st-key-sl_live_bar div[data-testid="stToggle"],
        .st-key-sl_live_bar div[data-testid="stCheckbox"] {
            margin: 0 !important;
            display: flex !important;
            align-items: center !important;
            justify-content: flex-end !important;
        }
        .st-key-sl_live_bar div[data-testid="stToggle"] label,
        .st-key-sl_live_bar div[data-testid="stCheckbox"] label {
            margin: 0 !important;
            gap: 6px !important;
            align-items: center !important;
        }
        .st-key-sl_live_bar div[data-testid="stToggle"] p,
        .st-key-sl_live_bar div[data-testid="stCheckbox"] p {
            font-family: 'IBM Plex Mono', monospace !important;
            font-size: 0.74rem !important;
            font-weight: 500 !important;
            color: #d4d4d8 !important;
            white-space: nowrap !important;
            line-height: 1.15 !important;
        }
        .st-key-sl_live_bar .st-key-sl_btn_refresh_now button {
            height: 30px !important;
            min-height: 30px !important;
            padding: 0 11px !important;
            border-radius: 5px !important;
            background: #141418 !important;
            border: 1px solid #2e2e35 !important;
            color: #f4f3ee !important;
            font-family: 'IBM Plex Sans', sans-serif !important;
            font-size: 0.76rem !important;
            font-weight: 600 !important;
            box-shadow: none !important;
        }
        .st-key-sl_live_bar .st-key-sl_btn_refresh_now button:hover {
            border-color: rgba(216, 163, 72, 0.56) !important;
            background: rgba(216, 163, 72, 0.10) !important;
            color: #e7bc6a !important;
        }
        @media (max-width: 780px) {
            .st-key-sl_live_bar {
                margin: 2px 0 10px 0 !important;
                padding: 8px 10px !important;
            }
            .st-key-sl_live_bar [data-testid="stHorizontalBlock"] {
                display: grid !important;
                grid-template-columns: 1fr auto !important;
                row-gap: 7px !important;
                column-gap: 8px !important;
                align-items: center !important;
            }
            .st-key-sl_live_bar [data-testid="stHorizontalBlock"] > div:nth-child(1) {
                grid-column: 1 / -1 !important;
                width: 100% !important;
            }
            .st-key-sl_live_bar [data-testid="stHorizontalBlock"] > div:nth-child(2),
            .st-key-sl_live_bar [data-testid="stHorizontalBlock"] > div:nth-child(3) {
                width: auto !important;
                min-width: 0 !important;
            }
            .st-key-sl_live_bar div[data-testid="stToggle"],
            .st-key-sl_live_bar div[data-testid="stCheckbox"] {
                justify-content: flex-start !important;
            }
        }
        </style>
        """
    )


def _on_toggle_auto_5m() -> None:
    """Callback ejecutado ANTES del rerun para evitar st.rerun() a mitad de script (preserva todos los widgets de la vista)."""
    if not esta_mercado_bme_abierto():
        st.session_state["sl_auto_refresh_on"] = False
        st.session_state["sl_live_toggle_auto"] = False
        return
    nuevo = bool(st.session_state.get("sl_live_toggle_auto", False))
    st.session_state["sl_auto_refresh_on"] = nuevo
    st.session_state["sl_auto_refresh_paused"] = False
    if nuevo:
        now_m = time.monotonic()
        st.session_state["sl_auto_refresh_started_ts"] = now_m
        st.session_state["sl_auto_refresh_last_tick_ts"] = now_m


def _on_click_refresh_now() -> None:
    """Callback ejecutado ANTES del rerun para refrescar cachés sin cortar la ejecución de la página."""
    ok_ref, msg_ref = refrescar_precios_ahora()
    if ok_ref:
        st.session_state["sl_auto_refresh_last_tick_ts"] = time.monotonic()
        # Si el botón estaba montado dentro del fragmento 5m, pedir rerun completo al fragmento
        if st.session_state.get("sl_auto_refresh_on"):
            st.session_state["_sl_live_need_app_rerun"] = True
    else:
        st.session_state["_sl_live_toast"] = msg_ref


def _render_contenido_barra(mercado_abierto: bool) -> None:
    hora_str = obtener_hora_actualizacion_str()
    auto_on = bool(st.session_state.get("sl_auto_refresh_on", False)) and mercado_abierto
    pausado_nota = bool(st.session_state.get("sl_auto_refresh_paused", False))

    if "sl_live_toggle_auto" not in st.session_state:
        st.session_state["sl_live_toggle_auto"] = auto_on
    elif not mercado_abierto and st.session_state.get("sl_live_toggle_auto"):
        st.session_state["sl_live_toggle_auto"] = False

    toast_pend = st.session_state.pop("_sl_live_toast", None)
    if toast_pend:
        st.toast(toast_pend)

    min_restantes = None
    if auto_on:
        started_ts = float(st.session_state.get("sl_auto_refresh_started_ts") or time.monotonic())
        rest_s = max(0.0, _AUTO_REFRESH_MAX_DURATION_S - (time.monotonic() - started_ts))
        min_restantes = max(1, int((rest_s + 59) // 60))

    dot_cls = "sl-live-dot-open" if mercado_abierto else "sl-live-dot-closed"
    mkt_txt = "BME abierto" if mercado_abierto else "BME cerrado"
    extra_html = ""
    if auto_on and min_restantes is not None:
        extra_html = f'<span style="color:#3fb984;font-size:0.72rem;font-weight:600;">· En directo ({min_restantes} min)</span>'
    elif pausado_nota and mercado_abierto:
        extra_html = '<span class="sl-live-pause-note">· Auto-pausado tras 60 min</span>'

    with st.container(key="sl_live_bar"):
        c_info, c_auto, c_btn = st.columns([3.2, 1.35, 0.95], vertical_alignment="center")
        with c_info:
            st.markdown(
                f'<div class="sl-live-status">'
                f'<span class="sl-live-dot {dot_cls}"></span>'
                f'<span class="sl-live-mkt">{mkt_txt}</span>'
                f'<span class="sl-live-time">Actualizado {hora_str}</span>'
                f'{extra_html}'
                f'</div>',
                unsafe_allow_html=True,
            )
        with c_auto:
            st.toggle(
                "Auto 5 min",
                key="sl_live_toggle_auto",
                on_change=_on_toggle_auto_5m,
                disabled=not mercado_abierto,
                help=(
                    "Actualiza cotizaciones automáticamente cada 5 min durante horario BME "
                    "(L–V 09:00–17:45) sin recargar la página. Se pausa solo a los 60 min."
                ),
            )
        with c_btn:
            st.button(
                "↻ Actualizar",
                key="sl_btn_refresh_now",
                on_click=_on_click_refresh_now,
                use_container_width=True,
                help="Refresca las cotizaciones del mercado sin recargar la página entera (F5).",
            )


@st.fragment(run_every=_AUTO_REFRESH_INTERVAL_S)
def _barra_live_con_temporizador_5m() -> None:
    """
    Fragmento activo ÚNICAMENTE cuando el usuario enciende `Auto 5 min` en horario BME.
    Al cumplirse los 5 min, solicita un rerun in-place por WebSocket (sin F5 ni recarga HTML)
    y se auto-pausa limpiamente al llegar a 60 min o al cerrar el mercado.
    """
    # Si el usuario acaba de apagar `Auto 5 min` desde dentro del fragmento, desmontar el temporizador
    if not st.session_state.get("sl_auto_refresh_on", False):
        st.rerun(scope="app")
        return

    # Si el usuario pulsó `↻ Actualizar` mientras el fragmento estaba montado, refrescar la vista entera
    if st.session_state.pop("_sl_live_need_app_rerun", False):
        st.rerun(scope="app")
        return

    mercado_abierto = esta_mercado_bme_abierto()
    now_m = time.monotonic()
    started_ts = float(st.session_state.get("sl_auto_refresh_started_ts") or now_m)
    last_tick_ts = float(st.session_state.get("sl_auto_refresh_last_tick_ts") or now_m)

    # Auto-apagado si cerró el mercado o pasaron 60 minutos
    if not mercado_abierto:
        st.session_state["sl_auto_refresh_on"] = False
        st.session_state["sl_live_toggle_auto"] = False
        st.rerun(scope="app")
        return

    if (now_m - started_ts) >= _AUTO_REFRESH_MAX_DURATION_S:
        st.session_state["sl_auto_refresh_on"] = False
        st.session_state["sl_live_toggle_auto"] = False
        st.session_state["sl_auto_refresh_paused"] = True
        st.rerun(scope="app")
        return

    # Si han pasado >= 4 min 30 s desde el último tick, ejecutar refresco in-place
    if (now_m - last_tick_ts) >= (_AUTO_REFRESH_INTERVAL_S - 30):
        st.session_state["sl_auto_refresh_last_tick_ts"] = now_m
        marcar_actualizacion_precios()
        st.rerun(scope="app")
        return

    _render_contenido_barra(mercado_abierto=True)


def render_barra_actualizacion_live(vista_actual: str) -> None:
    """
    Punto de entrada llamado desde app.py justo debajo de la TopBar.
    - Solo se muestra en vistas de cotizaciones (Dashboard, Empresas, Ranking, Watchlist, Mi Cartera).
    - Si `Auto 5 min` está apagado (por defecto) o el mercado BME está cerrado, NO monta
      ningún temporizador (0 WebSocket ticks, 0 consumo en Cloud Run).
    """
    if vista_actual not in _VISTAS_CON_BARRA_LIVE:
        return

    _inyectar_css_barra_live()
    mercado_abierto = esta_mercado_bme_abierto()

    if not mercado_abierto and st.session_state.get("sl_auto_refresh_on"):
        st.session_state["sl_auto_refresh_on"] = False
        st.session_state["sl_live_toggle_auto"] = False

    if mercado_abierto and st.session_state.get("sl_auto_refresh_on"):
        _barra_live_con_temporizador_5m()
    else:
        _render_contenido_barra(mercado_abierto=mercado_abierto)
