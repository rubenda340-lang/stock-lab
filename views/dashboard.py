import html as _html
import streamlit as st
from database import (
    query_all,
    query_val,
    obtener_watchlist,
    calcular_posiciones_abiertas_filtradas,
    calcular_liquidez_filtrada,
    get_connection,
    obtener_empresas_disponibles,
)
import market_data
import pandas as pd
import os
import time
import datetime as _dt
import concurrent.futures
from services.alert_engine import obtener_alertas
from services.data_provider import get_intraday_variation, get_price_batch
from components.stock_chart import render_stock_chart

# ═══════════════════════════════════════════════════════════════════
# CF-013: Sincronización de eventos desacoplada del Dashboard.
# Las funciones sincronizar_eventos_db() y obtener_eventos_db()
# ahora residen en services/event_sync.py y se ejecutan globalmente
# desde app.py al inicio de cada sesión.
# ═══════════════════════════════════════════════════════════════════
from services.event_sync import sincronizar_eventos_db, obtener_eventos_db


@st.cache_data(ttl=300, show_spinner=False)
def obtener_variaciones_rapidas(mercado: str = None) -> list:
    """
    Función RÁPIDA: descarga solo precios y calcula variaciones diarias.
    Usa ThreadPoolExecutor con get_intraday_variation de data_provider en paralelo para obtener la 
    variación intradía exacta en tiempo real, con fallback a get_price_batch
    únicamente para los tickers fallidos.
    """
    try:
        if mercado:
            empresas_rows = query_all(
                "SELECT ticker, nombre, es_ibex35 FROM empresas WHERE activa = 1 AND mercado = ? ORDER BY nombre",
                (mercado,)
            )
        else:
            empresas_rows = query_all(
                "SELECT ticker, nombre, es_ibex35 FROM empresas WHERE activa = 1 ORDER BY nombre"
            )
        if not empresas_rows:
            return []

        tickers_tupla = tuple(emp["ticker"].strip().upper() for emp in empresas_rows)

        # 1. Cargar variación en tiempo real en paralelo para todos los tickers (vía data_provider)
        variaciones_dict = {}
        def fetch_ticker_var(ticker):
            try:
                p, v = get_intraday_variation(ticker)
                if p and p > 0:
                    return ticker, p, v
                return ticker, None, None
            except Exception:
                return ticker, None, None

        with concurrent.futures.ThreadPoolExecutor(max_workers=15) as executor:
            futures = {executor.submit(fetch_ticker_var, t): t for t in tickers_tupla}
            for future in concurrent.futures.as_completed(futures):
                try:
                    ticker, p, v = future.result(timeout=6)
                    if p is not None and v is not None:
                        variaciones_dict[ticker] = (p, v)
                except Exception:
                    pass

        # 2. Identificar tickers que no se pudieron obtener por tiempo real (fast_info)
        tickers_fallidos = [t for t in tickers_tupla if t not in variaciones_dict]

        # 3. Descargar histórico batch únicamente como fallback para los tickers fallidos
        datos_mercado = pd.DataFrame()
        if tickers_fallidos:
            datos_mercado = get_price_batch(tuple(tickers_fallidos))

        datos_variacion: list = []
        for emp in empresas_rows:
            ticker = emp["ticker"].strip().upper()
            precio_actual = 0.0
            variacion = 0.0
            encontrado = False

            # 1. Intentar usar la variación intradía en tiempo real obtenida
            if ticker in variaciones_dict:
                precio_actual, variacion = variaciones_dict[ticker]
                encontrado = True

            # 2. Fallback a datos del batch histórico (solo si falló tiempo real)
            if not encontrado and not datos_mercado.empty:
                try:
                    if isinstance(datos_mercado.columns, pd.MultiIndex):
                        if ticker in datos_mercado.columns.get_level_values(0):
                            df_ticker = datos_mercado[ticker]
                            p_rec, v_rec = get_intraday_variation(ticker, df_historico=df_ticker)
                            if p_rec > 0:
                                precio_actual = p_rec
                                variacion = v_rec
                                encontrado = True
                    else:
                        if 'Close' in datos_mercado.columns:
                            p_rec, v_rec = get_intraday_variation(ticker, df_historico=datos_mercado)
                            if p_rec > 0:
                                precio_actual = p_rec
                                variacion = v_rec
                                encontrado = True
                except Exception:
                    pass

            if encontrado:
                datos_variacion.append({
                    "nombre": emp["nombre"],
                    "ticker": ticker,
                    "precio": precio_actual,
                    "variacion": variacion,
                    "score_calidad": 0.0,
                    "score_oportunidad": 0.0,
                    "es_ibex35": int(emp.get("es_ibex35") or 0),
                    "moneda": "EUR",
                })
        return datos_variacion
    except Exception as e:
        print(f"Error en obtener_variaciones_rapidas: {e}")
        return []


@st.cache_data(ttl=300, show_spinner=False)
def obtener_datos_pulso_mercado(mercado: str = None) -> list:
    """
    Función COMPLETA: precio + variación + scores de calidad/oportunidad.
    TTL 5 min alineado con cotizaciones (los fundamentales siguen cacheados 12 h en ranking.py).
    Usada por: Pulso del Mercado (Ganadoras, Perdedoras, Oportunidad, Calidad).
    """
    try:
        if mercado:
            empresas_rows = query_all(
                "SELECT ticker, nombre, sector, es_ibex35 FROM empresas WHERE activa = 1 AND mercado = ? ORDER BY nombre",
                (mercado,)
            )
        else:
            empresas_rows = query_all(
                "SELECT ticker, nombre, sector, es_ibex35 FROM empresas WHERE activa = 1 ORDER BY nombre"
            )
        if not empresas_rows:
            return []

        tickers_tupla = tuple(emp["ticker"].strip().upper() for emp in empresas_rows)

        # La carga de fundamentales está cacheada 12h en ranking.py
        from views.ranking import cargar_todos_los_fundamentales_en_paralelo, calcular_score_stocklab_v7
        # Convertir a lista para la firma de cargar_todos_los_fundamentales_en_paralelo
        diccionario_fundamentales = cargar_todos_los_fundamentales_en_paralelo(list(tickers_tupla))
        datos_mercado = get_price_batch(tickers_tupla)

        datos_variacion: list = []
        if not datos_mercado.empty:
            es_multi = isinstance(datos_mercado.columns, pd.MultiIndex)
            for emp in empresas_rows:
                ticker = emp["ticker"].strip().upper()
                if es_multi:
                    if ticker not in datos_mercado.columns.get_level_values(0):
                        continue
                    df_ticker = datos_mercado[ticker]
                elif len(empresas_rows) == 1:
                    df_ticker = datos_mercado
                else:
                    continue
                if df_ticker.empty or 'Close' not in df_ticker.columns or df_ticker['Close'].isnull().all():
                    continue
                
                precios = df_ticker['Close'].dropna()
                info_f = diccionario_fundamentales.get(ticker, {})

                # Contrato Intradía SSOT: Precio actual y variación respecto a cierre anterior
                precio_actual, variacion = get_intraday_variation(
                    ticker=ticker,
                    df_historico=df_ticker,
                    fundamentales=info_f
                )

                score_v7  = calcular_score_stocklab_v7(
                    df_historico=df_ticker,
                    info=info_f,
                    variacion_diaria=variacion,
                    sector=emp.get("sector", "")
                )
                datos_variacion.append({
                    "nombre": emp["nombre"],
                    "ticker": ticker,
                    "precio": precio_actual,
                    "variacion": variacion,
                    "score_calidad":      score_v7.get('calidad',      0.0),
                    "score_oportunidad":  score_v7.get('oportunidad',  0.0),
                    "es_ibex35":          int(emp.get("es_ibex35") or 0),
                    "moneda": "EUR",
                })
        return datos_variacion
    except Exception as e:
        print(f"Error al obtener el pulso del mercado: {e}")
        return []


def _fmt_price_dash(precio) -> str:
    """Formatea un precio adaptando decimales para evitar truncar penny stocks (<1 EUR) a 0.00."""
    try:
        pf = float(precio)
    except (TypeError, ValueError):
        return "—"
    dec = 4 if abs(pf) < 1.0 else 2
    return f"{pf:.{dec}f}"


def render_mini_list_row(row, metric_type):
    """Render a single asset row as a Flexbox HTML div — no fixed height."""
    ticker_limpio = _html.escape(str(row['ticker']).replace('.MC', ''))
    nombre_raw = str(row['nombre'] or '')
    nombre_limpio = nombre_raw[:14] + ".." if len(nombre_raw) > 16 else nombre_raw
    nombre_limpio_esc = _html.escape(nombre_limpio)
    nombre_title_esc = _html.escape(nombre_raw)

    precio_txt = _fmt_price_dash(row['precio'])

    if metric_type == 'variacion':
        val = row['variacion']
        signo = "+" if val >= 0 else ""
        color_badge = "#34d399" if val >= 0 else "#f87171"
        bg_badge = "rgba(16, 185, 129, 0.12)" if val >= 0 else "rgba(239, 68, 68, 0.12)"
        texto_badge = f"{signo}{val:.2f}%"
    elif metric_type == 'oportunidad':
        val = row['score_oportunidad']
        color_badge = "#38bdf8"
        bg_badge = "rgba(56, 189, 248, 0.10)"
        texto_badge = f"{val:.1f}"
    else:  # calidad
        val = row['score_calidad']
        color_badge = "#f59e0b"
        bg_badge = "rgba(245, 158, 11, 0.10)"
        texto_badge = f"{val:.1f}"

    # Build clean, single-line HTML — no leading whitespace that Streamlit could emit as stray text
    return (
        f'<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 0;margin:0;">'
        f'<div style="display:flex;flex-direction:column;gap:3px;overflow:hidden;min-width:0;flex:1;">'
        f'<span style="font-family:\'Inter\',sans-serif;font-weight:700;font-size:0.82rem;color:#e8ecf1;line-height:1.2;'
        f'white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">'
        f'{ticker_limpio}</span>'
        f'<span style="font-family:\'Inter\',sans-serif;font-size:0.71rem;color:#8c9ba5;line-height:1.2;'
        f'white-space:nowrap;text-overflow:ellipsis;overflow:hidden;" title="{nombre_title_esc}">'
        f'{nombre_limpio_esc}</span>'
        f'</div>'
        f'<div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">'
        f'<span style="font-family:\'JetBrains Mono\',monospace;font-weight:500;font-size:0.76rem;color:#94a3b8;white-space:nowrap;">'
        f'{precio_txt}</span>'
        f'<span style="background:{bg_badge};color:{color_badge};font-family:\'JetBrains Mono\',monospace;'
        f'font-weight:700;font-size:0.70rem;padding:2px 6px;border-radius:4px;min-width:50px;text-align:right;white-space:nowrap;">'
        f'{texto_badge}</span>'
        f'</div>'
        f'</div>'
    )

