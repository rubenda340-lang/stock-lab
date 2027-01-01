"""Punto de entrada principal de StockLab"""
import html as _html_app
import streamlit as st
from database.connection import init_db
from views import (
    dashboard,
    empresas,
    watchlist,
    ranking,
    mi_cartera_v2 as mi_cartera,
    ia
)

# 1. Configurar la página de Streamlit (debe ser el primer comando st)
st.set_page_config(
    page_title="StockLab",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# 2. Inicializar la base de datos automáticamente con caché (solo una vez por sesión)
@st.cache_resource
def inicializar_base_datos():
    """Inicializa la base de datos y sincroniza archivos raíz (ads.txt/robots.txt/meta AdSense) una sola vez."""
    try:
        from services.monetization import bootstrap_archivos_raiz_y_meta
        bootstrap_archivos_raiz_y_meta()
    except Exception:
        pass
    init_db()
    return True

if "db_initialized" not in st.session_state:
    inicializar_base_datos()
    st.session_state.db_initialized = True

# 2b. Sincronización y Precarga Global del Ecosistema
#     Se gestiona centralizadamente en la sección 3b (tras inyectar el diseño del Loading Terminal).


# 3. Estilos CSS Globales - Sistema de Diseño StockLab Obsidiana & Oro Bursátil
st.markdown("""
<style>
    /* 0. Carga centralizada de tipografías (una sola vez, evita FOUT en cambio de pestañas) */
    @import url('https://fonts.googleapis.com/css2?family=Newsreader:ital,opsz,wght@0,6..72,500;0,6..72,600;1,6..72,500&family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600;700&display=swap');

    /* 0b. Design Tokens Centralizados — Obsidiana & Oro Bursátil */
    :root {
        --sl-font-display: 'IBM Plex Sans', system-ui, -apple-system, sans-serif;
        --sl-font-serif: 'Newsreader', Georgia, serif;
        --sl-font-body: 'IBM Plex Sans', system-ui, -apple-system, sans-serif;
        --sl-font-mono: 'IBM Plex Mono', 'Consolas', monospace;
        --sl-nav-height: 76px;
        --sl-gutter: clamp(1rem, 3vw, 3.25rem);

        --sl-bg-canvas: #09090b;
        --sl-bg-surface: #0f0f12;
        --sl-bg-elevated: #16161b;
        --sl-bg-sunken: #0b0b0e;
        --sl-bg-topbar: rgba(9, 9, 11, 0.94);
        --sl-surface-glass: linear-gradient(180deg, #111115 0%, #0d0d10 100%);
        --sl-surface-glass-hover: linear-gradient(180deg, #16161c 0%, #101014 100%);

        --sl-border-subtle: rgba(255, 255, 255, 0.065);
        --sl-border-default: #222227;
        --sl-border-hover: rgba(216, 163, 72, 0.44);
        --sl-border-focus: rgba(216, 163, 72, 0.72);

        --sl-text-primary: #e4e3dd;
        --sl-text-heading: #f4f3ee;
        --sl-text-secondary: #a1a1aa;
        --sl-text-muted: #71717a;

        --sl-accent: #d8a348;
        --sl-accent-bright: #e7bc6a;
        --sl-accent-deep: #9e7227;
        --sl-accent-soft: rgba(216, 163, 72, 0.10);
        --sl-accent-border: rgba(216, 163, 72, 0.36);
        --sl-accent-glow: rgba(216, 163, 72, 0.22);

        --sl-pos: #3fb984;
        --sl-pos-soft: rgba(63, 185, 132, 0.11);
        --sl-neg: #e06c65;
        --sl-neg-soft: rgba(224, 108, 101, 0.11);
        --sl-warn: #d8a348;
        --sl-warn-soft: rgba(216, 163, 72, 0.11);
        --sl-violet: #d8a348;
        --sl-violet-soft: rgba(216, 163, 72, 0.10);

        --sl-radius-sm: 4px;
        --sl-radius-md: 6px;
        --sl-radius-lg: 8px;
        --sl-radius-xl: 10px;

        --sl-shadow-card: 0 2px 12px rgba(0, 0, 0, 0.36);
        --sl-shadow-hover: 0 10px 24px -8px rgba(0, 0, 0, 0.58);
        --sl-ease: cubic-bezier(0.22, 1, 0.36, 1);
    }

    html, body {
        background-color: var(--sl-bg-canvas) !important;
        color: var(--sl-text-primary) !important;
        -webkit-font-smoothing: antialiased !important;
        -moz-osx-font-smoothing: grayscale !important;
        text-rendering: optimizeLegibility !important;
    }

    /* 1. Ocultar totalmente Sidebar y controles de colapso */
    section[data-testid="stSidebar"],
    button[data-testid="stSidebarCollapseButton"],
    div[data-testid="collapsedControl"] {
        display: none !important;
    }

    /* 2. Ocultar la barra superior nativa de Streamlit (Deploy / menú) */
    header[data-testid="stHeader"] {
        display: none !important;
    }

    /* La columna vacía equilibra el espacio de la marca en escritorio. */
    section[data-testid="stMain"] [data-testid="stMainBlockContainer"] {
        padding: clamp(.75rem, 1.6vw, 1.6rem) var(--sl-gutter) 3.5rem !important;
        font-family: var(--sl-font-body);
    }
    .st-key-topbar_nav {
        position: fixed !important;
        inset: 0 0 auto !important;
        width: 100% !important;
        height: var(--sl-nav-height) !important;
        box-sizing: border-box;
        padding: 0 var(--sl-gutter) !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        background: var(--sl-bg-topbar) !important;
        backdrop-filter: blur(6px);
        -webkit-backdrop-filter: blur(6px);
        border-bottom: 1px solid #222227;
        box-shadow: 0 4px 18px rgba(0, 0, 0, 0.45);
        transform: translateZ(0);
        will-change: transform;
        contain: layout style;
        z-index: 99999 !important;
    }
    .st-key-topbar_nav > div[data-testid="stVerticalBlock"],
    .st-key-topbar_nav [data-testid="stColumn"] > div[data-testid="stVerticalBlock"] {
        width: 100% !important;
        margin: 0 !important;
        padding: 0 !important;
        gap: 0 !important;
        display: flex !important;
        justify-content: center !important;
    }
    .st-key-topbar_nav [data-testid="stElementContainer"],
    .st-key-topbar_nav [data-testid="stMarkdown"],
    .st-key-topbar_nav [data-testid="stMarkdownContainer"] {
        margin: 0 !important;
        padding: 0 !important;
        display: flex !important;
        align-items: center !important;
    }
    .st-key-topbar_nav::after {
        content: "";
        position: absolute;
        left: 22%;
        right: 22%;
        bottom: -1px;
        height: 1px;
        background: linear-gradient(90deg, transparent, rgba(216, 163, 72, 0.28), transparent);
        pointer-events: none;
    }
    .st-key-topbar_nav [data-testid="stHorizontalBlock"] {
        display: grid !important;
        grid-template-columns: minmax(145px, 1.65fr) minmax(78px, 1.0fr) minmax(74px, 0.96fr) minmax(68px, 0.90fr) minmax(74px, 0.96fr) minmax(82px, 1.05fr) minmax(44px, 0.60fr) minmax(110px, 1.25fr);
        gap: 6px !important;
        align-items: center !important;
        width: 100%;
    }
    .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div {
        width: 100% !important;
        min-width: 0 !important;
    }
    .st-key-topbar_nav .st-key-topbar_btn_cuenta {
        max-width: 138px !important;
        margin-left: auto !important;
    }
    .st-key-topbar_nav .st-key-topbar_btn_cuenta button {
        background: #121216 !important;
        border: 1px solid #2b2b32 !important;
        color: #e4e3dd !important;
        padding: 0 12px !important;
    }
    .st-key-topbar_nav .st-key-topbar_btn_cuenta button:hover {
        border-color: rgba(216, 163, 72, 0.56) !important;
        background: rgba(216, 163, 72, 0.08) !important;
        color: #f4f3ee !important;
    }
    /* Los bloques de Streamlit que envuelven la barra ya aportan tres huecos. */
    .topbar-spacer {
        height: calc(var(--sl-nav-height) - 3rem) !important;
        min-height: calc(var(--sl-nav-height) - 3rem) !important;
        pointer-events: none;
    }
    .stocklab-logo-container {
        position: relative;
        display: inline-flex;
        flex-direction: column;
        justify-content: center;
        height: 38px;
        padding-left: 46px;
        width: max-content;
        text-align: left;
        line-height: 1;
        margin: 0;
    }
    .stocklab-logo-container::before {
        content: "";
        position: absolute;
        left: 0;
        top: 50%;
        transform: translateY(-50%);
        width: 36px;
        height: 36px;
        border-radius: 6px;
        border: 1px solid rgba(216, 163, 72, 0.56);
        background:
            linear-gradient(#9e7227, #9e7227) 8px 20px / 4px 7px no-repeat,
            linear-gradient(#d8a348, #d8a348) 15px 14px / 4px 13px no-repeat,
            linear-gradient(#f3d999, #f3d999) 22px 8px / 4px 19px no-repeat,
            #121215;
        box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06);
        transition: border-color 220ms var(--sl-ease);
    }
    .stocklab-logo-title {
        color: #f4f3ee;
        font: 700 1.28rem/1.05 var(--sl-font-display);
        letter-spacing: -.035em;
    }
    .stocklab-logo-subtitle {
        margin-top: 3px;
        color: #85858e;
        font: 500 .52rem/1 var(--sl-font-mono);
        letter-spacing: .16em;
    }
    @media (max-width: 1120px) {
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] {
            grid-template-columns: minmax(128px, 1.35fr) minmax(72px, 1.0fr) minmax(68px, 0.94fr) minmax(62px, 0.88fr) minmax(68px, 0.94fr) minmax(76px, 1.04fr) minmax(38px, 0.55fr) minmax(86px, 0.95fr);
            gap: 4px !important;
        }
        section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button {
            padding: 0 6px !important;
        }
        .stocklab-logo-container { padding-left: 40px; }
        .stocklab-logo-container::before { width: 32px; height: 32px; }
        .stocklab-logo-title { font-size: 1.14rem; }
        .stocklab-logo-subtitle { font-size: .46rem; letter-spacing: .12em; }
    }

    /* La barra comparte los mismos estados en las seis vistas. */
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button {
        position: relative !important;
        display: flex !important;
        justify-content: center !important;
        align-items: center !important;
        width: 100% !important;
        height: 38px !important;
        min-height: 38px !important;
        padding: 0 10px !important;
        background: transparent !important;
        color: var(--sl-text-secondary) !important;
        border: 1px solid transparent !important;
        border-radius: 5px !important;
        box-shadow: none !important;
        transform: none !important;
        animation: none !important;
        overflow: visible !important;
        transition: background 180ms var(--sl-ease), border-color 180ms var(--sl-ease), color 180ms var(--sl-ease) !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button :is(p, span) {
        font: 500 clamp(.76rem, 1.12vw, .86rem)/1.2 var(--sl-font-body) !important;
        color: inherit !important;
        letter-spacing: -.008em !important;
        white-space: nowrap;
        text-transform: none !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button::before,
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button::after { content: none !important; }
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button:hover {
        color: var(--sl-text-heading) !important;
        background: rgba(255, 255, 255, 0.035) !important;
        border-color: #28282f !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button:is([kind="primary"], [data-testid="baseButton-primary"]) {
        color: #f4f3ee !important;
        background: #141418 !important;
        border-color: rgba(216, 163, 72, 0.36) !important;
        box-shadow: none !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button:is([kind="primary"], [data-testid="baseButton-primary"]) :is(p, span) {
        font-weight: 600 !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button:is([kind="primary"], [data-testid="baseButton-primary"])::after {
        content: "" !important;
        position: absolute !important;
        left: 20% !important;
        right: 20% !important;
        bottom: -1px !important;
        height: 2px !important;
        border-radius: 1px !important;
        background: #d8a348 !important;
        box-shadow: none !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button:focus-visible {
        outline: 2px solid var(--sl-accent-bright) !important;
        outline-offset: 2px !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav .st-key-topbar_btn_cuenta div[data-testid="stButton"] button {
        background: #121216 !important;
        border: 1px solid #2b2b32 !important;
        color: #e4e3dd !important;
    }
    section[data-testid="stMain"] .st-key-topbar_nav .st-key-topbar_btn_cuenta div[data-testid="stButton"] button:hover {
        border-color: rgba(216, 163, 72, 0.56) !important;
        background: rgba(216, 163, 72, 0.08) !important;
        color: #f4f3ee !important;
    }

    /* Ajustes exclusivamente móviles (<= 780px): 0 impacto en escritorio */
    @media (max-width: 780px) {
        :root {
            --sl-nav-height: 126px;
            --sl-gutter: 0.85rem;
        }
        .st-key-topbar_nav {
            height: auto !important;
            min-height: var(--sl-nav-height) !important;
            padding: 8px 12px 9px !important;
            align-items: stretch !important;
        }
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] {
            grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
            grid-template-rows: auto auto auto !important;
            row-gap: 5px !important;
            column-gap: 5px !important;
            align-items: center !important;
        }
        /* Fila 1: Marca (izq, 2 cols) + Botón de cuenta (der, 1 col) */
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(1) {
            grid-column: 1 / 3 !important;
            grid-row: 1 !important;
            padding-bottom: 3px !important;
        }
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(8) {
            grid-column: 3 / 4 !important;
            grid-row: 1 !important;
            padding-bottom: 3px !important;
        }
        /* Fila 2: Dashboard · Empresas · Ranking */
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(2) { grid-column: 1 !important; grid-row: 2 !important; }
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(3) { grid-column: 2 !important; grid-row: 2 !important; }
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(4) { grid-column: 3 !important; grid-row: 2 !important; }
        /* Fila 3: Watchlist · Mi Cartera · IA */
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(5) { grid-column: 1 !important; grid-row: 3 !important; }
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(6) { grid-column: 2 !important; grid-row: 3 !important; }
        .st-key-topbar_nav [data-testid="stHorizontalBlock"] > div:nth-child(7) { grid-column: 3 !important; grid-row: 3 !important; }

        .st-key-topbar_nav .st-key-topbar_btn_cuenta {
            max-width: 100% !important;
            margin-left: auto !important;
        }
        section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button {
            height: 32px !important;
            min-height: 32px !important;
            padding: 0 6px !important;
            border-radius: 5px !important;
            background: #121216 !important;
            border-color: #222227 !important;
            overflow: hidden !important;
        }
        section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button:is([kind="primary"], [data-testid="baseButton-primary"]) {
            background: #18181d !important;
            border-color: rgba(216, 163, 72, 0.48) !important;
            overflow: visible !important;
        }
        section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button > div {
            min-width: 0 !important;
            max-width: 100% !important;
            overflow: hidden !important;
        }
        section[data-testid="stMain"] .st-key-topbar_nav div[data-testid="stButton"] button :is(p, span) {
            font-size: 0.74rem !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
            max-width: 100% !important;
        }
        section[data-testid="stMain"] .st-key-topbar_nav .st-key-topbar_btn_cuenta div[data-testid="stButton"] button {
            height: 30px !important;
            min-height: 30px !important;
            padding: 0 8px !important;
            background: #141418 !important;
            border-color: #2e2e36 !important;
        }
        .stocklab-logo-container {
            height: 30px;
            padding-left: 36px;
        }
        .stocklab-logo-container::before {
            display: block;
            width: 28px;
            height: 28px;
            border-radius: 5px;
            background:
                linear-gradient(#9e7227, #9e7227) 6px 15px / 3px 6px no-repeat,
                linear-gradient(#d8a348, #d8a348) 12px 10px / 3px 11px no-repeat,
                linear-gradient(#f3d999, #f3d999) 18px 6px / 3px 15px no-repeat,
                #121215;
        }
        .stocklab-logo-title {
            font-size: 1.08rem;
        }
        .stocklab-logo-subtitle {
            font-size: .46rem;
            letter-spacing: .12em;
            margin-top: 2px;
        }
        .topbar-spacer {
            height: calc(var(--sl-nav-height) - 2.2rem) !important;
            min-height: calc(var(--sl-nav-height) - 2.2rem) !important;
        }
        /* Separación vertical limpia cuando las columnas se apilan en móvil */
        section[data-testid="stMain"] [data-testid="stHorizontalBlock"]:not(.st-key-topbar_nav [data-testid="stHorizontalBlock"]) {
            row-gap: 14px !important;
        }
        /* Evita que pestañas con scroll horizontal recorten la primera opción a la izquierda */
        [data-testid="stMain"] .stTabs [data-baseweb="tab-list"] {
            justify-content: flex-start !important;
        }
    }

    section[data-testid="stMain"] {
        position: relative !important;
        background-color: var(--sl-bg-canvas) !important;
        background-image: none !important;
        scroll-behavior: auto !important;
    }
    /* Iluminación ambiental discreta sobre obsidiana mate (0 ms de repintado al hacer scroll) */
    section[data-testid="stMain"]::before {
        content: "";
        position: fixed;
        inset: 0;
        pointer-events: none;
        z-index: 0;
        background-image:
            radial-gradient(ellipse 68% 300px at 50% 0%, rgba(216, 163, 72, 0.032), transparent 72%);
        transform: translateZ(0);
    }
    section[data-testid="stMain"] > * {
        position: relative;
        z-index: 1;
    }
    .sl-page-header {
        position: relative;
        display: flex;
        flex-wrap: wrap;
        align-items: baseline;
        gap: .45rem 1.35rem;
        padding: .3rem 0 1.15rem;
        margin-bottom: .65rem;
        border-bottom: 1px solid var(--sl-border-default);
    }
    .sl-page-header::after {
        content: "";
        position: absolute;
        bottom: -1px;
        left: 0;
        width: 3.5rem;
        height: 2px;
        border-radius: 1px;
        background: #d8a348;
        box-shadow: none;
    }
    [data-testid="stMain"] .sl-page-header .sl-page-title {
        margin: 0 !important;
        padding: 0 !important;
        background: none !important;
        -webkit-background-clip: initial !important;
        -webkit-text-fill-color: #f4f3ee !important;
        background-clip: initial !important;
        color: #f4f3ee !important;
        font: 500 clamp(1.85rem, 2.7vw, 2.4rem)/1.12 var(--sl-font-serif) !important;
        letter-spacing: -.022em !important;
    }
    [data-testid="stMain"] .sl-page-header .sl-page-subtitle {
        margin: 0 !important;
        padding: 0 !important;
        color: var(--sl-text-secondary) !important;
        font: 400 .90rem/1.55 var(--sl-font-body) !important;
        letter-spacing: 0 !important;
    }
    [data-testid="stMain"] .sl-section-title {
        display: flex !important;
        flex-wrap: wrap !important;
        align-items: center !important;
        gap: .45rem .7rem !important;
        margin: 1.25rem 0 .9rem !important;
        color: var(--sl-text-heading) !important;
        font: 600 1.04rem/1.35 var(--sl-font-display) !important;
        padding: 0 !important;
        letter-spacing: -.018em !important;
    }
    .sl-section-title::before {
        content: "" !important;
        display: inline-block !important;
        width: 2.5px !important;
        height: 0.95rem !important;
        border-radius: 1px !important;
        background: #d8a348 !important;
        box-shadow: none !important;
        flex-shrink: 0 !important;
    }
    .sl-kpi-grid {
        display: grid;
        grid-template-columns: repeat(var(--sl-columns), minmax(0, 1fr));
        gap: clamp(.75rem, 1.3vw, 1.15rem);
        margin: 1rem 0 1.55rem;
        contain: layout style;
    }
    .sl-kpi-card {
        --sl-kpi-accent: #e7bc6a;
        min-width: 0;
        position: relative;
        text-align: center;
        padding: clamp(1.1rem, 1.8vw, 1.55rem) 1rem;
        border: 1px solid var(--sl-border-default);
        border-radius: var(--sl-radius-lg);
        background: #0f0f12;
        box-shadow: var(--sl-shadow-card);
        overflow: hidden;
        transition: transform 200ms var(--sl-ease), border-color 200ms var(--sl-ease), background 200ms var(--sl-ease);
    }
    .sl-kpi-card::before {
        content: "";
        position: absolute;
        top: 0;
        left: 0;
        right: 0;
        height: 2px;
        background: var(--sl-kpi-accent);
        opacity: 0.55;
        transition: opacity 200ms var(--sl-ease);
    }
    .sl-kpi-card:hover {
        transform: translateY(-2px);
        background: #131317;
        border-color: color-mix(in srgb, var(--sl-kpi-accent) 46%, #2a2a32);
        box-shadow: var(--sl-shadow-hover);
    }
    .sl-kpi-card:hover::before {
        opacity: 1;
    }
    .sl-kpi-value {
        color: var(--sl-kpi-accent);
        font: 600 clamp(1.6rem, 2.5vw, 2.22rem)/1.18 var(--sl-font-mono);
        font-variant-numeric: tabular-nums;
        letter-spacing: -.04em;
        overflow-wrap: anywhere;
        text-shadow: none;
    }
    .sl-kpi-label {
        margin-top: .68rem;
        color: #d4d4d8;
        font: 600 .69rem/1.4 var(--sl-font-mono);
        text-transform: uppercase;
        letter-spacing: .10em;
    }
    .sl-kpi-caption {
        margin-top: .28rem;
        color: var(--sl-text-muted);
        font: 400 .78rem/1.4 var(--sl-font-body);
    }
    @media (max-width: 740px) {
        .sl-page-header { flex-direction: column; gap: .45rem; }
        .sl-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        .sl-kpi-card:last-child:nth-child(odd) { grid-column: 1 / -1; }
    }
    @media (prefers-reduced-motion: reduce) {
        .sl-click-curtain, .sl-transition-curtain { display: none !important; }
        [class*="st-key-stocklab_page_"] *,
        [class*="st-key-stocklab_page_"] *::before,
        [class*="st-key-stocklab_page_"] *::after,
        .st-key-topbar_nav button {
            animation-duration: .01ms !important;
            animation-iteration-count: 1 !important;
            transition-duration: .01ms !important;
        }
    }

    /* 6. Bloqueo de overflow horizontal */
    html, body, section[data-testid="stMain"], .main {
        overflow-x: hidden !important;
    }

    /* ═══════════════════════════════════════════════════════════════════
       ✨ STOCKLAB TRANSICIÓN EDITORIAL NEÓN — SIN PANTALLAS FANTASMA
       ═══════════════════════════════════════════════════════════════════ */
    /* Ocultar inmediatamente el área anterior marcada como stale por Streamlit */
    [data-stale="true"]:has([class*="st-key-stocklab_page_"]),
    [class*="st-key-stocklab_page_"][data-stale="true"],
    [data-stale="true"]:has(.st-key-sl_live_bar),
    .st-key-sl_live_bar[data-stale="true"] {
        display: none !important;
    }

    .sl-click-curtain,
    .sl-blocking-curtain {
        position: fixed !important;
        top: var(--sl-nav-height) !important;
        left: 0 !important;
        width: 100vw !important;
        height: calc(100vh - var(--sl-nav-height)) !important;
        background: rgba(9, 9, 11, 0.96) !important;
        backdrop-filter: blur(12px) !important;
        -webkit-backdrop-filter: blur(12px) !important;
        z-index: 99990 !important;
        pointer-events: none !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        opacity: 1 !important;
        transition: opacity 220ms ease !important;
    }
    .sl-click-curtain.sl-curtain-out {
        opacity: 0 !important;
    }

    .sl-transition-beam {
        position: absolute !important;
        top: 0 !important;
        left: 0 !important;
        width: 100% !important;
        height: 2px !important;
        background: linear-gradient(90deg, transparent 0%, #d8a348 48%, #f3d999 56%, transparent 100%) !important;
        box-shadow: none !important;
        animation: sl-beam-loop 1.25s ease-in-out infinite !important;
    }
    @keyframes sl-beam-loop {
        0%   { opacity: 0.30; transform: translateX(-35%) scaleX(0.45); }
        50%  { opacity: 0.95; transform: translateX(0%) scaleX(0.85); }
        100% { opacity: 0.30; transform: translateX(35%) scaleX(0.45); }
    }
    .sl-click-curtain .sl-transition-badge,
    .sl-blocking-curtain .sl-transition-badge {
        animation: sl-badge-breathe 1.3s ease-in-out infinite !important;
    }
    @keyframes sl-badge-breathe {
        0%, 100% { opacity: 0.88; transform: scale(0.992); }
        50%      { opacity: 1; transform: scale(1.008); }
    }

    .sl-transition-badge {
        display: inline-flex !important;
        align-items: center !important;
        gap: 14px !important;
        padding: 14px 26px !important;
        background: #0f0f12 !important;
        border: 1px solid #2a2a31 !important;
        border-radius: 8px !important;
        box-shadow: 0 20px 48px rgba(0, 0, 0, 0.72) !important;
        animation: sl-badge-pulse 0.36s var(--sl-ease) forwards !important;
        user-select: none !important;
    }

    .sl-transition-badge-icon {
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        width: 36px !important;
        height: 36px !important;
        border-radius: 6px !important;
        background: rgba(216, 163, 72, 0.10) !important;
        border: 1px solid rgba(216, 163, 72, 0.36) !important;
        box-shadow: none !important;
        flex-shrink: 0 !important;
    }

    .sl-transition-badge-text {
        display: flex !important;
        flex-direction: row !important;
        align-items: center !important;
        gap: 11px !important;
        line-height: 1.2 !important;
    }

    .sl-badge-brand {
        font-family: 'IBM Plex Sans', sans-serif !important;
        font-size: 1.06rem !important;
        font-weight: 700 !important;
        letter-spacing: -0.02em !important;
        color: #f4f3ee !important;
    }

    .sl-badge-status {
        font-family: 'IBM Plex Mono', monospace !important;
        font-size: 0.84rem !important;
        font-weight: 600 !important;
        letter-spacing: 0.10em !important;
        color: #e7bc6a !important;
        text-transform: uppercase !important;
    }

    @media (max-width: 640px) {
        .sl-transition-badge {
            gap: 12px !important;
            padding: 12px 20px !important;
        }
        .sl-transition-badge-icon {
            width: 32px !important;
            height: 32px !important;
        }
        .sl-badge-brand {
            font-size: 0.96rem !important;
        }
        .sl-badge-status {
            font-size: 0.76rem !important;
        }
    }

    @keyframes sl-badge-pulse {
        0%   { opacity: 0.85; transform: scale(0.98); }
        45%  { opacity: 1; transform: scale(1.0); }
        100% { opacity: 0; transform: scale(1.01); }
    }

    @keyframes sl-page-fade {
        0%   { opacity: 1; visibility: visible; }
        45%  { opacity: 0.92; visibility: visible; }
        100% { opacity: 0; visibility: hidden; }
    }

    @keyframes sl-beam-sweep {
        0%   { opacity: 0.35; transform: scaleX(0.25); }
        55%  { opacity: 0.85; transform: scaleX(1); }
        100% { opacity: 0; transform: scaleX(1); }
    }

    /* ═══════════════════════════════════════════════════════════════════
       💎 STOCKLAB LOADING TERMINAL — Global Fullscreen Sync Overlay
       ═══════════════════════════════════════════════════════════════════ */

    /* 1. Silenciar widgets de depuración y estado nativos de Streamlit */
    [data-testid="stStatusWidget"],
    div[data-testid="stStatusWidget"],
    .stStatusWidget,
    div[data-testid="stToolbar"] {
        display: none !important;
        visibility: hidden !important;
    }

    /* 2. Keyframe de giro suave */
    @keyframes sl-terminal-spin {
        0%   { transform: rotate(0deg); }
        100% { transform: rotate(360deg); }
    }

    /* 3. Overlay Fullscreen para st.spinner (centrado óptico exacto en X e Y con 100dvh) */
    div[data-testid="stSpinner"] {
        position: fixed !important;
        inset: 0 !important;
        top: 0 !important;
        right: 0 !important;
        bottom: 0 !important;
        left: 0 !important;
        width: 100vw !important;
        height: 100dvh !important;
        min-height: 100dvh !important;
        background: rgba(9, 9, 11, 0.92) !important;
        backdrop-filter: blur(12px) !important;
        -webkit-backdrop-filter: blur(12px) !important;
        z-index: 999999 !important;
        display: flex !important;
        flex-direction: column !important;
        align-items: center !important;
        justify-content: center !important;
        margin: 0 !important;
        padding: 0 16px 3dvh 16px !important;
        box-sizing: border-box !important;
        pointer-events: all !important;
    }

    /* 4. Caja Flotante Central del Terminal — Obsidiana & Oro con emblema StockLab */
    div[data-testid="stSpinner"] > div {
        display: flex !important;
        flex-direction: column !important;
        align-items: center !important;
        justify-content: center !important;
        gap: 0 !important;
        background:
            url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 36 36'%3E%3Crect x='0.75' y='0.75' width='34.5' height='34.5' rx='6' fill='%23121215' stroke='%23d8a348' stroke-opacity='0.60' stroke-width='1.2'/%3E%3Crect x='8.5' y='20' width='4' height='7.5' rx='1' fill='%239e7227'/%3E%3Crect x='16' y='14' width='4' height='13.5' rx='1' fill='%23d8a348'/%3E%3Crect x='23.5' y='8' width='4' height='19.5' rx='1' fill='%23f3d999'/%3E%3C/svg%3E") center 48px / 34px 34px no-repeat,
            #0f0f12 !important;
        background-origin: padding-box !important;
        border: 1px solid #26262d !important;
        border-top: 2px solid #d8a348 !important;
        border-radius: 10px !important;
        padding: 34px 36px !important;
        max-width: 440px !important;
        width: 100% !important;
        text-align: center !important;
        position: relative !important;
        box-sizing: border-box !important;
        box-shadow: 0 28px 64px rgba(0, 0, 0, 0.78) !important;
    }

    /* Ocultar icono/círculo nativo pequeño de Streamlit */
    div[data-testid="stSpinner"] [data-testid="stSpinnerIcon"],
    div[data-testid="stSpinner"] span[class*="ewh6kot"],
    div[data-testid="stSpinner"] svg,
    div[data-testid="stSpinner"] i,
    div[data-testid="stSpinner"] [role="progressbar"],
    div[data-testid="stSpinner"] > div > *:first-child:not(:last-child) {
        display: none !important;
        visibility: hidden !important;
        width: 0 !important;
        height: 0 !important;
        opacity: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }

    /* 5. Anillo Giratorio Oro Bursátil rodeando el emblema de StockLab */
    div[data-testid="stSpinner"] > div::before {
        content: '' !important;
        display: block !important;
        width: 62px !important;
        height: 62px !important;
        box-sizing: border-box !important;
        border-radius: 50% !important;
        border: 2px solid rgba(255, 255, 255, 0.08) !important;
        border-top: 2px solid #d8a348 !important;
        border-right: 2px solid #f3d999 !important;
        box-shadow: none !important;
        animation: sl-terminal-spin 0.85s cubic-bezier(0.5, 0.15, 0.45, 0.85) infinite !important;
        margin: 0 auto 18px auto !important;
        order: -2 !important;
    }

    /* 6. Subtítulo Institucional Superior */
    div[data-testid="stSpinner"] > div::after {
        content: 'STOCKLAB TERMINAL' !important;
        display: block !important;
        font-family: 'IBM Plex Mono', monospace !important;
        font-size: 0.65rem !important;
        font-weight: 600 !important;
        letter-spacing: 0.20em !important;
        color: #85858e !important;
        text-transform: uppercase !important;
        margin-bottom: 6px !important;
        order: -1 !important;
    }

    /* 7. Tipografía Contextual Dinámica */
    div[data-testid="stSpinner"] > div > *,
    div[data-testid="stSpinner"] > div span,
    div[data-testid="stSpinner"] > div div,
    div[data-testid="stSpinner"] > div p {
        font-family: 'IBM Plex Sans', system-ui, -apple-system, sans-serif !important;
        color: #f4f3ee !important;
        font-size: 0.94rem !important;
        font-weight: 500 !important;
        letter-spacing: -0.01em !important;
        line-height: 1.5 !important;
        margin: 0 !important;
        padding: 0 !important;
    }
</style>
""", unsafe_allow_html=True)

# 3a. Puerta de Autenticación Multiusuario (solo activa si Supabase está configurado)
from services.auth_service import (
    get_current_user as _get_auth_user,
    is_cloud_auth_enabled as _is_cloud_auth,
    is_cloud_user_authenticated as _is_cloud_authed,
    is_guest_mode as _is_guest_mode,
    sync_auth_cookie as _sync_auth_cookie,
)

if _is_cloud_auth() and not _is_cloud_authed() and not _is_guest_mode():
    from views.auth import show_auth_gate
    show_auth_gate()
    st.stop()

# 3b. Precarga Global Unificada del Ecosistema StockLab (StockLab Loading Terminal)
#     Si las cachés globales del servidor ya están calientes (< 4 min, p. ej. al pulsar F5
#     o entrar un segundo usuario), evita mostrar la pantalla de espera completa y solo
#     sincroniza en silencio los tickers propios del usuario actual.
if "_ecosistema_precargado" not in st.session_state:
    try:
        from services.prewarm import (
            esta_ecosistema_caliente,
            precargar_datos_usuario_actual,
            precargar_ecosistema_completo,
        )
        if esta_ecosistema_caliente():
            precargar_datos_usuario_actual()
        else:
            with st.spinner("Sincronizando datos de StockLab"):
                precargar_ecosistema_completo()
    except Exception as e:
        print(f"[PREWARM ERROR] {e}")
    st.session_state["_ecosistema_precargado"] = True
    st.session_state["_eventos_sincronizados"] = True

# 4. Definición de Menú y Vistas disponibles (Sin Emojis)
opciones_menu = {
    "Dashboard": dashboard,
    "Empresas": empresas,
    "Ranking": ranking,
    "Watchlist": watchlist,
    "Mi Cartera": mi_cartera,
    "IA": ia
}

paginas = list(opciones_menu.keys())

# Inicializar estado del menú si no existe
if "menu_activo" not in st.session_state:
    pagina_desde_url = st.query_params.get("page", None)
    st.session_state["menu_activo"] = pagina_desde_url if pagina_desde_url in paginas else "Dashboard"

# Mapeador defensivo para soportar llamadas con emojis, alias o nombres antiguos de callbacks
normalizar_menu = {
    "📊 Dashboard": "Dashboard",
    "🏢 Empresas": "Empresas",
    "🎯 Watchlist": "Watchlist",
    "🏆 Ranking": "Ranking",
    "💼 Mi Cartera": "Mi Cartera",
    "🤖 Inteligencia Artificial": "IA",
    "Inteligencia Artificial": "IA",
    "🤖 IA": "IA",
    "IA": "IA",
    "Panel de Análisis": "IA",
    "Análisis": "IA",
    "Configuración": "Dashboard",
    "⚙️ Configuración": "Dashboard"
}
if st.session_state["menu_activo"] in normalizar_menu:
    st.session_state["menu_activo"] = normalizar_menu[st.session_state["menu_activo"]]

# 5. Callback de navegación (evita doble rerun — patrón on_click)
def _cambiar_pagina(pagina):
    st.session_state["menu_activo"] = pagina

# Detección de cambio de área para la transición fluida de 0.5s
if "menu_activo_anterior" not in st.session_state:
    st.session_state["menu_activo_anterior"] = st.session_state["menu_activo"]
    es_cambio_de_area = False
else:
    es_cambio_de_area = (st.session_state["menu_activo_anterior"] != st.session_state["menu_activo"])
    st.session_state["menu_activo_anterior"] = st.session_state["menu_activo"]

# 6. Renderizado Nativo de Topbar Superior
with st.container(key="topbar_nav"):
    cols = st.columns([2.2, 1, 1, 1, 1, 1, 1, 2.2], vertical_alignment="center")
    
    # Columna 0: Logo StockLab + TERMINAL DE INVERSIÓN
    with cols[0]:
        st.markdown(
            '<div class="stocklab-logo-container">'
            '<div class="stocklab-logo-title">StockLab</div>'
            '<div class="stocklab-logo-subtitle">TERMINAL DE INVERSIÓN</div>'
            '</div>',
            unsafe_allow_html=True,
        )
    
    # Columnas 1-6: Tabs de Navegación Nativas (100% Streamlit st.button + on_click)
    for idx, pag in enumerate(paginas):
        with cols[idx + 1]:
            es_activa = st.session_state["menu_activo"] == pag
            tipo_boton = "primary" if es_activa else "secondary"
            st.button(
                pag,
                key=f"topbar_nav_{pag}",
                use_container_width=True,
                type=tipo_boton,
                on_click=_cambiar_pagina,
                args=(pag,)
            )

    # Columna 7: Acceso compacto a Mi Cuenta y Alertas (alineado a la derecha sin columnas anidadas)
    with cols[7]:
        _u_top = _get_auth_user()
        if _is_guest_mode():
            _lbl_cuenta = "Invitado"
        else:
            _lbl_cuenta = (
                (_u_top.get("name", "").split()[0][:12] if _u_top and _u_top.get("name") else "Mi Cuenta")
                if _u_top
                else "Cuenta"
            )
        if st.button(_lbl_cuenta, key="topbar_btn_cuenta", use_container_width=True, type="secondary"):
            st.session_state["mostrar_modal_cuenta"] = True

st.markdown("<div class='topbar-spacer'></div>", unsafe_allow_html=True)

if st.session_state.pop("mostrar_modal_cuenta", False):
    from views.cuenta import mostrar_modal_cuenta
    mostrar_modal_cuenta()

# Delegación de clic en document (0 ms, sin selectores :not complejos ni race conditions)
st.html("""
<script>
(function() {
    if (window.__slNavDelegated) return;
    window.__slNavDelegated = true;
    document.addEventListener('click', function(ev) {
        try {
            const btn = ev.target && ev.target.closest ? ev.target.closest('button') : null;
            if (!btn) return;
            if (!btn.closest('.st-key-topbar_nav')) return;
            if (btn.closest('.st-key-topbar_btn_cuenta')) return;
            const kind = btn.getAttribute('kind') || '';
            const tid = btn.getAttribute('data-testid') || '';
            if (kind === 'primary' || tid.includes('primary')) return;

            const prev = document.getElementById('sl-click-curtain');
            if (prev) prev.remove();
            const dest = (btn.innerText || 'TERMINAL').trim().toUpperCase();
            const curtain = document.createElement('div');
            curtain.id = 'sl-click-curtain';
            curtain.className = 'sl-click-curtain';
            curtain.innerHTML =
                '<div class="sl-transition-beam"></div>' +
                '<div class="sl-transition-badge">' +
                    '<div class="sl-transition-badge-icon">' +
                        '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#d8a348" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
                            '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"></polyline>' +
                        '</svg>' +
                    '</div>' +
                    '<div class="sl-transition-badge-text">' +
                        '<span class="sl-badge-brand">StockLab</span>' +
                        '<span class="sl-badge-status"></span>' +
                    '</div>' +
                '</div>';
            const statusEl = curtain.querySelector('.sl-badge-status');
            if (statusEl) statusEl.textContent = dest;
            document.body.appendChild(curtain);
            setTimeout(() => {
                if (curtain && curtain.parentNode) curtain.remove();
            }, 18000);
        } catch (e) {}
    }, true);
})();
</script>
""", unsafe_allow_javascript=True)

# 6. Cortina bloqueante nativa de servidor (st.empty) + renderizado de vista aislada
st.session_state.pop("_sl_auth_scrolled_top", None)
_curtain_slot = st.empty()
if es_cambio_de_area:
    _nombre_mod = _html_app.escape(str(st.session_state.get("menu_activo", "TERMINAL")).upper())
    _curtain_slot.markdown(
        f'<div class="sl-blocking-curtain">'
        f'<div class="sl-transition-beam"></div>'
        f'<div class="sl-transition-badge">'
        f'<div class="sl-transition-badge-icon">'
        f'<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#d8a348" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
        f'<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"></polyline>'
        f'</svg></div>'
        f'<div class="sl-transition-badge-text">'
        f'<span class="sl-badge-brand">StockLab</span>'
        f'<span class="sl-badge-status">{_nombre_mod}</span>'
        f'</div></div></div>',
        unsafe_allow_html=True,
    )

try:
    if st.session_state["menu_activo"] in opciones_menu:
        try:
            from services.live_refresh import render_barra_actualizacion_live
            render_barra_actualizacion_live(st.session_state["menu_activo"])
        except Exception:
            pass
        with st.container(key=f"stocklab_page_{st.session_state['menu_activo']}"):
            opciones_menu[st.session_state["menu_activo"]].show()
finally:
    if es_cambio_de_area:
        _curtain_slot.empty()

# 6-bis. Retirar también la cortina instantánea de clic SOLO tras concluir show()
import time as _sl_curtain_time
_curtain_done_nonce = _sl_curtain_time.time_ns()
st.html(
    f"""
    <script>
    /* sl-curtain-done-{_curtain_done_nonce} */
    (function() {{
        const c = document.getElementById('sl-click-curtain');
        if (c) {{
            c.classList.add('sl-curtain-out');
            setTimeout(() => {{
                if (c && c.parentNode) c.remove();
            }}, 220);
        }}
    }})();
    </script>
    """,
    unsafe_allow_javascript=True,
)

# 6a. Regla global segura de inicio arriba (scroll-to-top) en cambios de área o ficha de empresa
_menu_sig = st.session_state.get("menu_activo")
_emp_sig = (
    st.session_state.get("selector_global_empresas", "--- Seleccione una empresa ---")
    if _menu_sig == "Empresas"
    else None
)
_vista_sig_actual = (_menu_sig, _emp_sig)
if st.session_state.get("_sl_last_view_sig") != _vista_sig_actual:
    st.session_state["_sl_last_view_sig"] = _vista_sig_actual
    import time as _sl_time
    _scroll_nonce = _sl_time.time_ns()
    st.html(
        f"""
        <script>
        /* sl-scroll-top-{_scroll_nonce} */
        (function() {{
            function resetTop() {{
                try {{ window.scrollTo({{ top: 0, left: 0, behavior: 'instant' }}); }} catch (e) {{ window.scrollTo(0, 0); }}
                if (document.documentElement) document.documentElement.scrollTop = 0;
                if (document.body) document.body.scrollTop = 0;
                var sels = [
                    'section[data-testid="stMain"]',
                    'div[data-testid="stAppViewContainer"]',
                    'div[data-testid="stApp"]',
                    '.main'
                ];
                for (var i = 0; i < sels.length; i++) {{
                    var el = document.querySelector(sels[i]);
                    if (el && el.scrollTop > 0) {{
                        try {{ el.scrollTo({{ top: 0, left: 0, behavior: 'instant' }}); }} catch (e) {{ el.scrollTop = 0; }}
                    }}
                }}
            }}
            resetTop();
            requestAnimationFrame(resetTop);
            setTimeout(resetTop, 80);
            setTimeout(resetTop, 220);
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )

# 6b. Bloque publicitario discreto (solo si AdSense está activo y la cuenta NO tiene sin_anuncios=True)
try:
    from services.monetization import (
        obtener_url_apoyo as _obtener_url_apoyo,
        render_banner_adsense_discreto as _render_banner_adsense,
    )
    _render_banner_adsense()
    _url_apoyo = _obtener_url_apoyo()
except Exception:
    _url_apoyo = ""

_link_apoyo_footer = (
    f' · <a href="{_url_apoyo}" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;font-weight:600;">Apoyar StockLab</a>'
    if _url_apoyo
    else ""
)

# 6c. Pie institucional discreto — Aviso informativo y de responsabilidad
_static_prefix = "" if is_cloud_auth_enabled() else "/app/static"
_portal_href = "/" if is_cloud_auth_enabled() else "/app/static/inicio.html"
st.markdown(
    f"""
    <div style="margin-top:3.2rem;padding-top:1.1rem;border-top:1px solid #222227;
                display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;
                font-family:'IBM Plex Sans',sans-serif;font-size:0.73rem;color:#71717a;letter-spacing:0.005em;">
        <span>StockLab · Plataforma de seguimiento y análisis bursátil · <a href="{_portal_href}" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Portal y Guías</a> · <a href="{_static_prefix}/guia-bolsa-espanola.html" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Guía Bolsa y Brókers</a> · <a href="{_static_prefix}/sobre-stocklab.html" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Sobre StockLab</a> · <a href="{_static_prefix}/privacidad.html" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Privacidad</a> · <a href="{_static_prefix}/condiciones.html" target="_blank" rel="noopener" style="color:#e7bc6a;text-decoration:none;">Condiciones</a>{_link_apoyo_footer}</span>
        <span>Aviso informativo: los datos, métricas y señales no constituyen asesoramiento financiero ni recomendación de inversión.</span>
    </div>
    """,
    unsafe_allow_html=True,
)
_sync_auth_cookie()

# 7. Armonización Final Global — Tipografía, Superficies, Controles y Separadores (6 Áreas)
st.markdown("""
<style>
    /* Números tabulares simétricos en KPIs, métricas y celdas financieras */
    div[data-testid="stMetricValue"],
    div[data-testid="stMetricDelta"],
    .kpi-hero-value,
    .kpi-num,
    .sl-kpi-value,
    .ia-hist-kpi-value,
    .ia-mono-val,
    .rnk-price,
    .score-badge {
        font-variant-numeric: tabular-nums !important;
    }

    /* Jerarquía tipográfica 100% homogénea en las 6 áreas (IBM Plex Sans + Newsreader) */
    section[data-testid="stMain"] h1:not(.sl-page-title),
    section[data-testid="stMain"] .stMarkdown h1:not(.sl-page-title),
    section[data-testid="stMain"] h2:not(.sl-section-title),
    section[data-testid="stMain"] .stMarkdown h2:not(.sl-section-title),
    section[data-testid="stMain"] h3,
    section[data-testid="stMain"] .stMarkdown h3 {
        background: none !important;
        -webkit-background-clip: initial !important;
        -webkit-text-fill-color: initial !important;
        background-clip: initial !important;
        text-shadow: none !important;
        font-family: var(--sl-font-display) !important;
        color: var(--sl-text-heading) !important;
        letter-spacing: -0.022em !important;
    }
    section[data-testid="stMain"] h2:not(.sl-section-title),
    section[data-testid="stMain"] .stMarkdown h2:not(.sl-section-title) {
        color: #f4f3ee !important;
    }
    section[data-testid="stMain"] h3,
    section[data-testid="stMain"] .stMarkdown h3 {
        color: #e4e3dd !important;
    }

    /* Títulos de página y sección idénticos en las 6 áreas (autoridad de cascada final) */
    section[data-testid="stMain"] [data-testid="stMainBlockContainer"],
    section[data-testid="stMain"] .block-container {
        padding-top: 1.45rem !important;
    }
    @media (max-width: 768px) {
        section[data-testid="stMain"] [data-testid="stMainBlockContainer"],
        section[data-testid="stMain"] .block-container {
            padding-top: 0.95rem !important;
        }
    }
    /* Colapsar contenedores que solo inyectan <style> dentro de cada vista para 0px de desvío vertical */
    [class*="st-key-stocklab_page_"] div[data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] > [data-testid="stMarkdownContainer"] > style:only-child),
    [class*="st-key-stocklab_page_"] div[data-testid="stElementContainer"]:has(> [data-testid="stHtml"] > style:only-child) {
        display: none !important;
    }
    section[data-testid="stMain"] .sl-page-header {
        margin-top: 0 !important;
        padding-top: 0.3rem !important;
    }
    /* Alineación vertical exacta (eje Y) en TODOS los st.toggle y st.checkbox de la app */
    section[data-testid="stMain"] div[data-testid="stCheckbox"],
    section[data-testid="stMain"] div[data-testid="stToggle"],
    div[data-testid="stDialog"] div[data-testid="stCheckbox"],
    div[data-testid="stDialog"] div[data-testid="stToggle"] {
        display: flex !important;
        align-items: center !important;
    }
    section[data-testid="stMain"] label[data-baseweb="checkbox"],
    div[data-testid="stDialog"] label[data-baseweb="checkbox"] {
        display: inline-flex !important;
        align-items: center !important;
        min-height: 0 !important;
        margin-top: 0 !important;
        margin-bottom: 0 !important;
        padding: 2px 0 !important;
    }
    section[data-testid="stMain"] label[data-baseweb="checkbox"] > span,
    div[data-testid="stDialog"] label[data-baseweb="checkbox"] > span {
        margin-top: 0 !important;
        margin-bottom: 0 !important;
        align-self: center !important;
    }
    section[data-testid="stMain"] label[data-baseweb="checkbox"] > div,
    section[data-testid="stMain"] label[data-baseweb="checkbox"] [data-testid="stWidgetLabel"],
    section[data-testid="stMain"] label[data-baseweb="checkbox"] [data-testid="stMarkdownContainer"],
    section[data-testid="stMain"] div[data-testid="stCheckbox"] [data-testid="stTooltipIcon"],
    section[data-testid="stMain"] div[data-testid="stCheckbox"] [data-testid="stTooltipHoverTarget"],
    div[data-testid="stDialog"] label[data-baseweb="checkbox"] > div,
    div[data-testid="stDialog"] label[data-baseweb="checkbox"] [data-testid="stWidgetLabel"],
    div[data-testid="stDialog"] label[data-baseweb="checkbox"] [data-testid="stMarkdownContainer"],
    div[data-testid="stDialog"] div[data-testid="stCheckbox"] [data-testid="stTooltipIcon"],
    div[data-testid="stDialog"] div[data-testid="stCheckbox"] [data-testid="stTooltipHoverTarget"] {
        display: inline-flex !important;
        align-items: center !important;
        min-height: 0 !important;
        margin-top: 0 !important;
        margin-bottom: 0 !important;
        padding-top: 0 !important;
        padding-bottom: 0 !important;
        line-height: 1.15 !important;
    }
    section[data-testid="stMain"] label[data-baseweb="checkbox"] p,
    div[data-testid="stDialog"] label[data-baseweb="checkbox"] p {
        margin: 0 !important;
        padding: 0 !important;
        line-height: 1.15 !important;
        transform: translateY(0.5px);
    }
    section[data-testid="stMain"] .sl-page-header .sl-page-title {
        background: none !important;
        -webkit-background-clip: initial !important;
        -webkit-text-fill-color: #f4f3ee !important;
        background-clip: initial !important;
        color: #f4f3ee !important;
        font: 500 clamp(1.85rem, 2.7vw, 2.4rem)/1.12 var(--sl-font-serif) !important;
        letter-spacing: -0.022em !important;
    }
    section[data-testid="stMain"] .sl-page-header .sl-page-subtitle {
        color: var(--sl-text-secondary) !important;
        font: 400 0.90rem/1.55 var(--sl-font-body) !important;
    }
    section[data-testid="stMain"] .sl-section-title {
        display: flex !important;
        flex-wrap: wrap !important;
        align-items: center !important;
        gap: 0.45rem 0.7rem !important;
        color: var(--sl-text-heading) !important;
        font: 600 1.04rem/1.35 var(--sl-font-display) !important;
        letter-spacing: -0.018em !important;
    }
    section[data-testid="stMain"] .sl-section-title::before {
        content: "" !important;
        display: inline-block !important;
        width: 2.5px !important;
        height: 0.95rem !important;
        border-radius: 1px !important;
        background: #d8a348 !important;
        box-shadow: none !important;
        flex-shrink: 0 !important;
    }

    /* Pastillas de contador homogéneas en Dashboard, Empresas, Watchlist, Ranking y Cartera */
    section[data-testid="stMain"] .active-counter-badge,
    section[data-testid="stMain"] .table-counter {
        display: inline-flex !important;
        align-items: center !important;
        font-family: var(--sl-font-mono) !important;
        font-size: 0.70rem !important;
        font-weight: 600 !important;
        color: #e7bc6a !important;
        background: rgba(216, 163, 72, 0.08) !important;
        border: 1px solid rgba(216, 163, 72, 0.30) !important;
        border-radius: 4px !important;
        padding: 2px 9px !important;
        letter-spacing: 0.04em !important;
        margin-left: 6px !important;
        box-shadow: none !important;
        vertical-align: middle !important;
    }

    /* Pestañas internas armonizadas en Obsidiana & Oro */
    [data-testid="stMain"] .stTabs [data-baseweb="tab-list"] {
        background: #0d0d10 !important;
        border: 1px solid var(--sl-border-default) !important;
        border-radius: 7px !important;
        padding: 4px !important;
        gap: 4px !important;
        box-shadow: none !important;
    }
    [data-testid="stMain"] .stTabs [data-baseweb="tab"] {
        color: var(--sl-text-secondary) !important;
        font-family: var(--sl-font-display) !important;
        font-weight: 500 !important;
        border-radius: 5px !important;
        border: 1px solid transparent !important;
        transition: color 180ms var(--sl-ease), background 180ms var(--sl-ease), border-color 180ms var(--sl-ease) !important;
    }
    [data-testid="stMain"] .stTabs [data-baseweb="tab"]:hover {
        color: var(--sl-text-heading) !important;
        background: rgba(255, 255, 255, 0.035) !important;
        border-color: #2b2b32 !important;
    }
    [data-testid="stMain"] .stTabs [data-baseweb="tab"][aria-selected="true"] {
        color: #f4f3ee !important;
        font-weight: 600 !important;
        background: #17171c !important;
        border-color: rgba(216, 163, 72, 0.42) !important;
        box-shadow: none !important;
    }

    /* ── Armonización Global de Desplegables (st.selectbox) y Buscadores Spotlight ── */
    div[data-testid="stSelectbox"] div[data-baseweb="select"] > div {
        background: #0e0e11 !important;
        border: 1px solid #26262c !important;
        border-radius: 6px !important;
        min-height: 42px !important;
        transition: border-color 160ms ease, box-shadow 160ms ease, background 160ms ease !important;
    }
    div[data-testid="stSelectbox"] div[data-baseweb="select"] > div:hover {
        border-color: rgba(216, 163, 72, 0.42) !important;
    }
    div[data-testid="stSelectbox"] div[data-baseweb="select"] > div:focus-within {
        border-color: rgba(216, 163, 72, 0.72) !important;
        box-shadow: 0 0 0 2px rgba(216, 163, 72, 0.14) !important;
    }
    div[data-testid="stSelectbox"] div[data-baseweb="select"] input::placeholder {
        color: #71717a !important;
        opacity: 1 !important;
    }

    /* Menú desplegable flotante unificado en toda la app */
    div[data-baseweb="popover"]:has(ul[role="listbox"]),
    div[data-baseweb="popover"]:has(ul[data-testid="stSelectboxVirtualDropdown"]) {
        background: #111115 !important;
        border: 1px solid #2e2e36 !important;
        border-radius: 7px !important;
        box-shadow: 0 18px 44px rgba(0, 0, 0, 0.84) !important;
        overflow: hidden !important;
    }
    div[data-baseweb="popover"] ul[role="listbox"],
    div[data-baseweb="popover"] ul[data-testid="stSelectboxVirtualDropdown"] {
        background: #111115 !important;
        padding: 5px !important;
    }
    div[data-baseweb="popover"] li[role="option"] {
        background: transparent !important;
        color: #d4d4d8 !important;
        font-family: var(--sl-font-body) !important;
        font-size: 0.85rem !important;
        font-weight: 500 !important;
        border-radius: 4px !important;
        padding: 8px 12px !important;
        margin: 1px 0 !important;
        min-height: 36px !important;
        transition: background 120ms ease, color 120ms ease !important;
    }
    div[data-baseweb="popover"] li[role="option"]:hover {
        background: rgba(216, 163, 72, 0.12) !important;
        color: #f4f3ee !important;
    }
    div[data-baseweb="popover"] li[role="option"][aria-selected="true"] {
        background: rgba(216, 163, 72, 0.18) !important;
        color: #f3d999 !important;
        font-weight: 600 !important;
    }

    /* Buscadores Spotlight de empresas (Empresas, Ranking Inspector, Watchlist) */
    .st-key-sl_spotlight_search div[data-testid="stSelectbox"] div[data-baseweb="select"] > div,
    .st-key-sl_spotlight_search_rank div[data-testid="stSelectbox"] div[data-baseweb="select"] > div,
    .st-key-sl_spotlight_search_wl div[data-testid="stSelectbox"] div[data-baseweb="select"] > div {
        min-height: 46px !important;
        border-radius: 6px !important;
        border-color: rgba(216, 163, 72, 0.28) !important;
        padding-left: 34px !important;
        background:
            url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%23d8a348' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='11' cy='11' r='8'/%3E%3Cpath d='m21 21-4.3-4.3'/%3E%3C/svg%3E") 14px center / 15px 15px no-repeat,
            #0f0f12 !important;
        box-shadow: none !important;
    }
    .st-key-sl_spotlight_search div[data-testid="stSelectbox"] div[data-baseweb="select"] > div:hover,
    .st-key-sl_spotlight_search_rank div[data-testid="stSelectbox"] div[data-baseweb="select"] > div:hover,
    .st-key-sl_spotlight_search_wl div[data-testid="stSelectbox"] div[data-baseweb="select"] > div:hover {
        border-color: rgba(216, 163, 72, 0.56) !important;
    }
    [data-testid="stMain"] .stTabs [data-baseweb="tab-highlight"],
    [data-testid="stMain"] .stTabs [data-baseweb="tab-border"] {
        display: none !important;
    }

    /* Selectboxes, Inputs y Popovers unificados (sin tocar el Prompt Box de IA) */
    section[data-testid="stMain"] :not(.st-key-ia_prompt_box) .stSelectbox [data-baseweb="select"],
    section[data-testid="stMain"] :not(.st-key-ia_prompt_box) .stMultiSelect [data-baseweb="select"] {
        background-color: var(--sl-bg-sunken) !important;
        border: 1px solid var(--sl-border-default) !important;
        border-radius: 6px !important;
        transition: border-color 180ms var(--sl-ease), box-shadow 180ms var(--sl-ease), background-color 180ms var(--sl-ease) !important;
    }
    section[data-testid="stMain"] :not(.st-key-ia_prompt_box) .stSelectbox [data-baseweb="select"]:hover,
    section[data-testid="stMain"] :not(.st-key-ia_prompt_box) .stMultiSelect [data-baseweb="select"]:hover {
        border-color: rgba(216, 163, 72, 0.38) !important;
    }
    section[data-testid="stMain"] :not(.st-key-ia_prompt_box) .stSelectbox [data-baseweb="select"]:focus-within,
    section[data-testid="stMain"] :not(.st-key-ia_prompt_box) .stMultiSelect [data-baseweb="select"]:focus-within {
        border-color: rgba(216, 163, 72, 0.68) !important;
        box-shadow: 0 0 0 2px rgba(216, 163, 72, 0.14) !important;
    }

    /* Popover y menús desplegables oscuros (sin backdrop-filter ni alteración de geometría virtualizada) */
    [data-baseweb="popover"] [data-baseweb="menu"],
    div[data-baseweb="popover"] ul[role="listbox"] {
        background: #111115 !important;
        border: 1px solid #2e2e36 !important;
        border-radius: 7px !important;
        box-shadow: 0 14px 36px rgba(0, 0, 0, 0.78) !important;
    }
    [data-baseweb="menu"] li,
    div[data-baseweb="popover"] li[role="option"] {
        transition: background-color 120ms ease, color 120ms ease !important;
    }
    [data-baseweb="menu"] li:hover,
    div[data-baseweb="popover"] li[role="option"]:hover {
        background-color: rgba(216, 163, 72, 0.12) !important;
        color: #f3d999 !important;
    }

    /* Expanders uniformes en Obsidiana */
    div[data-testid="stExpander"],
    details[data-testid="stExpander"] {
        background: #0f0f12 !important;
        border: 1px solid var(--sl-border-default) !important;
        border-radius: var(--sl-radius-lg) !important;
        box-shadow: var(--sl-shadow-card) !important;
        transition: border-color 180ms var(--sl-ease), box-shadow 180ms var(--sl-ease) !important;
    }
    div[data-testid="stExpander"]:hover,
    details[data-testid="stExpander"]:hover {
        border-color: var(--sl-border-hover) !important;
        box-shadow: var(--sl-shadow-hover) !important;
    }

    /* Scrollbar refinado y uniforme */
    ::-webkit-scrollbar {
        width: 6px !important;
        height: 6px !important;
    }
    ::-webkit-scrollbar-track {
        background: #09090b !important;
    }
    ::-webkit-scrollbar-thumb {
        background: #27272d !important;
        border-radius: 999px !important;
    }
    ::-webkit-scrollbar-thumb:hover {
        background: rgba(216, 163, 72, 0.55) !important;
    }

    /* Separadores hairline institucionales en las 6 vistas */
    hr, .stDivider hr,
    .dash-divider, .wl-divider, .emp-divider,
    .ranking-divider, .grad-divider, .ia-divider {
        border: none !important;
        height: 1px !important;
        background: linear-gradient(90deg, transparent 0%, #24242a 20%, rgba(216, 163, 72, 0.28) 50%, #24242a 80%, transparent 100%) !important;
    }
</style>
""", unsafe_allow_html=True)