def show():
    # ── CSS Premium Institucional — Unified StockLab Design System (st.html = 0px layout box) ────
    st.html("""
<style>
    /* ═══════════════════════════════════════════════════════════════════
       🎨 STOCKLAB DASHBOARD — Premium Dark Trading Terminal Theme
       Unified with Mi Cartera V2, Ranking & Watchlist Design System
       Inspired by TradingView Pro / Binance / Bloomberg Terminal
       ═══════════════════════════════════════════════════════════════════ */

    /* ── Google Font: cargada centralizadamente en app.py ──────────── */

    /* ── Keyframe Animations ────────────────────────────────────────── */
    @keyframes fade-in-up {
        0%   { opacity: 0; transform: translateY(6px); }
        100% { opacity: 1; transform: translateY(0); }
    }

    @keyframes gradient-shift {
        0%   { background-position: 0% 50%; }
        50%  { background-position: 100% 50%; }
        100% { background-position: 0% 50%; }
    }

    @keyframes glow-pulse {
        0%, 100% { box-shadow: none; }
        50%      { box-shadow: none; }
    }

    /* ── Global Foundation ──────────────────────────────────────────── */
    .block-container {
        padding-top: 1.6rem !important;
        padding-bottom: 3rem !important;
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif !important;
    }

    /* ── Custom Scrollbar ───────────────────────────────────────────── */
    ::-webkit-scrollbar {
        width: 6px !important;
        height: 6px !important;
    }
    ::-webkit-scrollbar-track {
        background: #0d121c !important;
        border-radius: 3px !important;
    }
    ::-webkit-scrollbar-thumb { background: rgba(148, 163, 184, 0.20) !important; border-radius: 999px !important; }
    ::-webkit-scrollbar-thumb:hover { background: rgba(148, 163, 184, 0.36) !important; }

    /* ═══════════════════════════════════════════════════════════════════
       ✍️ GRADIENT HEADINGS — Bloomberg Premium Typography
       ═══════════════════════════════════════════════════════════════════ */
    h1, .stMarkdown h1 {
        background: none !important;
        -webkit-background-clip: initial !important;
        -webkit-text-fill-color: initial !important;
        background-clip: initial !important;
        color: #f8fafc !important;
        font-family: 'Plus Jakarta Sans', 'Inter', sans-serif !important;
        font-weight: 800 !important;
        letter-spacing: -0.025em !important;
        text-shadow: none !important;
    }

    h2, .stMarkdown h2 {
        background: none !important;
        -webkit-background-clip: initial !important;
        -webkit-text-fill-color: initial !important;
        background-clip: initial !important;
        color: #f1f5f9 !important;
        font-family: 'Plus Jakarta Sans', 'Inter', sans-serif !important;
        font-weight: 700 !important;
        letter-spacing: -0.025em !important;
        text-shadow: none !important;
    }

    h3, .stMarkdown h3 {
        background: none !important;
        -webkit-background-clip: initial !important;
        -webkit-text-fill-color: initial !important;
        background-clip: initial !important;
        color: #e2e8f0 !important;
        font-family: 'Plus Jakarta Sans', 'Inter', sans-serif !important;
        font-weight: 600 !important;
        letter-spacing: -0.025em !important;
        text-shadow: none !important;
    }

    h5, .stMarkdown h5 {
        color: #f1f5f9 !important;
        font-family: 'Inter', sans-serif !important;
        font-weight: 700 !important;
    }

    /* ═══════════════════════════════════════════════════════════════════
       📊 TARJETAS KPI — Métricas con Brillo Neón Sutil
       ═══════════════════════════════════════════════════════════════════ */
    div[data-testid="stMetric"] {
        background: var(--sl-surface-glass) !important;
        border: 1px solid var(--sl-border-default) !important;
        border-radius: var(--sl-radius-lg) !important;
        padding: 20px 18px !important;
        transition: transform 240ms var(--sl-ease), border-color 240ms var(--sl-ease), box-shadow 240ms var(--sl-ease) !important;
        box-shadow: var(--sl-shadow-card) !important;
        animation: fade-in-up 0.24s var(--sl-ease) both !important;
        position: relative !important;
        overflow: hidden !important;
    }

    /* Subtle top accent line on KPI cards */
    div[data-testid="stMetric"]::before {
        content: "" !important;
        display: block !important;
        position: absolute !important;
        top: 0 !important;
        left: 18% !important;
        right: 18% !important;
        height: 1px !important;
        background: linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.55), transparent) !important;
        opacity: 0.65 !important;
        transition: opacity 240ms var(--sl-ease), left 240ms var(--sl-ease), right 240ms var(--sl-ease) !important;
    }

    div[data-testid="stMetric"]:hover {
        border-color: var(--sl-border-hover) !important;
        box-shadow: var(--sl-shadow-hover) !important;
        transform: translateY(-3px) !important;
    }

    div[data-testid="stMetric"]:hover::before {
        left: 8% !important;
        right: 8% !important;
        opacity: 1 !important;
    }

    div[data-testid="stMetric"] label {
        color: #78879c !important;
        font-size: 0.7rem !important;
        font-weight: 700 !important;
        text-transform: uppercase !important;
        letter-spacing: 1.2px !important;
        margin-bottom: 10px !important;
        font-family: 'Inter', sans-serif !important;
    }

    div[data-testid="stMetric"] div[data-testid="stMetricValue"] {
        color: #f1f5f9 !important;
        font-weight: 800 !important;
        font-size: 1.45rem !important;
        font-family: 'JetBrains Mono', 'Inter', monospace !important;
        margin-top: 6px !important;
        letter-spacing: -0.5px !important;
        text-shadow: none !important;
    }

    div[data-testid="stMetric"] div[data-testid="stMetricDelta"] {
        font-size: 0.85rem !important;
        font-weight: 700 !important;
        margin-top: 6px !important;
        font-family: 'JetBrains Mono', monospace !important;
    }

    /* Positive delta */
    div[data-testid="stMetric"] div[data-testid="stMetricDelta"][style*="color: rgb(9, 171, 59)"],
    div[data-testid="stMetric"] div[data-testid="stMetricDelta"] svg[style*="fill: rgb(9, 171, 59)"] {
        filter: none !important;
    }

    /* Negative delta */
    div[data-testid="stMetric"] div[data-testid="stMetricDelta"][style*="color: rgb(255, 43, 43)"],
    div[data-testid="stMetric"] div[data-testid="stMetricDelta"] svg[style*="fill: rgb(255, 43, 43)"] {
        filter: none !important;
    }

    /* ═══════════════════════════════════════════════════════════════════
       📈 CHART CONTAINERS — Seamless Graph Integration
       ═══════════════════════════════════════════════════════════════════ */

    /* Plotly chart wrapper */
    div[data-testid="stPlotlyChart"] {
        background: linear-gradient(180deg, #131a29 0%, #101623 100%) !important;
        border: 1px solid rgba(148, 163, 184, 0.12) !important;
        border-radius: 14px !important;
        padding: 8px !important;
        transition: all 0.3s ease !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.24), 0 8px 24px -8px rgba(0, 0, 0, 0.34), inset 0 1px 0 rgba(255, 255, 255, 0.04) !important;
        overflow: hidden !important;
    }

    div[data-testid="stPlotlyChart"]:hover {
        border-color: rgba(56, 189, 248, 0.18) !important;
        box-shadow: 0 6px 24px rgba(0, 0, 0, 0.4) !important;
    }

    /* Altair / VegaLite chart wrapper */
    div[data-testid="stVegaLiteChart"] {
        background: linear-gradient(180deg, #131a29 0%, #101623 100%) !important;
        border: 1px solid rgba(148, 163, 184, 0.12) !important;
        border-radius: 14px !important;
        padding: 16px !important;
        transition: all 0.3s ease !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.24), 0 8px 24px -8px rgba(0, 0, 0, 0.34), inset 0 1px 0 rgba(255, 255, 255, 0.04) !important;
    }

    div[data-testid="stVegaLiteChart"]:hover {
        border-color: rgba(56, 189, 248, 0.18) !important;
        box-shadow: 0 4px 20px rgba(0, 0, 0, 0.3) !important;
    }

    /* ═══════════════════════════════════════════════════════════════════
       📦 CONTAINERS — Glassmorphic Panels (Destacadas sidebar)
       ═══════════════════════════════════════════════════════════════════ */
    div[data-testid="stVerticalBlock"] > div[data-testid="stVerticalBlockBorderWrapper"] {
        background: linear-gradient(180deg, #131a29 0%, #101623 100%) !important;
        border: 1px solid rgba(148, 163, 184, 0.12) !important;
        border-radius: 14px !important;
        padding: 12px 14px !important;
        transition: all 0.35s cubic-bezier(0.25, 0.46, 0.45, 0.94) !important;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.24), 0 8px 24px -8px rgba(0, 0, 0, 0.34), inset 0 1px 0 rgba(255, 255, 255, 0.04) !important;
        position: relative !important;
        overflow: hidden !important;
    }

    div[data-testid="stVerticalBlock"] > div[data-testid="stVerticalBlockBorderWrapper"]::before { display: none !important; }

    div[data-testid="stVerticalBlock"] > div[data-testid="stVerticalBlockBorderWrapper"]:hover {
        border-color: rgba(56, 189, 248, 0.28) !important;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.32), 0 12px 28px -10px rgba(0, 0, 0, 0.42), inset 0 1px 0 rgba(255, 255, 255, 0.05) !important;
        transform: translateY(-2px) !important;
    }

    div[data-testid="stVerticalBlock"] > div[data-testid="stVerticalBlockBorderWrapper"]:hover::before { display: none !important; }

    /* ═══════════════════════════════════════════════════════════════════
       🔀 SEGMENTED CONTROL — Period Toggle (1D, 5D, 1M, 6M, YTD, 5Y)
       ═══════════════════════════════════════════════════════════════════ */
    div[data-testid="stSegmentedControl"] button {
        background: var(--sl-bg-sunken) !important;
        border: 1px solid var(--sl-border-default) !important;
        color: var(--sl-text-secondary) !important;
        font-weight: 600 !important;
        font-family: var(--sl-font-mono) !important;
        transition: all 200ms var(--sl-ease) !important;
        border-radius: 8px !important;
        font-size: 0.78rem !important;
        padding: 5px 11px !important;
        white-space: nowrap !important;
    }

    div[data-testid="stSegmentedControl"] button:hover {
        background: rgba(56, 189, 248, 0.09) !important;
        color: #f8fafc !important;
        border-color: rgba(56, 189, 248, 0.32) !important;
    }

    div[data-testid="stSegmentedControl"] button[aria-checked="true"],
    div[data-testid="stSegmentedControl"] button[aria-pressed="true"],
    div[data-testid="stSegmentedControl"] button[kind="segmented_controlActive"] {
        background: linear-gradient(135deg, rgba(56, 189, 248, 0.20), rgba(99, 102, 241, 0.14)) !important;
        border-color: rgba(56, 189, 248, 0.50) !important;
        color: #7dd3fc !important;
        box-shadow: 0 0 16px -4px rgba(56, 189, 248, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.12) !important;
    }

    /* Align segmented controls inside headers flush-right on a single crisp row (Streamlit 1.58 stButtonGroup) */
    .st-key-periodo_ibex_dashboard,
    .st-key-dash_filtro_alertas,
    div[data-testid="stElementContainer"]:has(div[data-testid="stButtonGroup"]),
    div[data-testid="stElementContainer"]:has(div[data-testid="stSegmentedControl"]),
    div[data-testid="stSegmentedControl"] {
        display: flex !important;
        justify-content: flex-end !important;
        width: 100% !important;
    }
    .st-key-periodo_ibex_dashboard > div,
    .st-key-dash_filtro_alertas > div,
    div[data-testid="stButtonGroup"],
    div[data-testid="stSegmentedControl"] > div,
    div[data-testid="stSegmentedControl"] [data-baseweb="button-group"] {
        display: flex !important;
        flex-wrap: nowrap !important;
        justify-content: flex-end !important;
        margin-left: auto !important;
        width: auto !important;
        gap: 4px !important;
    }

    /* Cabecera compacta Dashboard + selector de Mercado alineado al mismo Y exacto que el resto de áreas */
    .st-key-dash_header_row,
    .st-key-dash_header_row [data-testid="stVerticalBlock"],
    .st-key-dash_header_row [data-testid="stHorizontalBlock"],
    .st-key-dash_header_row [data-testid="stColumn"] {
        padding-top: 0 !important;
        margin-top: 0 !important;
    }
    .st-key-dash_header_row .sl-page-header {
        margin: 0 !important;
        padding: 0.3rem 0 0 !important;
        border-bottom: none !important;
    }
    .st-key-dash_header_row .sl-page-header::after {
        display: none !important;
    }
    .st-key-dash_header_row [data-testid="stHorizontalBlock"] {
        position: relative !important;
        border-bottom: 1px solid var(--sl-border-default) !important;
        padding-bottom: 1.15rem !important;
        margin-bottom: 0.65rem !important;
    }
    .st-key-dash_header_row [data-testid="stHorizontalBlock"]::after {
        content: "";
        position: absolute;
        bottom: -1px;
        left: 0;
        width: 4rem;
        height: 2px;
        border-radius: 999px;
        background: linear-gradient(90deg, var(--sl-accent-bright), var(--sl-accent), var(--sl-accent-deep));
        box-shadow: 0 0 14px rgba(56, 189, 248, 0.65);
    }
    .st-key-dash_header_row div[data-testid="stSelectbox"] {
        margin-top: 5px !important;
        margin-bottom: 0 !important;
    }
    section[data-testid="stMain"] .st-key-dash_header_row div[data-testid="stSelectbox"] label[data-testid="stWidgetLabel"],
    section[data-testid="stMain"] .st-key-dash_header_row .stSelectbox label {
        display: none !important;
        min-height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }
    .st-key-dash_header_row div[data-testid="stSelectbox"] [data-baseweb="select"] > div {
        min-height: 38px !important;
        border-color: rgba(56, 189, 248, 0.28) !important;
        border-radius: 10px !important;
        box-shadow: 0 4px 16px rgba(2, 6, 23, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.04) !important;
    }

    /* Alineación vertical exacta de cabeceras y simetría total de separadores en Dashboard */
    section[data-testid="stMain"] .st-key-stocklab_page_Dashboard .sl-kpi-grid {
        margin: 1rem 0 0 !important;
    }
    section[data-testid="stMain"] .st-key-stocklab_page_Dashboard .sl-kpi-card {
        display: flex !important;
        flex-direction: column !important;
        justify-content: center !important;
        align-items: center !important;
    }
    section[data-testid="stMain"] .st-key-stocklab_page_Dashboard .sl-section-title {
        margin-top: 0 !important;
        margin-bottom: 0.35rem !important;
    }
    .st-key-dash_alertas_hdr_row {
        margin-top: -4px !important;
        margin-bottom: -2px !important;
    }
    section[data-testid="stMain"] .st-key-dash_alertas_hdr_row .sl-section-title {
        margin-top: 0 !important;
        margin-bottom: 0 !important;
    }
    .dash-alert-list {
        display: flex;
        flex-direction: column;
        gap: 12px;
        margin: 0;
    }

    /* ═══════════════════════════════════════════════════════════════════
       📝 FORM INPUTS / SELECTS — Heredados del sistema global (app.py V241)
       ═══════════════════════════════════════════════════════════════════ */

    [data-baseweb="menu"] {
        background-color: #111723 !important;
    }

    [data-baseweb="menu"] li {
        color: #cbd5e1 !important;
        transition: all 0.2s ease !important;
        font-family: 'Inter', sans-serif !important;
    }

    [data-baseweb="menu"] li:hover {
        background-color: rgba(56, 189, 248, 0.08) !important;
        color: #38bdf8 !important;
    }

    /* Form & Selectbox label typography - 100% harmonized with Ranking, Cartera, Watchlist & Empresas */
    section[data-testid="stMain"] div[data-testid="stSelectbox"] label[data-testid="stWidgetLabel"],
    .stSelectbox label, .stMultiSelect label,
    div[data-testid="stNumberInput"] label,
    div[data-testid="stTextInput"] label,
    div[data-testid="stTextArea"] label,
    div[data-testid="stCheckbox"] label {
        min-height: 1.5rem !important;
        margin-bottom: 0.25rem !important;
        display: flex !important;
        align-items: center !important;
        font-family: 'Inter', sans-serif !important;
        font-size: 0.76rem !important;
        font-weight: 600 !important;
        color: #94a3b8 !important;
        letter-spacing: 0.05em !important;
        text-transform: uppercase !important;
    }

    section[data-testid="stMain"] div[data-testid="stSelectbox"] label[data-testid="stWidgetLabel"] p,
    .stSelectbox label p, .stMultiSelect label p,
    div[data-testid="stNumberInput"] label p,
    div[data-testid="stTextInput"] label p,
    div[data-testid="stTextArea"] label p,
    div[data-testid="stCheckbox"] label p {
        font-family: 'Inter', sans-serif !important;
        font-size: 0.76rem !important;
        font-weight: 600 !important;
        color: #94a3b8 !important;
        letter-spacing: 0.05em !important;
        text-transform: uppercase !important;
        margin: 0 !important;
        line-height: 1.4 !important;
    }

    /* ═══════════════════════════════════════════════════════════════════
       🔔 ALERTS — Neon-Tinted Notifications
       ═══════════════════════════════════════════════════════════════════ */
    div[data-testid="stAlert"] {
        border-radius: 12px !important;
        font-family: 'Inter', sans-serif !important;
        font-weight: 500 !important;
    }

    div[role="alert"]:has(> div > .stAlertContentInfo),
    .stAlert[data-baseweb="notification"][kind="info"] {
        background: linear-gradient(135deg, rgba(56, 189, 248, 0.06), rgba(56, 189, 248, 0.02)) !important;
        border-left: 4px solid #38bdf8 !important;
        border-radius: 0 12px 12px 0 !important;
        box-shadow: 0 2px 12px rgba(0, 0, 0, 0.2) !important;
    }

    div[role="alert"]:has(> div > .stAlertContentSuccess),
    .stAlert[data-baseweb="notification"][kind="positive"] {
        background: linear-gradient(135deg, rgba(16, 185, 129, 0.06), rgba(16, 185, 129, 0.02)) !important;
        border-left: 4px solid #10b981 !important;
        border-radius: 0 12px 12px 0 !important;
    }

    div[role="alert"]:has(> div > .stAlertContentWarning),
    .stAlert[data-baseweb="notification"][kind="warning"] {
        background: linear-gradient(135deg, rgba(245, 158, 11, 0.06), rgba(245, 158, 11, 0.02)) !important;
        border-left: 4px solid #f59e0b !important;
        border-radius: 0 12px 12px 0 !important;
    }

    div[role="alert"]:has(> div > .stAlertContentError),
    .stAlert[data-baseweb="notification"][kind="negative"] {
        background: linear-gradient(135deg, rgba(239, 68, 68, 0.06), rgba(239, 68, 68, 0.02)) !important;
        border-left: 4px solid #ef4444 !important;
        border-radius: 0 12px 12px 0 !important;
    }

    /* ── Separadores — Gradient Dividers ─────────────────────────────── */
    hr {
        border: none !important;
        height: 1px !important;
        background: linear-gradient(90deg, transparent, rgba(148, 163, 184, 0.16), transparent) !important;
        margin: 2rem 0 !important;
    }

    /* ═══════════════════════════════════════════════════════════════════
       🌐 GLOBAL TEXT & MISC — Typography Polish
       ═══════════════════════════════════════════════════════════════════ */
    .stMarkdown p {
        font-family: 'Inter', sans-serif !important;
    }

    .stMarkdown strong {
        color: #f1f5f9 !important;
    }

    /* Caption text polish */
    .stCaption, [data-testid="stCaptionContainer"] {
        color: #78879c !important;
        font-family: 'Inter', sans-serif !important;
    }

    /* Tooltip styling */
    div[data-testid="stTooltipContent"] {
        background-color: #182133 !important;
        border: 1px solid rgba(148, 163, 184, 0.12) !important;
        border-radius: 8px !important;
        color: #cbd5e1 !important;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.32), 0 12px 28px -10px rgba(0, 0, 0, 0.42), inset 0 1px 0 rgba(255, 255, 255, 0.05) !important;
    }

    /* ═══════════════════════════════════════════════════════════════════
       🖥️ RESPONSIVE — Smaller screens polish
       ═══════════════════════════════════════════════════════════════════ */
    @media (max-width: 768px) {
        div[data-testid="stMetric"] {
            padding: 16px 14px !important;
        }
        div[data-testid="stMetric"] div[data-testid="stMetricValue"] {
            font-size: 1.2rem !important;
        }
        section[data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.dash-panel) {
            row-gap: 14px !important;
        }
        section[data-testid="stMain"] [data-testid="stHorizontalBlock"]:has(.dash-panel) [data-testid="stMarkdownContainer"] {
            margin-bottom: 0 !important;
        }
        section[data-testid="stMain"] .dash-panel {
            margin-bottom: 0 !important;
        }
        .dash-hdr-sep {
            display: none !important;
        }
        .dash-hdr-sub {
            display: block !important;
            width: 100% !important;
            margin-left: 0 !important;
            margin-top: 2px !important;
        }
        /* En móvil, alinear a la izquierda la barra de rangos (1D..5Y) y filtros de alertas */
        .st-key-periodo_ibex_dashboard,
        .st-key-dash_filtro_alertas,
        div[data-testid="stElementContainer"]:has(div[data-testid="stButtonGroup"]),
        div[data-testid="stElementContainer"]:has(div[data-testid="stSegmentedControl"]),
        div[data-testid="stSegmentedControl"] {
            justify-content: flex-start !important;
        }
        .st-key-periodo_ibex_dashboard > div,
        .st-key-dash_filtro_alertas > div,
        div[data-testid="stButtonGroup"],
        div[data-testid="stSegmentedControl"] > div,
        div[data-testid="stSegmentedControl"] [data-baseweb="button-group"] {
            justify-content: flex-start !important;
            margin-left: 0 !important;
            margin-right: auto !important;
        }
        .st-key-dash_alertas_hdr_row {
            margin-bottom: 4px !important;
        }
        .dash-agenda-row {
            flex-direction: column !important;
            align-items: stretch !important;
            gap: 10px !important;
            padding: 14px 16px !important;
        }
        .dash-agenda-right {
            justify-content: flex-start !important;
            padding-left: 64px !important;
        }
        .st-key-dash_ibex_panel {
            padding: 14px 12px 6px !important;
        }
        .dash-ibex-sep {
            display: none !important;
        }
    }

    /* Panel glassmorphic protagonista para la gráfica del IBEX 35 (V254) */
    .st-key-dash_ibex_panel {
        position: relative !important;
        overflow: hidden !important;
        background:
            radial-gradient(ellipse 65% 40% at 50% -18%, rgba(56, 189, 248, 0.11), transparent 70%),
            var(--sl-surface-glass) !important;
        border: 1px solid var(--sl-border-default) !important;
        border-radius: var(--sl-radius-lg) !important;
        box-shadow: var(--sl-shadow-card) !important;
        padding: 18px 22px 10px !important;
        margin: 0 !important;
    }
    .st-key-dash_ibex_panel::before {
        content: "";
        position: absolute;
        top: 0;
        left: 14%;
        right: 14%;
        height: 1.5px;
        background: linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.48), transparent);
        opacity: 0.78;
        pointer-events: none;
    }

    /* Mini barra termómetro de Amplitud BME dentro del KPI 2 */
    .dash-breadth-bar {
        display: flex;
        align-items: stretch;
        gap: 2px;
        width: 100%;
        max-width: 176px;
        height: 5px;
        margin: 8px auto 5px;
        border-radius: 999px;
        overflow: hidden;
        background: rgba(148, 163, 184, 0.12);
    }
    .dash-kpi-delta-pill {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.76rem;
        font-weight: 700;
        padding: 2px 9px;
        border-radius: 999px;
        margin-top: 6px;
        letter-spacing: -0.01em;
    }

    /* Las listas y el monitor usan la misma superficie glassmorphic con acento semántico propio. */
    .dash-panel {
        --dash-accent: #38bdf8;
        position: relative;
        overflow: hidden;
        background:
            radial-gradient(ellipse 72% 48% at 50% -22%, color-mix(in srgb, var(--dash-accent) 13%, transparent), transparent 72%),
            var(--sl-surface-glass);
        border: 1px solid var(--sl-border-default);
        border-radius: var(--sl-radius-lg);
        box-shadow: var(--sl-shadow-card);
        box-sizing: border-box;
        padding: 17px 19px;
        min-width: 0;
        transition: transform 240ms var(--sl-ease), border-color 240ms var(--sl-ease), box-shadow 240ms var(--sl-ease);
    }
    .dash-panel::before {
        content: "";
        position: absolute;
        top: 0;
        left: 16%;
        right: 16%;
        height: 1.5px;
        background: linear-gradient(90deg, transparent, var(--dash-accent), transparent);
        opacity: 0.74;
        transition: opacity 240ms var(--sl-ease), left 240ms var(--sl-ease), right 240ms var(--sl-ease);
        pointer-events: none;
    }
    .dash-panel:hover {
        transform: translateY(-2px);
        border-color: color-mix(in srgb, var(--dash-accent) 42%, rgba(148, 163, 184, 0.22));
        box-shadow:
            0 8px 24px rgba(0, 0, 0, 0.40),
            0 0 26px -8px color-mix(in srgb, var(--dash-accent) 30%, transparent),
            inset 0 1px 0 rgba(255, 255, 255, 0.08);
    }
    .dash-panel:hover::before {
        left: 8%;
        right: 8%;
        opacity: 1;
    }
    .dash-panel-dot {
        width: 6px;
        height: 6px;
        border-radius: 50%;
        background: var(--dash-accent);
        box-shadow: 0 0 9px color-mix(in srgb, var(--dash-accent) 85%, transparent);
        display: inline-block;
        flex-shrink: 0;
    }
    /* Rejilla CSS simétrica de 4 columnas (misma altura exacta garantizada y alineación con .sl-kpi-grid) */
    .dash-card-grid {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: clamp(.75rem, 1.3vw, 1.15rem);
        align-items: stretch;
        width: 100%;
    }
    .dash-card-grid > .dash-panel {
        height: 100%;
        display: flex;
        flex-direction: column;
    }
    @media (max-width: 1080px) {
        .dash-card-grid {
            grid-template-columns: repeat(2, minmax(0, 1fr));
        }
    }
    @media (max-width: 640px) {
        .dash-card-grid {
            grid-template-columns: 1fr;
        }
    }
    .dash-summary-panel {
        min-height: 164px;
        height: 100%;
        display: flex;
        flex-direction: column;
    }
    .dash-panel-label {
        color: var(--sl-text-secondary);
        font: 700 0.72rem/1.4 var(--sl-font-body);
        letter-spacing: 0.085em;
        text-transform: uppercase;
        display: flex;
        align-items: center;
        gap: 6px;
        margin-bottom: 12px;
        padding-bottom: 8px;
        border-bottom: 1px solid var(--sl-border-subtle);
    }
    .active-counter-badge {
        font-family: 'JetBrains Mono', monospace !important;
        font-size: 0.72rem !important;
        font-weight: 700 !important;
        color: #38bdf8 !important;
        background: rgba(56, 189, 248, 0.08) !important;
        border: 1px solid rgba(56, 189, 248, 0.25) !important;
        border-radius: 6px !important;
        padding: 2px 8px !important;
        letter-spacing: 0.5px !important;
        margin-left: 6px !important;
    }

    /* ── Glowing Gradient Divider Line (100% simétrico arriba y abajo) ──── */
    .dash-divider {
        height: 1px;
        background: linear-gradient(90deg, transparent, rgba(148, 163, 184, 0.16), transparent);
        margin: 32px 0 32px !important;
    }

    /* ── Terminal Empty State Shell ──────────────────────────────────── */
    .dash-empty-shell {
        background: linear-gradient(180deg, #121826 0%, #0e1420 100%);
        border: 1px dashed rgba(148, 163, 184, 0.22);
        border-radius: 16px;
        padding: 36px 28px;
        text-align: center;
        margin: 0;
        position: relative;
        overflow: hidden;
    }
    .dash-empty-shell::before { display: none !important; }
    .dash-empty-icon {
        font-size: 2.2rem;
        margin-bottom: 10px;
    }
    .dash-empty-title {
        font-family: 'Inter', sans-serif;
        font-size: 1.05rem;
        font-weight: 700;
        color: #e2e8f0;
        margin-bottom: 6px;
    }
    .dash-empty-desc {
        font-family: 'Inter', sans-serif;
        font-size: 0.84rem;
        color: var(--sl-text-secondary);
        max-width: 480px;
        margin: 0 auto;
        line-height: 1.45;
    }

    /* ── Agenda Corporativa Institucional (Próximos Eventos V245) ─────── */
    .dash-agenda-shell {
        position: relative;
        overflow: hidden;
        background: var(--sl-surface-glass);
        border: 1px solid var(--sl-border-default);
        border-radius: var(--sl-radius-lg);
        box-shadow: var(--sl-shadow-card);
    }
    .dash-agenda-shell::before {
        content: "";
        position: absolute;
        top: 0;
        left: 16%;
        right: 16%;
        height: 1px;
        background: linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.40), transparent);
        opacity: 0.72;
        pointer-events: none;
    }
    .dash-agenda-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 18px;
        padding: 14px 22px;
        border-bottom: 1px solid rgba(148, 163, 184, 0.08);
        transition: background 180ms ease;
    }
    .dash-agenda-row:last-child {
        border-bottom: none;
    }
    .dash-agenda-row:hover {
        background: rgba(56, 189, 248, 0.045);
    }
    .dash-agenda-left {
        display: flex;
        align-items: center;
        gap: 16px;
        min-width: 0;
        flex: 1;
    }
    .dash-agenda-date {
        width: 48px;
        min-width: 48px;
        height: 48px;
        border-radius: 11px;
        background: linear-gradient(180deg, rgba(15, 23, 42, 0.94), rgba(10, 15, 28, 0.98));
        border: 1px solid rgba(148, 163, 184, 0.16);
        box-shadow: 0 4px 12px rgba(2, 6, 23, 0.36), inset 0 1px 0 rgba(255, 255, 255, 0.05);
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        flex-shrink: 0;
    }
    .dash-agenda-day {
        font-family: 'JetBrains Mono', monospace;
        font-size: 1.04rem;
        font-weight: 700;
        color: #f8fafc;
        line-height: 1.05;
        letter-spacing: -0.02em;
    }
    .dash-agenda-mon {
        font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
        font-size: 0.59rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.11em;
        color: #94a3b8;
        margin-top: 2px;
        line-height: 1;
    }
    .dash-agenda-main {
        min-width: 0;
        flex: 1;
    }
    .dash-agenda-title-line {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px 10px;
    }
    .dash-agenda-emp {
        font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
        font-size: 0.95rem;
        font-weight: 700;
        color: #f8fafc;
        letter-spacing: -0.015em;
    }
    .dash-agenda-cat {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        font-family: 'Inter', sans-serif;
        font-size: 0.67rem;
        font-weight: 600;
        letter-spacing: 0.04em;
        text-transform: uppercase;
        padding: 2px 8px;
        border-radius: 999px;
        white-space: nowrap;
    }
    .dash-agenda-desc {
        font-family: 'Inter', sans-serif;
        font-size: 0.82rem;
        color: #94a3b8;
        margin-top: 3px;
        line-height: 1.4;
    }
    .dash-agenda-right {
        display: flex;
        align-items: center;
        gap: 10px;
        flex-shrink: 0;
    }
    .dash-agenda-days {
        font-family: 'JetBrains Mono', monospace;
        font-size: 0.75rem;
        font-weight: 600;
        padding: 4px 10px;
        border-radius: 8px;
        min-width: 60px;
        text-align: center;
        white-space: nowrap;
    }
    .dash-agenda-imp {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        font-family: 'Inter', sans-serif;
        font-size: 0.73rem;
        font-weight: 600;
        padding: 4px 12px;
        border-radius: 999px;
        min-width: 76px;
        white-space: nowrap;
    }
    .dash-agenda-dot {
        width: 6px;
        height: 6px;
        border-radius: 50%;
        flex-shrink: 0;
    }
</style>
""")

    try:
        # ── Mercados disponibles (en V1: BME; preparado para V2 multimercado NYSE/NASDAQ) ──
        mercados_rows = query_all(
            "SELECT DISTINCT mercado FROM empresas WHERE mercado IS NOT NULL AND activa = 1 ORDER BY mercado"
        )
        mercados_db = [row["mercado"] for row in mercados_rows]
    except Exception as e:
        st.error(f"Error al conectar con la base de datos: {e}")
        return

    opciones_mercado = list(mercados_db)
    if st.session_state.get("dashboard_mercado_sel") not in opciones_mercado and opciones_mercado:
        st.session_state["dashboard_mercado_sel"] = opciones_mercado[0]

    # ── Cabecera institucional + Selector compacto de Mercado a la derecha ──
    with st.container(key="dash_header_row"):
        col_hdr_title, col_hdr_mkt = st.columns([4.1, 1.3], vertical_alignment="top")
        with col_hdr_title:
            st.html("""
            <div class="sl-page-header">
                <h1 class="sl-page-title">Dashboard</h1>
                <p class="sl-page-subtitle">Visión macroeconómica, pulso de mercado y métricas ejecutivas</p>
            </div>
            """)
        with col_hdr_mkt:
            if opciones_mercado:
                _mercado_labels = {
                    "BME": "BME · Bolsa Española",
                }
                mercado_sel = st.selectbox(
                    "MERCADO",
                    opciones_mercado,
                    key="dashboard_mercado_sel",
                    format_func=lambda m: _mercado_labels.get(m, m),
                    label_visibility="collapsed",
                )
            else:
                mercado_sel = None
                st.info("No hay mercados registrados todavía.")

    mercado_base_db = mercado_sel or "BME"
    _mercado_subtitulo = {
        "BME": "Bolsas y Mercados Españoles",
    }.get(mercado_sel, f"Mercado {mercado_sel}" if mercado_sel else "Bolsas y Mercados Españoles")

    # ── KPIs (visión unificada: Real + Simulada de un vistazo, sin selector extra) ──
    df_watchlist = pd.DataFrame()
    posiciones_real = []
    posiciones_sim = []
    liquidez_real = 0.0
    liquidez_sim = 0.0
    if mercado_sel:
        try:
            if mercado_sel == "IBEX 35":
                total_empresas = query_val(
                    "SELECT COUNT(*) FROM empresas WHERE mercado = 'BME' AND es_ibex35 = 1 AND activa = 1"
                )
            elif mercado_sel == "Mercado Continuo":
                total_empresas = query_val(
                    "SELECT COUNT(*) FROM empresas WHERE mercado = 'BME' AND COALESCE(es_ibex35, 0) = 0 AND activa = 1"
                )
            else:
                total_empresas = query_val(
                    "SELECT COUNT(*) FROM empresas WHERE mercado = ? AND activa = 1",
                    (mercado_sel,),
                )

            df_watchlist = obtener_watchlist()
            total_watchlist = len(df_watchlist)

            posiciones_real = calcular_posiciones_abiertas_filtradas("REAL") or []
            liquidez_real = float(calcular_liquidez_filtrada("REAL") or 0.0)
            posiciones_sim = calcular_posiciones_abiertas_filtradas("SIMULADA") or []
            liquidez_sim = float(calcular_liquidez_filtrada("SIMULADA") or 0.0)
            total_cartera = len(posiciones_real) + len(posiciones_sim)
        except Exception as e:
            st.error(f"Error al obtener estadísticas: {e}")
            total_empresas = 0
            total_watchlist = 0
            total_cartera = 0
    else:
        total_empresas = 0
        total_watchlist = 0
        total_cartera = 0

    # ═══════════════════════════════════════════════════════════════════
    # SINCRONIZACIÓN UNIFICADA DE MERCADO (1 sola lectura compartida por KPIs, IBEX y Pulso)
    # ═══════════════════════════════════════════════════════════════════
    with st.spinner("Sincronizando panel de mercado y cotizaciones en tiempo real..."):
        try:
            datos_universo = obtener_datos_pulso_mercado(mercado_base_db)
        except Exception:
            datos_universo = []

        if not datos_universo:
            try:
                datos_universo = obtener_variaciones_rapidas(mercado_base_db)
            except Exception:
                datos_universo = []

        if mercado_sel == "IBEX 35":
            datos_variacion = [d for d in datos_universo if int(d.get("es_ibex35") or 0) == 1]
        elif mercado_sel == "Mercado Continuo":
            datos_variacion = [d for d in datos_universo if int(d.get("es_ibex35") or 0) == 0]
        else:
            datos_variacion = datos_universo

        datos_mercado_ibex = {}
        try:
            datos_mercado_ibex = market_data.get_stock_data("^IBEX") or {}
        except Exception:
            datos_mercado_ibex = {}

    # ── Métricas vivas para KPI 1 (IBEX 35) y KPI 2 (Amplitud BME) ───────
    cant_cotizadas = len(datos_variacion) if datos_variacion else 0
    _n_suben = sum(1 for d in (datos_variacion or []) if float(d.get("variacion") or 0) > 0.05)
    _n_bajan = sum(1 for d in (datos_variacion or []) if float(d.get("variacion") or 0) < -0.05)
    _n_planas = max(0, cant_cotizadas - _n_suben - _n_bajan)

    _ibex_p_live = datos_mercado_ibex.get("precio_actual")
    _ibex_v_live = datos_mercado_ibex.get("variacion_diaria")
    if _ibex_v_live is None and _ibex_p_live is not None:
        _ibex_prev = datos_mercado_ibex.get("previous_close")
        if _ibex_prev and float(_ibex_prev) > 0:
            _ibex_v_live = ((float(_ibex_p_live) - float(_ibex_prev)) / float(_ibex_prev)) * 100.0

    if _ibex_p_live is not None and float(_ibex_p_live) > 0:
        _ibex_kpi_val = f"{float(_ibex_p_live):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    else:
        _ibex_kpi_val = _html.escape(str(mercado_sel or "BME"))

    if _ibex_v_live is not None:
        _ibex_vf = float(_ibex_v_live)
        _ibex_accent = "#34d399" if _ibex_vf >= 0 else "#f87171"
        _ibex_pill_bg = "rgba(16, 185, 129, 0.13)" if _ibex_vf >= 0 else "rgba(239, 68, 68, 0.13)"
        _ibex_pill_bd = "rgba(52, 211, 153, 0.30)" if _ibex_vf >= 0 else "rgba(248, 113, 113, 0.30)"
        _ibex_sgn = "+" if _ibex_vf >= 0 else ""
        _ibex_arrow = "▲" if _ibex_vf >= 0 else "▼"
        _ibex_kpi_caption = (
            f'<div class="dash-kpi-delta-pill" style="color:{_ibex_accent};background:{_ibex_pill_bg};border:1px solid {_ibex_pill_bd};">'
            f'{_ibex_arrow} {_ibex_sgn}{_ibex_vf:.2f}% sesión</div>'
        )
    else:
        _ibex_accent = "var(--sl-accent)"
        _ibex_kpi_caption = f'<div class="sl-kpi-caption">{_html.escape(str(_mercado_subtitulo))}</div>'

    if cant_cotizadas > 0:
        _pct_up = (_n_suben / cant_cotizadas) * 100.0
        _pct_dn = (_n_bajan / cant_cotizadas) * 100.0
        _pct_fl = max(0.0, 100.0 - _pct_up - _pct_dn)
        _amp_accent = "#34d399" if _n_suben > _n_bajan else ("#f87171" if _n_bajan > _n_suben else "#38bdf8")
        _amp_kpi_val = (
            f'<span style="color:#34d399;">{_n_suben}</span>'
            f'<span style="color:#475569;font-size:1.15rem;font-weight:500;margin:0 6px;">/</span>'
            f'<span style="color:#f87171;">{_n_bajan}</span>'
        )
        _amp_kpi_caption = (
            f'<div class="dash-breadth-bar">'
            f'<span style="width:{_pct_up:.1f}%;background:#34d399;border-radius:999px 0 0 999px;"></span>'
            f'<span style="width:{_pct_fl:.1f}%;background:#475569;"></span>'
            f'<span style="width:{_pct_dn:.1f}%;background:#f87171;border-radius:0 999px 999px 0;"></span>'
            f'</div>'
            f'<div class="sl-kpi-caption" style="margin-top:0;">{int(round(_pct_up))}% al alza · {_n_planas} planas · {total_empresas} BME</div>'
        )
    else:
        _amp_accent = "var(--sl-pos)"
        _amp_kpi_val = str(total_empresas)
        _amp_kpi_caption = f'<div class="sl-kpi-caption">Activos analizados en {_html.escape(str(mercado_sel or "BME"))}</div>'

    # ── Tarjetas métricas institucionales vivas (4 KPI Protagonistas) ────
    st.html(f"""
    <div class="sl-kpi-grid" style="--sl-columns:4">
      <div class="sl-kpi-card" style="--sl-kpi-accent:{_ibex_accent}">
        <div class="sl-kpi-value" style="color:#f8fafc;text-shadow:0 0 22px color-mix(in srgb, {_ibex_accent} 24%, transparent);">
          {_ibex_kpi_val}
        </div>
        <div class="sl-kpi-label">
          IBEX 35 · Puntos
        </div>
        {_ibex_kpi_caption}
      </div>
      <div class="sl-kpi-card" style="--sl-kpi-accent:{_amp_accent}">
        <div class="sl-kpi-value" style="text-shadow:none;">
          {_amp_kpi_val}
        </div>
        <div class="sl-kpi-label">
          Amplitud BME (Suben / Bajan)
        </div>
        {_amp_kpi_caption}
      </div>
      <div class="sl-kpi-card" style="--sl-kpi-accent:var(--sl-warn)">
        <div class="sl-kpi-value">
          {total_watchlist}
        </div>
        <div class="sl-kpi-label">
          Radar Watchlist
        </div>
        <div class="sl-kpi-caption">Objetivos tácticos en radar</div>
      </div>
      <div class="sl-kpi-card" style="--sl-kpi-accent:#b4a7fc">
        <div class="sl-kpi-value">
          {total_cartera}
        </div>
        <div class="sl-kpi-label">
          Posiciones Abiertas
        </div>
        <div class="sl-kpi-caption">Real: {len(posiciones_real)} · Simulada: {len(posiciones_sim)}</div>
      </div>
    </div>
    """)

    st.markdown('<div class="dash-divider"></div>', unsafe_allow_html=True)

    # ═══════════════════════════════════════════════════════════════════
    # 1. GRÁFICO IBEX 35 PROTAGONISTA (Above-the-Fold, estilo Datos de Mercado)
    # ═══════════════════════════════════════════════════════════════════
    st.markdown('<div class="sl-section-title">Cotización Histórica IBEX 35</div>', unsafe_allow_html=True)

    with st.container(key="dash_ibex_panel"):
        col_graf_info, col_graf_periodos = st.columns([3.9, 2.2], vertical_alignment="center")

        with col_graf_periodos:
            opciones_periodo_ibex = ["1D", "5D", "1M", "6M", "YTD", "5Y"]
            if st.session_state.get("periodo_ibex_dashboard") not in opciones_periodo_ibex:
                st.session_state["periodo_ibex_dashboard"] = st.session_state.get("_sl_periodo_persist_ibex", "6M")
            periodo_ibex = st.segmented_control(
                "Selección de Período",
                options=opciones_periodo_ibex,
                key="periodo_ibex_dashboard",
                label_visibility="collapsed"
            )
            if periodo_ibex not in opciones_periodo_ibex:
                periodo_ibex = st.session_state.get("_sl_periodo_persist_ibex", "6M")
                if periodo_ibex not in opciones_periodo_ibex:
                    periodo_ibex = "6M"
            st.session_state["_sl_periodo_persist_ibex"] = periodo_ibex

        mapeo_periodo_ibex = {
            "1D": ("1d", "5m"),
            "5D": ("5d", "30m"),
            "1M": ("1mo", "1d"),
            "6M": ("6mo", "1d"),
            "YTD": ("ytd", "1d"),
            "5Y": ("5y", "1d")
        }

        api_period_ibex, api_interval_ibex = mapeo_periodo_ibex[periodo_ibex]

        try:
            with st.spinner("Cargando histórico del IBEX 35..."):
                df_ibex = market_data.get_price_history("^IBEX", period=api_period_ibex, interval=api_interval_ibex)

            df_ibex = df_ibex.dropna(subset=['Close'])

            if not df_ibex.empty:
                if periodo_ibex != "1D" and datos_mercado_ibex:
                    try:
                        precio_cierre_of = datos_mercado_ibex.get("precio_actual")
                        if precio_cierre_of is not None and float(precio_cierre_of) > 0:
                            last_ts_p = df_ibex.index[-1]
                            p_last_p = float(df_ibex["Close"].iloc[-1])
                            if abs(float(precio_cierre_of) - p_last_p) > 0.01:
                                if periodo_ibex == "5D":
                                    idx_close_p = last_ts_p + pd.Timedelta(minutes=5)
                                else:
                                    idx_close_p = last_ts_p + pd.Timedelta(days=1)
                                fila_cierre_p = pd.DataFrame(
                                    {
                                        "Open": [float(precio_cierre_of)],
                                        "High": [float(precio_cierre_of)],
                                        "Low": [float(precio_cierre_of)],
                                        "Close": [float(precio_cierre_of)],
                                        "Volume": [0],
                                    },
                                    index=[idx_close_p],
                                )
                                df_ibex = pd.concat([df_ibex, fila_cierre_p]).sort_index()
                    except Exception:
                        pass

                if periodo_ibex == "1D":
                    try:
                        precio_subasta_real_ibex = datos_mercado_ibex.get('precio_actual')

                        if precio_subasta_real_ibex is not None:
                            precio_apertura_real_ibex = float(df_ibex['Open'].iloc[0])

                            df_shifted_ibex = df_ibex.copy()
                            df_shifted_ibex.index = df_shifted_ibex.index + pd.Timedelta(minutes=5)

                            partes_ibex = []
                            idx_0900_ibex = df_shifted_ibex.index[0] - pd.Timedelta(minutes=5)
                            partes_ibex.append(pd.DataFrame({
                                'Open': [precio_apertura_real_ibex],
                                'High': [precio_apertura_real_ibex],
                                'Low': [precio_apertura_real_ibex],
                                'Close': [precio_apertura_real_ibex],
                                'Volume': [0]
                            }, index=[idx_0900_ibex]))
                            partes_ibex.append(df_shifted_ibex)

                            last_ts = df_shifted_ibex.index[-1]
                            idx_1735_ibex = last_ts.normalize() + pd.Timedelta(hours=17, minutes=35)
                            try:
                                from zoneinfo import ZoneInfo
                                ahora_mad = _dt.datetime.now(ZoneInfo("Europe/Madrid"))
                                sesion_cerrada = (
                                    last_ts.date() < ahora_mad.date()
                                    or ahora_mad.time() >= _dt.time(17, 35)
                                    or (last_ts.hour > 17 or (last_ts.hour == 17 and last_ts.minute >= 30))
                                )
                            except Exception:
                                sesion_cerrada = (last_ts.hour > 17 or (last_ts.hour == 17 and last_ts.minute >= 30))

                            if sesion_cerrada and last_ts < idx_1735_ibex:
                                partes_ibex.append(pd.DataFrame({
                                    'Open': [precio_subasta_real_ibex],
                                    'High': [precio_subasta_real_ibex],
                                    'Low': [precio_subasta_real_ibex],
                                    'Close': [precio_subasta_real_ibex],
                                    'Volume': [0]
                                }, index=[idx_1735_ibex]))

                            df_grafico_ibex = pd.concat(partes_ibex).sort_index()
                            df_grafico_ibex['Fecha_Visible'] = df_grafico_ibex.index.strftime('%m-%d %H:%M')

                            df_ibex = df_grafico_ibex
                    except Exception:
                        pass

                precio_actual_ibex = float(df_ibex['Close'].iloc[-1])
                if periodo_ibex == "1D":
                    variacion_ibex = (datos_mercado_ibex or {}).get('variacion_diaria')
                    if variacion_ibex is None:
                        ref_val_ibex = (datos_mercado_ibex or {}).get('previous_close')
                        if ref_val_ibex and ref_val_ibex > 0:
                            variacion_ibex = ((precio_actual_ibex - ref_val_ibex) / ref_val_ibex) * 100.0
                        else:
                            ref_val_ibex = float(df_ibex['Open'].iloc[0])
                            variacion_ibex = ((precio_actual_ibex - ref_val_ibex) / ref_val_ibex) * 100.0 if ref_val_ibex != 0 else 0.0
                else:
                    ref_val_ibex = float(df_ibex['Close'].iloc[0])
                    variacion_ibex = ((precio_actual_ibex - ref_val_ibex) / ref_val_ibex) * 100.0 if ref_val_ibex != 0 else 0.0

                # Máximo y Mínimo del periodo (armonizado con Datos de Mercado de Empresas)
                _df_ibex_hl = df_ibex.dropna(subset=['Close'])
                _ibex_max = float(_df_ibex_hl['High'].max()) if 'High' in _df_ibex_hl.columns else float(_df_ibex_hl['Close'].max())
                _ibex_min = float(_df_ibex_hl['Low'].min()) if 'Low' in _df_ibex_hl.columns else float(_df_ibex_hl['Close'].min())
                _ibex_max_es = f"{_ibex_max:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                _ibex_min_es = f"{_ibex_min:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

                # ── Tira institucional completa: IBEX 35 · pts · Delta · Máx · Mín ──
                color_delta = "#34d399" if variacion_ibex >= 0 else "#f87171"
                bg_delta    = "rgba(52,211,153,0.12)" if variacion_ibex >= 0 else "rgba(248,113,113,0.12)"
                signo_delta = "+" if variacion_ibex >= 0 else ""
                precio_ibex_es = f"{precio_actual_ibex:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                _sep_ibex = "<span class='dash-ibex-sep' style='color:rgba(100,116,139,0.30);font-weight:300;margin:0 2px;'>│</span>"
                with col_graf_info:
                    st.html(
                        f"<div style='display:flex;align-items:center;gap:8px 11px;padding:2px 2px 12px 2px;flex-wrap:wrap;'>"
                        f"<span style='font-family:Inter,sans-serif;font-weight:600;font-size:1.0rem;color:#94a3b8;letter-spacing:0.4px;white-space:nowrap;'>IBEX 35</span>"
                        f"{_sep_ibex}"
                        f"<span style='font-family:JetBrains Mono,monospace;font-variant-numeric:tabular-nums;font-weight:700;font-size:1.28rem;color:#ffffff;letter-spacing:-0.4px;white-space:nowrap;'>{precio_ibex_es} <span style='font-family:Inter,sans-serif;font-weight:500;font-size:0.82rem;color:#64748b;'>pts</span></span>"
                        f"<span style='font-family:JetBrains Mono,monospace;font-variant-numeric:tabular-nums;font-weight:700;font-size:0.86rem;color:{color_delta};background:{bg_delta};padding:3px 9px;border-radius:6px;border:1px solid {color_delta}30;white-space:nowrap;'>{signo_delta}{variacion_ibex:.2f}%</span>"
                        f"{_sep_ibex}"
                        f"<span style='font-family:Inter,sans-serif;font-size:0.83rem;color:#6b7a8d;white-space:nowrap;'><span style='color:#34d399;font-weight:700;'>▲</span> Máx: <span style='font-family:JetBrains Mono,monospace;color:#cbd5e1;font-weight:600;'>{_ibex_max_es}</span></span>"
                        f"{_sep_ibex}"
                        f"<span style='font-family:Inter,sans-serif;font-size:0.83rem;color:#6b7a8d;white-space:nowrap;'><span style='color:#f87171;font-weight:700;'>▼</span> Mín: <span style='font-family:JetBrains Mono,monospace;color:#cbd5e1;font-weight:600;'>{_ibex_min_es}</span></span>"
                        f"</div>"
                    )

                def formatear_fecha_hover(dt):
                    if periodo_ibex in ["1D", "5D"]:
                        return dt.strftime('%d %b, %H:%M')
                    else:
                        return dt.strftime('%d %b, %Y')

                df_ibex['Fecha_Hover'] = df_ibex.index.map(formatear_fecha_hover)

                n_ticks = 5
                total_pts = len(df_ibex)
                tick_indices = [int(i * (total_pts - 1) / (n_ticks - 1)) for i in range(n_ticks)] if total_pts > 1 else [0]
                tick_indices = sorted(list(set(tick_indices)))

                tick_labels_map = {}
                for idx in tick_indices:
                    dt = df_ibex.index[idx]
                    label = df_ibex['Fecha_Hover'].iloc[idx]
                    if periodo_ibex == "1D":
                        text = dt.strftime('%H:%M')
                    elif periodo_ibex == "5D":
                        text = dt.strftime('%d %b %H:%M')
                    elif periodo_ibex in ["1M", "6M", "YTD"]:
                        text = dt.strftime('%d %b')
                    else:  # 5Y
                        text = dt.strftime('%Y')
                    tick_labels_map[label] = text

                color_linea = "#10B981" if variacion_ibex >= 0 else "#EF4444"

                render_stock_chart(
                    labels=df_ibex['Fecha_Hover'].tolist(),
                    prices=df_ibex['Close'].tolist(),
                    last_close=float(df_ibex['Close'].iloc[-1]),
                    line_color=color_linea,
                    tick_labels_map=tick_labels_map,
                    currency="pts",
                    ticker="^IBEX",
                    title="IBEX 35"
                )
            else:
                st.info("No hay datos históricos disponibles para el IBEX 35 en el periodo seleccionado.")

        except Exception as e:
            st.warning(f"No se pudo cargar los datos del IBEX 35: {e}")

    st.markdown('<div class="dash-divider"></div>', unsafe_allow_html=True)

    # ═══════════════════════════════════════════════════════════════════
    # 2. PULSO DEL MERCADO (4 tarjetas con acento cromático semántico propio)
    # ═══════════════════════════════════════════════════════════════════
    def _build_top_card(emoji, label, rows_html, accent="#38bdf8"):
        """Floating dark-glass HTML card with semantic color accent for a top-N list."""
        return (
            f'<div class="dash-panel" style="--dash-accent:{accent};"><div class="dash-panel-label">'
            f'<span class="dash-panel-dot"></span><span>{label}</span></div>'
            f'<div style="display:flex;flex-direction:column;">{rows_html}</div>'
            '</div>'
        )

    def _rows(df_sub, metric):
        html_parts = []
        rows_list = list(df_sub.iterrows())
        for i, (_, row) in enumerate(rows_list):
            html_parts.append(render_mini_list_row(row, metric))
            if i < len(rows_list) - 1:
                html_parts.append(
                    "<div style='height:1px;background:rgba(148,163,184,0.08);margin:0;'></div>"
                )
        return "".join(html_parts)

    _amp_html = ""
    if datos_variacion:
        _amp_html = (
            f' <span style="display:inline-flex;align-items:center;gap:8px;margin-left:8px;'
            f'padding:2px 10px;border-radius:999px;background:rgba(15,23,42,0.75);'
            f'border:1px solid rgba(148,163,184,0.16);font-family:\'JetBrains Mono\',monospace;'
            f'font-size:0.71rem;font-weight:600;">'
            f'<span style="color:#34d399;">▲ {_n_suben}</span>'
            f'<span style="color:#64748b;">·</span>'
            f'<span style="color:#94a3b8;">● {_n_planas}</span>'
            f'<span style="color:#64748b;">·</span>'
            f'<span style="color:#f87171;">▼ {_n_bajan}</span>'
            f'</span>'
        )
    st.markdown(
        f'<div class="sl-section-title">Pulso del Mercado '
        f'<span class="active-counter-badge">[ {cant_cotizadas} cotizadas ]</span>{_amp_html}</div>',
        unsafe_allow_html=True,
    )
    if datos_variacion:
        df_completo = pd.DataFrame(datos_variacion)
        top_ganadoras   = df_completo[df_completo["variacion"] > 0].sort_values("variacion", ascending=False).head(3)
        top_perdedoras  = df_completo[df_completo["variacion"] < 0].sort_values("variacion", ascending=True).head(3)
        top_oportunidad = df_completo.sort_values("score_oportunidad", ascending=False).head(3) if "score_oportunidad" in df_completo.columns else pd.DataFrame()
        top_calidad     = df_completo.sort_values("score_calidad", ascending=False).head(3) if "score_calidad" in df_completo.columns else pd.DataFrame()

        _empty_row_pos = "<div style='color:#64748b;font-size:0.78rem;padding:12px 0;'>Sin valores en positivo hoy</div>"
        _empty_row_neg = "<div style='color:#64748b;font-size:0.78rem;padding:12px 0;'>Sin valores en negativo hoy</div>"
        _empty_row_op  = "<div style='color:#64748b;font-size:0.78rem;padding:12px 0;'>Sin datos de oportunidad</div>"
        _empty_row_cal = "<div style='color:#64748b;font-size:0.78rem;padding:12px 0;'>Sin datos de calidad</div>"

        _card_gan = _build_top_card("🚀", "Top Ganadoras", _rows(top_ganadoras, 'variacion') if not top_ganadoras.empty else _empty_row_pos, accent="#34d399")
        _card_per = _build_top_card("🔻", "Top Perdedoras", _rows(top_perdedoras, 'variacion') if not top_perdedoras.empty else _empty_row_neg, accent="#f87171")
        _card_opo = _build_top_card(
            "🎯",
            "Top Oportunidad",
            _rows(top_oportunidad, 'oportunidad') if (not top_oportunidad.empty and top_oportunidad["score_oportunidad"].max() > 0) else _empty_row_op,
            accent="#38bdf8",
        )
        _card_cal = _build_top_card(
            "🏆",
            "Top Calidad",
            _rows(top_calidad, 'calidad') if (not top_calidad.empty and top_calidad["score_calidad"].max() > 0) else _empty_row_cal,
            accent="#fbbf24",
        )
        st.html(f'<div class="dash-card-grid">{_card_gan}{_card_per}{_card_opo}{_card_cal}</div>')
    else:
        _empty_mkt = "<div style='color:#64748b;font-size:0.78rem;padding:12px 0;'>Sin datos de mercado</div>"
        st.html(
            '<div class="dash-card-grid">'
            + _build_top_card("🚀", "Top Ganadoras", _empty_mkt, accent="#34d399")
            + _build_top_card("🔻", "Top Perdedoras", _empty_mkt, accent="#f87171")
            + _build_top_card("🎯", "Top Oportunidad", _empty_mkt, accent="#38bdf8")
            + _build_top_card("🏆", "Top Calidad", _empty_mkt, accent="#fbbf24")
            + '</div>'
        )

    # ══════════════════════════════════════════════════════════════════════════
    # NUEVAS SECCIONES — Fila Resumen · Centro de Alertas · Próximos Eventos
    # Añadidas al final del Dashboard sin modificar nada de lo anterior.
    # ══════════════════════════════════════════════════════════════════════════
    # Los datos completos del mercado ya han sido sincronizados unificadamente
    # en la cabecera, alimentando alertas y widgets de resumen con datos reales.

    # ── Datos adicionales (ambas carteras vigiladas simultáneamente) ───────────
    posiciones_todas = list(posiciones_real) + list(posiciones_sim)

    # Carga de empresas para resolución de nombres en alertas
    try:
        empresas_rows = obtener_empresas_disponibles()
    except Exception:
        empresas_rows = []

    # Actualización silenciosa de eventos corporativos (máximo 1 vez por sesión, sin DELETE/commit por rerun)
    if not st.session_state.get("_eventos_sincronizados"):
        try:
            sincronizar_eventos_db()
            st.session_state["_eventos_sincronizados"] = True
        except Exception:
            pass

    try:
        eventos_db = obtener_eventos_db()
    except Exception:
        eventos_db = []

    # ── Motor Central de Alertas ──────────────────────────────────────────────
    # El Dashboard NO calcula alertas. Delega completamente en alert_engine.py
    # vigilando simultáneamente Cartera Real y Cartera Simulada.
    # Alinear precios vivos de posiciones abiertas con Mi Cartera (evita desfase nocturno cierre vs intradía)
    _precios_pos_vivos = {}
    for _pos_a in posiciones_todas:
        _tk_a = str(_pos_a.get('ticker', '')).strip().upper()
        if not _tk_a or _tk_a in _precios_pos_vivos:
            continue
        try:
            _live_a = market_data.get_stock_data(_tk_a) or {}
            _pa = _live_a.get('precio_actual')
            if _pa is not None and not pd.isna(_pa) and float(_pa) > 0:
                _precios_pos_vivos[_tk_a] = (float(_pa), _live_a.get('variacion_diaria'))
        except Exception:
            pass

    _datos_para_alertas = datos_universo
    if _precios_pos_vivos and datos_universo:
        _datos_para_alertas = []
        for _d in datos_universo:
            _tk_d = str(_d.get('ticker', '')).strip().upper()
            if _tk_d in _precios_pos_vivos:
                _d_copy = dict(_d)
                _d_copy['precio'] = _precios_pos_vivos[_tk_d][0]
                if _precios_pos_vivos[_tk_d][1] is not None:
                    _d_copy['variacion'] = _precios_pos_vivos[_tk_d][1]
                _datos_para_alertas.append(_d_copy)
            else:
                _datos_para_alertas.append(_d)

    alertas = obtener_alertas(
        df_watchlist=df_watchlist,
        posiciones_abiertas=posiciones_real,
        posiciones_simulada=posiciones_sim,
        datos_variacion=_datos_para_alertas,
        empresas_rows=empresas_rows,
        eventos_db=eventos_db,
        origen_cartera="Cartera Real",
    )

    # Contadores derivados (para las tarjetas de resumen)
    n_criticas     = sum(1 for a in alertas if a['estado'] == 'critica')
    n_advertencias = sum(1 for a in alertas if a['estado'] == 'advertencia')
    n_positivas    = sum(1 for a in alertas if a['estado'] == 'positiva')
    n_informativas = sum(1 for a in alertas if a['estado'] == 'informativa')
    total_alertas  = len(alertas)

    # ── Próximos Eventos ──────────────────────────────────────────────────────
    _hoy = _dt.date.today()
    _meses_es = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun',
                 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']

    def _fecha_str(d):
        dias = (d - _hoy).days
        if dias == 0:  return 'Hoy'
        if dias == 1:  return 'Mañana'
        return f"{d.day} {_meses_es[d.month - 1]}"

    eventos_proximos = []
    for ev in eventos_db:
        ev_fecha = ev['fecha']
        if ev_fecha >= _hoy:
            dias = (ev_fecha - _hoy).days
            eventos_proximos.append({
                'empresa': ev['empresa'],
                'evento': ev['evento'],
                'fecha': ev_fecha,
                'importancia': ev['importancia'],
                'tipo': ev['tipo'],
                'dias': dias,
                'fecha_str': _fecha_str(ev_fecha)
            })

    # Configuraciones de importancia y tipo de evento (sin iconos clipart)
    _imp_cfg = {
        'alta':  {'emoji': '', 'color': '#f87171',
                  'bg': 'rgba(239,68,68,0.12)',  'label': 'Alta'},
        'media': {'emoji': '', 'color': '#34d399',
                  'bg': 'rgba(16,185,129,0.12)', 'label': 'Media'},
        'baja':  {'emoji': '', 'color': '#fbbf24',
                  'bg': 'rgba(245,158,11,0.12)', 'label': 'Baja'},
        'info':  {'emoji': '', 'color': '#38bdf8',
                  'bg': 'rgba(56,189,248,0.10)',  'label': 'Info'},
    }
    _tipo_cfg = {
        'resultados':   {'icono': ''},
        'dividendo':    {'icono': ''},
        'ex_dividendo': {'icono': ''},
        'junta':        {'icono': ''},
        'otro':         {'icono': ''},
    }

    # ── Resumen unificado de Real y Simulada para la fila Monitor Ejecutivo ───
    dict_variacion = {
        str(d['ticker']).strip().upper(): d
        for d in (datos_universo or [])
        if d.get('ticker')
    }

    def _calcular_resumen_cartera(pos_list):
        rent_pct = None
        pnl_hoy_val = None
        if not pos_list:
            return rent_pct, pnl_hoy_val
        _val_act = 0.0
        _coste_g = 0.0
        _pnl_hoy = 0.0
        _pos_con_precio = 0
        _pos_con_var = 0
        for _pos in pos_list:
            ticker_k = str(_pos.get('ticker', '')).strip().upper()
            _acc = float(_pos.get('acciones') or 0)
            if _acc <= 0:
                continue
            _p = None
            _var = None
            if ticker_k in _precios_pos_vivos:
                _p, _var = _precios_pos_vivos[ticker_k]
            elif ticker_k in dict_variacion:
                _row = dict_variacion[ticker_k]
                _p = _row.get('precio')
                _var = _row.get('variacion')
            else:
                try:
                    _fb = market_data.get_stock_data(ticker_k) or {}
                    _p = _fb.get('precio_actual')
                    _var = _fb.get('variacion_diaria')
                except Exception:
                    pass
            if _p is not None and not pd.isna(_p) and float(_p) > 0:
                _pf = float(_p)
                _val_act += _acc * _pf
                _coste_g += float(_pos.get('coste_total') or (_acc * _pf)) + float(_pos.get('comisiones') or 0.0)
                _pos_con_precio += 1
                if _var is not None and not pd.isna(_var) and float(_var) != -100:
                    _vf = float(_var)
                    _p_ayer = _pf / (1 + _vf / 100.0)
                    _pnl_hoy += _acc * (_pf - _p_ayer)
                    _pos_con_var += 1
        if _pos_con_precio > 0 and _coste_g > 0:
            rent_pct = ((_val_act - _coste_g) / _coste_g) * 100
        if _pos_con_var > 0:
            pnl_hoy_val = _pnl_hoy
        return rent_pct, pnl_hoy_val

    _rent_real, _pnl_real = _calcular_resumen_cartera(posiciones_real)
    _rent_sim, _pnl_sim = _calcular_resumen_cartera(posiciones_sim)

    # ── Objetivos alcanzados en watchlist ─────────────────────────────────────
    # Se respeta el tipo_objetivo para no generar falsos positivos:
    #   COMPRA_EN_CAIDA  → alcanzado si precio_actual <= precio_objetivo
    #   COMPRA_EN_RUPTURA → alcanzado si precio_actual >= precio_objetivo
    _wl_con_obj   = 0
    _wl_obj_alc   = 0
    if not df_watchlist.empty:
        _po_series = pd.to_numeric(df_watchlist['precio_objetivo'], errors='coerce')
        _wl_con_obj = int((_po_series > 0).sum())
        if dict_variacion:
            for _, _wlr in df_watchlist.iterrows():
                _po = _wlr.get('precio_objetivo')
                _tipo_obj = _wlr.get('tipo_objetivo', 'COMPRA_EN_CAIDA')
                try:
                    _precio_obj = float(_po)
                except (TypeError, ValueError):
                    continue
                if pd.isna(_precio_obj) or _precio_obj <= 0:
                    continue
                _tk_wl = str(_wlr.get('ticker', '')).strip().upper()
                _row_wl = dict_variacion.get(_tk_wl)
                if _row_wl and _row_wl.get('precio') is not None and not pd.isna(_row_wl.get('precio')):
                    _precio_act = float(_row_wl['precio'])
                    if _tipo_obj == 'COMPRA_EN_RUPTURA':
                        if _precio_act >= _precio_obj:
                            _wl_obj_alc += 1
                    else:  # COMPRA_EN_CAIDA (por defecto)
                        if _precio_act <= _precio_obj:
                            _wl_obj_alc += 1

    # ═══════════════════════════════════════════════════════════════════════════
    # FILA DE RESUMEN — 4 tarjetas limpias (sin selector flotante)
    # ═══════════════════════════════════════════════════════════════════════════
    st.markdown('<div class="dash-divider"></div>', unsafe_allow_html=True)
    st.markdown('<div class="sl-section-title">Monitor Ejecutivo de Posiciones y Alertas</div>', unsafe_allow_html=True)

    def _mini_card(emoji, titulo, cuerpo_html, accent="#38bdf8"):
        return (
            f'<div class="dash-panel dash-summary-panel" style="--dash-accent:{accent};"><div class="dash-panel-label">'
            f'<span class="dash-panel-dot"></span><span>{titulo}</span></div>'
            f'<div style="flex:1;display:flex;flex-direction:column;justify-content:center;overflow:hidden;">'
            f'{cuerpo_html}'
            f'</div>'
            f'</div>'
        )

    # — Tarjeta Alertas ────────────────────────────────────────────────────────
    if total_alertas == 0:
        _cuerpo_alerta = (
            '<div style="font-family:\'Inter\',sans-serif;font-size:0.78rem;'
            'color:var(--sl-text-secondary);">No existen alertas activas</div>'
        )
    else:
        _badges = []
        if n_criticas:
            _badges.append(
                f'<span style="display:inline-flex;align-items:center;gap:5px;background:rgba(239,68,68,0.12);color:#f87171;'
                f'font-family:\'Inter\',sans-serif;font-size:0.68rem;font-weight:700;'
                f'padding:2px 8px;border-radius:999px;border:1px solid rgba(239,68,68,0.24);">'
                f'<span style="width:6px;height:6px;border-radius:50%;background:#f87171;display:inline-block;"></span>'
                f'{n_criticas} crítica{"s" if n_criticas!=1 else ""}</span>'
            )
        if n_advertencias:
            _badges.append(
                f'<span style="display:inline-flex;align-items:center;gap:5px;background:rgba(245,158,11,0.12);color:#fbbf24;'
                f'font-family:\'Inter\',sans-serif;font-size:0.68rem;font-weight:700;'
                f'padding:2px 8px;border-radius:999px;border:1px solid rgba(245,158,11,0.24);">'
                f'<span style="width:6px;height:6px;border-radius:50%;background:#fbbf24;display:inline-block;"></span>'
                f'{n_advertencias} moderada{"s" if n_advertencias != 1 else ""}</span>'
            )
        if n_positivas:
            _badges.append(
                f'<span style="display:inline-flex;align-items:center;gap:5px;background:rgba(16,185,129,0.12);color:#34d399;'
                f'font-family:\'Inter\',sans-serif;font-size:0.68rem;font-weight:700;'
                f'padding:2px 8px;border-radius:999px;border:1px solid rgba(16,185,129,0.24);">'
                f'<span style="width:6px;height:6px;border-radius:50%;background:#34d399;display:inline-block;"></span>'
                f'{n_positivas} positiva{"s" if n_positivas != 1 else ""}</span>'
            )
        if n_informativas:
            _badges.append(
                f'<span style="display:inline-flex;align-items:center;gap:5px;background:rgba(56,189,248,0.12);color:#38bdf8;'
                f'font-family:\'Inter\',sans-serif;font-size:0.68rem;font-weight:700;'
                f'padding:2px 8px;border-radius:999px;border:1px solid rgba(56,189,248,0.24);">'
                f'<span style="width:6px;height:6px;border-radius:50%;background:#38bdf8;display:inline-block;"></span>'
                f'{n_informativas} informativa{"s" if n_informativas != 1 else ""}</span>'
            )
        _cuerpo_alerta = (
            f'<div style="font-family:\'JetBrains Mono\',monospace;font-size:1.3rem;'
            f'font-weight:800;color:#e8ecf1;margin-bottom:6px;">{total_alertas}'
            f'<span style="font-size:0.75rem;color:#64748b;font-weight:500;'
            f'font-family:\'Inter\',sans-serif;"> alerta{"s" if total_alertas != 1 else ""} activa{"s" if total_alertas != 1 else ""}</span></div>'
            f'<div style="display:flex;gap:5px;flex-wrap:wrap;">'
            + " ".join(_badges) +
            f'</div>'
        )
    _al_accent = "#f87171" if n_criticas > 0 else ("#fbbf24" if n_advertencias > 0 else "#34d399")
    _card_s1 = _mini_card("🔔", "Alertas", _cuerpo_alerta, accent=_al_accent)

    # — Tarjeta Próximos Eventos ───────────────────────────────────────────────
    if not eventos_proximos:
        _cuerpo_ev = (
            '<div style="font-family:\'Inter\',sans-serif;font-size:0.78rem;'
            'color:var(--sl-text-secondary);">Sin eventos próximos</div>'
        )
    else:
        _lineas_ev = []
        for _ev in eventos_proximos[:3]:
            _imp = _imp_cfg.get(_ev['importancia'], _imp_cfg['info'])
            _tipo = _tipo_cfg.get(_ev['tipo'], _tipo_cfg['otro'])
            _emp_ev_esc = _html.escape(str(_ev["empresa"] or ""))
            _lineas_ev.append(
                f'<div style="display:flex;justify-content:space-between;'
                f'align-items:center;padding:3px 0;">'
                f'<span style="font-family:\'Inter\',sans-serif;font-size:0.75rem;'
                f'color:#c4cad4;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:125px;" title="{_emp_ev_esc}">'
                f'{_tipo["icono"]} {_emp_ev_esc}</span>'
                f'<span style="font-family:\'JetBrains Mono\',monospace;'
                f'font-size:0.68rem;color:{_imp["color"]};font-weight:700;'
                f'white-space:nowrap;flex-shrink:0;">{_html.escape(str(_ev["fecha_str"]))}</span>'
                f'</div>'
            )
            if _ev is not eventos_proximos[:3][-1]:
                _lineas_ev.append(
                    "<div style='height:1px;background:rgba(255,255,255,0.04);margin:0;'>"
                    "</div>"
                )
        _cuerpo_ev = "".join(_lineas_ev)
    _card_s2 = _mini_card("📅", "Próximos Eventos", _cuerpo_ev, accent="#38bdf8")

    # — Tarjeta Mi Cartera (Real + Simulada de un vistazo) ────────────────────
    from services.auth_service import is_guest_mode as _is_guest_dash
    if _is_guest_dash():
        _cuerpo_cart = (
            '<div style="font-family:\'Inter\',sans-serif;font-size:0.78rem;'
            'color:#7dd3fc;font-weight:600;margin-bottom:4px;">Disponible con cuenta gratuita</div>'
            '<div style="font-family:\'Inter\',sans-serif;font-size:0.72rem;'
            'color:var(--sl-text-muted);">Inicia sesión para gestionar tu cartera</div>'
        )
    else:
        def _fila_cartera_html(nombre, dot_color, pos_list, liq_val, rent_pct, pnl_hoy_val):
            n_pos = len(pos_list)
            if n_pos > 0:
                pos_txt = f"{n_pos} {'abierta' if n_pos == 1 else 'abiertas'}"
                if rent_pct is not None:
                    sgn_r = "+" if rent_pct >= 0 else ""
                    clr_r = "#34d399" if rent_pct >= 0 else "#f87171"
                    top_right = (
                        f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:0.84rem;'
                        f'font-weight:700;color:{clr_r};">{sgn_r}{rent_pct:.2f}%</span>'
                    )
                else:
                    top_right = (
                        f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:0.80rem;'
                        f'font-weight:600;color:#cbd5e1;">{liq_val:,.2f} €</span>'
                    )
                if pnl_hoy_val is not None:
                    sgn_h = "+" if pnl_hoy_val >= 0 else ""
                    clr_h = "#34d399" if pnl_hoy_val >= 0 else "#f87171"
                    sub_right = (
                        f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:0.69rem;'
                        f'color:{clr_h};">{sgn_h}{pnl_hoy_val:.2f}€ hoy</span>'
                    )
                else:
                    sub_right = (
                        f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:0.69rem;'
                        f'color:#94a3b8;">{liq_val:,.2f}€ liq.</span>'
                    )
            else:
                pos_txt = "Sin posiciones"
                top_right = (
                    f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:0.80rem;'
                    f'font-weight:600;color:#cbd5e1;">{liq_val:,.2f} €</span>'
                )
                sub_right = (
                    '<span style="font-family:\'Inter\',sans-serif;font-size:0.68rem;'
                    'color:#64748b;">Liquidez</span>'
                )
            return (
                '<div style="padding:2px 0;">'
                '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:8px;">'
                f'<span style="display:inline-flex;align-items:center;gap:6px;">'
                f'<span style="width:6px;height:6px;border-radius:50%;background:{dot_color};box-shadow:0 0 8px {dot_color}99;display:inline-block;flex-shrink:0;"></span>'
                f'<span style="font-family:\'Inter\',sans-serif;font-size:0.80rem;font-weight:700;color:#f1f5f9;">{nombre}</span>'
                '</span>'
                f'{top_right}'
                '</div>'
                '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:2px;padding-left:12px;">'
                f'<span style="font-family:\'Inter\',sans-serif;font-size:0.70rem;color:var(--sl-text-muted);">{pos_txt}</span>'
                f'{sub_right}'
                '</div>'
                '</div>'
            )

        _cuerpo_cart = (
            _fila_cartera_html("Real", "#38bdf8", posiciones_real, liquidez_real, _rent_real, _pnl_real)
            + "<div style='height:1px;background:rgba(255,255,255,0.06);margin:8px 0;'></div>"
            + _fila_cartera_html("Simulada", "#a78bfa", posiciones_sim, liquidez_sim, _rent_sim, _pnl_sim)
        )
    _card_s3 = _mini_card("💼", "Mi Cartera", _cuerpo_cart, accent="#a78bfa")

    # — Tarjeta Watchlist ──────────────────────────────────────────────────────
    if total_watchlist > 0:
        _cuerpo_wl = (
            f'<div style="font-family:\'JetBrains Mono\',monospace;font-size:1.3rem;'
            f'font-weight:800;color:#e8ecf1;margin-bottom:4px;">{total_watchlist}'
            f'<span style="font-size:0.75rem;color:#64748b;font-weight:500;'
            f'font-family:\'Inter\',sans-serif;"> empresas</span></div>'
        )
        if _wl_con_obj > 0:
            _clr_obj = "#34d399" if _wl_obj_alc > 0 else "#fbbf24"
            _cuerpo_wl += (
                f'<div style="display:flex;align-items:center;gap:6px;font-family:\'Inter\',sans-serif;font-size:0.75rem;'
                f'color:{_clr_obj};margin-bottom:2px;">'
                f'<span style="width:6px;height:6px;border-radius:50%;background:{_clr_obj};box-shadow:0 0 8px {_clr_obj}88;display:inline-block;flex-shrink:0;"></span>'
                f'{_wl_obj_alc} objetivo'
                f'{"s" if _wl_obj_alc!=1 else ""} alcanzado'
                f'{"s" if _wl_obj_alc!=1 else ""}</div>'
                f'<div style="font-family:\'Inter\',sans-serif;font-size:0.72rem;'
                f'color:var(--sl-text-muted);">{_wl_con_obj} con precio objetivo</div>'
            )
        else:
            _cuerpo_wl += (
                '<div style="font-family:\'Inter\',sans-serif;font-size:0.75rem;'
                'color:var(--sl-text-muted);">Sin precios objetivo definidos</div>'
            )
    else:
        from services.auth_service import is_guest_mode as _is_guest_dash_wl
        if _is_guest_dash_wl():
            _cuerpo_wl = (
                '<div style="font-family:\'Inter\',sans-serif;font-size:0.78rem;'
                'color:#7dd3fc;font-weight:600;margin-bottom:4px;">Disponible con cuenta gratuita</div>'
                '<div style="font-family:\'Inter\',sans-serif;font-size:0.72rem;'
                'color:var(--sl-text-muted);">Guarda precios objetivo y alertas</div>'
            )
        else:
            _cuerpo_wl = (
                '<div style="font-family:\'Inter\',sans-serif;font-size:0.80rem;'
                'font-weight:600;color:#cbd5e1;margin-bottom:4px;">Sin valores en radar</div>'
                '<div style="font-family:\'Inter\',sans-serif;font-size:0.71rem;'
                'color:var(--sl-text-muted);line-height:1.4;">Añade objetivos desde Empresas o Ranking</div>'
            )
    _card_s4 = _mini_card("⭐", "Watchlist", _cuerpo_wl, accent="#fbbf24")

    st.html(f'<div class="dash-card-grid">{_card_s1}{_card_s2}{_card_s3}{_card_s4}</div>')

    # ═══════════════════════════════════════════════════════════════════════════
    # CENTRO DE ALERTAS
    # ═══════════════════════════════════════════════════════════════════════════
    st.markdown('<div class="dash-divider"></div>', unsafe_allow_html=True)
    badge_al_txt = f"{total_alertas} {'activa' if total_alertas == 1 else 'activas'}"

    _opts_al = ["Todas"]
    _cnt_al_map = {
        "Todas": total_alertas,
        "Críticas": n_criticas,
        "Positivas": n_positivas,
        "Moderadas": n_advertencias,
        "Informativas": n_informativas,
    }
    if n_criticas:
        _opts_al.append("Críticas")
    if n_positivas:
        _opts_al.append("Positivas")
    if n_advertencias:
        _opts_al.append("Moderadas")
    if n_informativas:
        _opts_al.append("Informativas")

    _fil_al = "Todas"
    if len(_opts_al) > 2:
        if st.session_state.get("dash_filtro_alertas") not in _opts_al:
            st.session_state["dash_filtro_alertas"] = "Todas"
        with st.container(key="dash_alertas_hdr_row"):
            col_al_hdr, col_al_fil = st.columns([3.3, 2.7], vertical_alignment="center")
            with col_al_hdr:
                st.markdown(
                    f'<div class="sl-section-title">Centro de Alertas <span class="active-counter-badge">[ {badge_al_txt} ]</span> '
                    f'<span class="dash-hdr-sub" style="font-family:\'Plus Jakarta Sans\',sans-serif;font-size:0.70rem;font-weight:600;color:#94a3b8;text-transform:uppercase;letter-spacing:1.2px;margin-left:8px;">'
                    f'<span class="dash-hdr-sep">│ &nbsp;</span>Atención inmediata y niveles clave</span></div>',
                    unsafe_allow_html=True,
                )
            with col_al_fil:
                _fil_al = st.segmented_control(
                    "Filtrar alertas",
                    options=_opts_al,
                    default="Todas",
                    key="dash_filtro_alertas",
                    format_func=lambda o: o if o == "Todas" else f"{o} ({_cnt_al_map.get(o, 0)})",
                    label_visibility="collapsed",
                ) or "Todas"
    else:
        st.markdown(
            f'<div class="sl-section-title">Centro de Alertas <span class="active-counter-badge">[ {badge_al_txt} ]</span> '
            f'<span class="dash-hdr-sub" style="font-family:\'Plus Jakarta Sans\',sans-serif;font-size:0.70rem;font-weight:600;color:#94a3b8;text-transform:uppercase;letter-spacing:1.2px;margin-left:8px;">'
            f'<span class="dash-hdr-sep">│ &nbsp;</span>Atención inmediata y niveles clave</span></div>',
            unsafe_allow_html=True,
        )

    if not alertas:
        st.markdown("""
        <div class="dash-empty-shell">
            <div class="dash-empty-title">Sin Alertas Pendientes</div>
            <div class="dash-empty-desc">Todos los indicadores, cotizaciones y niveles clave se encuentran bajo control.</div>
        </div>
        """, unsafe_allow_html=True)
    else:
        if _fil_al == "Críticas":
            alertas_mostrar = [a for a in alertas if a.get("estado") == "critica"]
        elif _fil_al == "Positivas":
            alertas_mostrar = [a for a in alertas if a.get("estado") == "positiva"]
        elif _fil_al == "Moderadas":
            alertas_mostrar = [a for a in alertas if a.get("estado") == "advertencia"]
        elif _fil_al == "Informativas":
            alertas_mostrar = [a for a in alertas if a.get("estado") == "informativa"]
        else:
            alertas_mostrar = alertas

        _alerta_cards = []
        for _alerta in alertas_mostrar:
            # Construir etiqueta de tiempo + origen
            _origen_label = str(_alerta.get('origen', '') or '')
            _tiempo_label = str(_alerta.get('fecha', 'Hoy') or 'Hoy')
            _meta_label   = _html.escape(
                f'{_tiempo_label} · {_origen_label}'
                if _origen_label else _tiempo_label
            )
            _emp_al_esc = _html.escape(str(_alerta.get("empresa", "") or ""))
            _msg_al_esc = _html.escape(str(_alerta.get("mensaje", "") or ""))
            _border_color = _alerta.get('color', '#38bdf8')
            _alerta_cards.append(
                f'<div style="'
                f'border-radius:12px;padding:16px 20px;margin:0;'
                f'border:1px solid rgba(148,163,184,0.12);'
                f'border-left:3px solid {_border_color};'
                f'background:var(--sl-surface-glass);'
                f'box-shadow:var(--sl-shadow-card);'
                f'position:relative;overflow:hidden;">'
                f'<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:14px;">'
                f'<div style="display:flex;align-items:flex-start;gap:12px;flex:1;">'
                f'<span style="width:8px;height:8px;border-radius:50%;background:{_border_color};box-shadow:0 0 10px {_border_color}99;margin-top:6px;flex-shrink:0;display:inline-block;"></span>'
                f'<div>'
                f'<div style="font-family:\'Inter\',sans-serif;font-weight:700;'
                f'font-size:0.92rem;color:#ffffff;margin-bottom:4px;letter-spacing:-0.2px;">'
                f'{_emp_al_esc}</div>'
                f'<div style="font-family:\'Inter\',sans-serif;font-size:0.83rem;'
                f'color:#cbd5e1;line-height:1.5;">{_msg_al_esc}</div>'
                f'</div></div>'
                f'<span style="font-family:\'JetBrains Mono\',monospace;font-size:0.72rem;font-weight:600;'
                f'color:#94a3b8;background:rgba(255,255,255,0.04);border:1px solid rgba(100,116,139,0.2);'
                f'padding:4px 10px;border-radius:6px;white-space:nowrap;flex-shrink:0;">'
                f'{_meta_label}</span>'
                f'</div></div>'
            )
        st.html('<div class="dash-alert-list">' + "".join(_alerta_cards) + '</div>')

    # ═══════════════════════════════════════════════════════════════════════════
    # PRÓXIMOS EVENTOS
    # ═══════════════════════════════════════════════════════════════════════════
    st.markdown('<div class="dash-divider"></div>', unsafe_allow_html=True)
    cant_ev = len(eventos_proximos)
    badge_ev_txt = f"{cant_ev} {'evento corporativo' if cant_ev == 1 else 'eventos corporativos'}"
    st.markdown(
        f'<div class="sl-section-title">Próximos Eventos <span class="active-counter-badge">[ {badge_ev_txt} ]</span> '
        f'<span class="dash-hdr-sub" style="font-family:\'Plus Jakarta Sans\',sans-serif;font-size:0.70rem;font-weight:600;color:#94a3b8;text-transform:uppercase;letter-spacing:1.2px;margin-left:8px;">'
        f'<span class="dash-hdr-sep">│ &nbsp;</span>Calendario corporativo táctico</span></div>',
        unsafe_allow_html=True
    )

    if not eventos_proximos:
        st.markdown("""
        <div class="dash-empty-shell">
            <div class="dash-empty-title">Sin Eventos Próximos</div>
            <div class="dash-empty-desc">No hay presentaciones de resultados, juntas ni dividendos programados en los próximos días.</div>
        </div>
        """, unsafe_allow_html=True)
    else:
        _cat_meta = {
            "resultados": {
                "label": "Resultados",
                "accent": "#f87171",
                "color": "#fca5a5",
                "bg": "rgba(239, 68, 68, 0.10)",
                "border": "rgba(248, 113, 113, 0.24)",
            },
            "dividendo": {
                "label": "Dividendo",
                "accent": "#34d399",
                "color": "#6ee7b7",
                "bg": "rgba(16, 185, 129, 0.10)",
                "border": "rgba(52, 211, 153, 0.24)",
            },
            "ex_dividendo": {
                "label": "Ex-Dividendo",
                "accent": "#34d399",
                "color": "#6ee7b7",
                "bg": "rgba(16, 185, 129, 0.10)",
                "border": "rgba(52, 211, 153, 0.24)",
            },
            "junta": {
                "label": "Junta",
                "accent": "#38bdf8",
                "color": "#7dd3fc",
                "bg": "rgba(56, 189, 248, 0.10)",
                "border": "rgba(56, 189, 248, 0.24)",
            },
            "otro": {
                "label": "Corporativo",
                "accent": "#94a3b8",
                "color": "#cbd5e1",
                "bg": "rgba(148, 163, 184, 0.10)",
                "border": "rgba(148, 163, 184, 0.22)",
            },
        }
        _filas_agenda = []
        for _ev in eventos_proximos:
            _imp = _imp_cfg.get(_ev["importancia"], _imp_cfg["info"])
            _cat = _cat_meta.get(_ev.get("tipo", "otro"), _cat_meta["otro"])
            _dias_val = int(_ev.get("dias", 0) or 0)
            if _dias_val <= 0:
                _dias_label = "Hoy"
                _days_style = "color:#fbbf24;background:rgba(245,158,11,0.12);border:1px solid rgba(245,158,11,0.32);"
            elif _dias_val == 1:
                _dias_label = "Mañana"
                _days_style = "color:#fbbf24;background:rgba(245,158,11,0.12);border:1px solid rgba(245,158,11,0.32);"
            elif _dias_val <= 14:
                _dias_label = f"+{_dias_val}d"
                _days_style = "color:#38bdf8;background:rgba(56,189,248,0.13);border:1px solid rgba(56,189,248,0.32);"
            else:
                _dias_label = f"+{_dias_val}d"
                _days_style = "color:#7dd3fc;background:rgba(56,189,248,0.08);border:1px solid rgba(56,189,248,0.22);"

            _f_obj = _ev.get("fecha")
            if hasattr(_f_obj, "day") and hasattr(_f_obj, "month"):
                _day_txt = str(_f_obj.day)
                _mon_txt = _meses_es[_f_obj.month - 1].upper()
            else:
                _parts = str(_ev.get("fecha_str", "")).split()
                _day_txt = _html.escape(_parts[0]) if _parts else "—"
                _mon_txt = _html.escape(_parts[1].upper()) if len(_parts) > 1 else ""

            _emp_t_esc = _html.escape(str(_ev["empresa"] or ""))
            _ev_t_txt = str(_ev["evento"] or "").replace("Presentacion ", "Presentación ")
            _ev_t_esc = _html.escape(_ev_t_txt)

            _filas_agenda.append(
                f'<div class="dash-agenda-row">'
                f'<div class="dash-agenda-left">'
                f'<div class="dash-agenda-date" style="border-top:2px solid {_cat["accent"]};">'
                f'<span class="dash-agenda-day">{_day_txt}</span>'
                f'<span class="dash-agenda-mon">{_mon_txt}</span>'
                f'</div>'
                f'<div class="dash-agenda-main">'
                f'<div class="dash-agenda-title-line">'
                f'<span class="dash-agenda-emp">{_emp_t_esc}</span>'
                f'<span class="dash-agenda-cat" style="color:{_cat["color"]};background:{_cat["bg"]};border:1px solid {_cat["border"]};">{_cat["label"]}</span>'
                f'</div>'
                f'<div class="dash-agenda-desc">{_ev_t_esc}</div>'
                f'</div>'
                f'</div>'
                f'<div class="dash-agenda-right">'
                f'<span class="dash-agenda-days" style="{_days_style}">{_dias_label}</span>'
                f'<span class="dash-agenda-imp" style="color:{_imp["color"]};background:{_imp["bg"]};border:1px solid {_imp["color"]}38;">'
                f'<span class="dash-agenda-dot" style="background:{_imp["color"]};box-shadow:0 0 8px {_imp["color"]}99;"></span>'
                f'{_imp["label"]}</span>'
                f'</div>'
                f'</div>'
            )

        st.html('<div class="dash-agenda-shell">' + "".join(_filas_agenda) + '</div>')

