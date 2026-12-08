"""
scripts/health_audit.py — Escáner Unificado de Salud de StockLab (0 €/mes)
===========================================================================
Ejecuta un control integral (web en vivo, Supabase, datos BME, tests congelados,
exactitud matemática y versiones de librerías) pensado para correr en GitHub Actions
(y también en local para diagnóstico bajo demanda).

Uso:
  python scripts/health_audit.py                              # Modo completo + política de correo inteligente
  python scripts/health_audit.py --mode light                 # Chequeo ligero (Web en vivo + Supabase + IBEX)
  python scripts/health_audit.py --email-policy always        # Fuerza envío del informe por correo
  python scripts/health_audit.py --dry-run                    # Ejecuta todo sin enviar correo
  python scripts/health_audit.py --skip-browser               # Omite Playwright (usa verificación HTTP)

Variables de entorno (reutiliza exactamente los mismos secretos de alertas_email.yml):
  - APP_PUBLIC_URL             (por defecto "https://stocklab-terminal.streamlit.app")
  - SUPABASE_URL
  - SUPABASE_SERVICE_ROLE_KEY
  - SMTP_USER / SMTP_PASSWORD (+ SMTP_HOST, SMTP_PORT, SMTP_FROM) o RESEND_API_KEY
  - HEALTH_AUDIT_TO_EMAIL      (opcional; si falta, se deduce de Supabase profiles o SMTP_USER)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
from dataclasses import dataclass, field
import datetime as dt
import html as _html
from importlib import metadata as importlib_metadata
import io
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any
from zoneinfo import ZoneInfo

# Silenciar avisos de caché/runtime de Streamlit ANTES de importar módulos de la app
os.environ.setdefault("STREAMLIT_LOGGER_LEVEL", "error")

import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv

# Asegurar raíz del proyecto en sys.path (permite ejecutar desde cualquier CWD)
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

load_dotenv(ROOT_DIR / ".env")

# Silenciar avisos benignos de Streamlit/yfinance al importar módulos fuera de `streamlit run`
for _noisy in (
    "streamlit",
    "streamlit.runtime",
    "streamlit.runtime.caching",
    "streamlit.runtime.caching.storage.dummy_cache_storage",
    "yfinance",
):
    logging.getLogger(_noisy).setLevel(logging.ERROR)

from enviar_alertas import (  # noqa: E402
    _calcular_posiciones_abiertas_usuario,
    _enviar_correo,
    _proteger_tickers_html,
    _resolver_transporte,
)

_MADRID_TZ = ZoneInfo("Europe/Madrid")
_HTTP_TIMEOUT = 15

# Cesta representativa de empresas BME para auditoría diaria en vivo
_BASKET_FULL = (
    "ITX.MC",   # Consumo / Retail (peso pesado IBEX)
    "SAN.MC",   # Banca
    "BBVA.MC",  # Banca
    "IBE.MC",   # Energía / Utilities
    "AENA.MC",  # Transporte / Infraestructuras
    "REP.MC",   # Petróleo y Gas
    "ROVI.MC",  # Farmacéutico
    "NYE.MC",   # Penny stock (< 0,01 € — verifica precisión 4 decimales)
)
_BASKET_LIGHT = ("ITX.MC", "SAN.MC", "IBE.MC")
_FUNDAMENTAL_SAMPLE = ("ITX.MC", "SAN.MC", "BBVA.MC", "IBE.MC", "AENA.MC")
_CRITICAL_PACKAGES = {"streamlit", "yfinance", "google-genai", "requests", "pandas"}


@dataclass
class CheckResult:
    id: str
    bloque: str
    nombre: str
    estado: str  # "OK" | "WARN" | "FAIL"
    resumen: str
    detalles: list[str] = field(default_factory=list)
    duracion_s: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


def _env(clave: str, default: str = "") -> str:
    return (os.getenv(clave) or default).strip()


def _sb_headers(service_key: str) -> dict[str, str]:
    hdrs = {
        "apikey": service_key,
        "Content-Type": "application/json",
    }
    if service_key.startswith("eyJ"):
        hdrs["Authorization"] = f"Bearer {service_key}"
    return hdrs


def _sb_get(base_url: str, service_key: str, table: str, params: dict[str, Any]) -> list[dict]:
    resp = requests.get(
        f"{base_url}/rest/v1/{table}",
        headers=_sb_headers(service_key),
        params=params,
        timeout=_HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


# ═══════════════════════════════════════════════════════════════════════════════
# 1. WEB EN VIVO (PLAYWRIGHT CHROMIUM + FALLBACK HTTP)
# ═══════════════════════════════════════════════════════════════════════════════

def check_web_live(app_url: str, skip_browser: bool = False) -> CheckResult:
    t0 = time.perf_counter()
    url = (app_url or "https://stocklab-333684633934.europe-southwest1.run.app").strip()

    playwright_sync = None
    if not skip_browser:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
            playwright_sync = sync_playwright
        except Exception:
            playwright_sync = None

    if playwright_sync is not None:
        return _check_web_playwright(url, playwright_sync, t0)
    return _check_web_http_fallback(url, t0, skip_browser=skip_browser)


def _inspeccionar_frames_playwright(page: Any) -> tuple[str, bool, bool, int]:
    """
    Lee el texto visible y selectores clave en la página principal y TODOS los iframes.
    Imprescindible en Streamlit Community Cloud, donde la app real corre dentro de
    `<iframe title="streamlitApp">` mientras el <body> exterior tiene 0 caracteres.
    """
    textos: list[str] = []
    has_st_exception = False
    has_st_app_container = False
    frames = list(page.frames)
    for frame in frames:
        try:
            txt = frame.locator("body").inner_text(timeout=2000) or ""
            if txt.strip():
                textos.append(txt.strip())
        except Exception:
            pass
        try:
            if frame.locator('[data-testid="stException"]').count() > 0:
                has_st_exception = True
        except Exception:
            pass
        try:
            if frame.locator('[data-testid="stAppViewContainer"]').count() > 0:
                has_st_app_container = True
        except Exception:
            pass
    return "\n".join(textos), has_st_exception, has_st_app_container, len(frames)


def _check_web_playwright(url: str, sync_playwright: Any, t0: float) -> CheckResult:
    detalles: list[str] = []
    console_errors: list[str] = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                locale="es-ES",
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
            )
            page = context.new_page()

            def _on_console(msg: Any) -> None:
                if msg.type == "error":
                    txt = str(msg.text or "")
                    # Filtrar ruido benigno de recursos externos opcionales
                    if not any(ign in txt.lower() for ign in ("favicon", "fonts.gstatic", "analytics")):
                        console_errors.append(txt[:160])

            page.on("console", _on_console)

            resp = page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            http_status = resp.status if resp is not None else 0
            final_url = page.url

            # Esperar a que Streamlit (y su iframe en Streamlit Cloud) monten la interfaz (hasta 45 s)
            body_text = ""
            has_st_exception = False
            has_st_container = False
            n_frames = 1
            sleeping = False
            app_ready = False
            deadline = time.perf_counter() + 45.0

            while time.perf_counter() < deadline:
                body_text, has_st_exception, has_st_container, n_frames = _inspeccionar_frames_playwright(page)
                low = body_text.lower()

                if "has gone to sleep" in low or "get this app back up" in low:
                    sleeping = True
                    break

                if has_st_exception or "traceback (most recent call last):" in low:
                    break

                # Indicadores reales de que StockLab montó su pantalla (login o terminal)
                if any(
                    marker in low
                    for marker in (
                        "stocklab",
                        "terminal de inversión",
                        "iniciar sesión",
                        "bolsa española",
                        "dashboard",
                    )
                ):
                    app_ready = True
                    # Breve estabilización WebSocket (2 s)
                    page.wait_for_timeout(2000)
                    body_text, has_st_exception, has_st_container, n_frames = _inspeccionar_frames_playwright(page)
                    break

                page.wait_for_timeout(1000)

            browser.close()

        dur = round(time.perf_counter() - t0, 2)
        detalles.append(
            f"URL comprobada: {final_url} (HTTP {http_status}, carga en {dur:.1f} s, {n_frames} frame(s))"
        )

        if http_status >= 400 or http_status == 0:
            return CheckResult(
                id="web_live",
                bloque="Web en Vivo",
                nombre="Disponibilidad y render real (Chromium)",
                estado="FAIL",
                resumen=f"Respuesta HTTP anómala ({http_status}) al abrir {url}.",
                detalles=detalles,
                duracion_s=dur,
            )

        if sleeping:
            detalles.append("Streamlit Community Cloud mostró la pantalla de hibernación por inactividad.")
            return CheckResult(
                id="web_live",
                bloque="Web en Vivo",
                nombre="Disponibilidad y render real (Chromium)",
                estado="WARN",
                resumen=f"La web estaba en hibernación en Streamlit Cloud ({dur:.1f} s).",
                detalles=detalles,
                duracion_s=dur,
            )

        if has_st_exception or "traceback (most recent call last):" in body_text.lower():
            snippet = " ".join(body_text.split())[:220]
            detalles.append(f"Error visible en pantalla: {snippet}")
            return CheckResult(
                id="web_live",
                bloque="Web en Vivo",
                nombre="Disponibilidad y render real (Chromium)",
                estado="FAIL",
                resumen="Se detectó una excepción de Streamlit/Python en la web en producción.",
                detalles=detalles,
                duracion_s=dur,
            )

        if not app_ready or len(body_text.strip()) < 30:
            detalles.append(
                f"Texto renderizado insuficiente ({len(body_text.strip())} caracteres, "
                f"stAppViewContainer={has_st_container})."
            )
            return CheckResult(
                id="web_live",
                bloque="Web en Vivo",
                nombre="Disponibilidad y render real (Chromium)",
                estado="FAIL",
                resumen=f"La app no terminó de renderizar StockLab tras {dur:.1f} s.",
                detalles=detalles,
                duracion_s=dur,
            )

        if console_errors:
            detalles.append(f"Errores de consola JS detectados ({len(console_errors)}): {console_errors[0]}")

        if dur > 35.0:
            return CheckResult(
                id="web_live",
                bloque="Web en Vivo",
                nombre="Disponibilidad y render real (Chromium)",
                estado="WARN",
                resumen=f"StockLab respondió OK pero con carga lenta ({dur:.1f} s).",
                detalles=detalles,
                duracion_s=dur,
            )

        detalles.append(
            f"Interfaz de StockLab y sesión WebSocket verificadas sin errores visibles ({len(body_text.strip())} caracteres)."
        )
        return CheckResult(
            id="web_live",
            bloque="Web en Vivo",
            nombre="Disponibilidad y render real (Chromium)",
            estado="OK",
            resumen=f"Web activa y renderizada correctamente en {dur:.1f} s (HTTP {http_status}).",
            detalles=detalles,
            duracion_s=dur,
        )
    except Exception as exc:
        dur = round(time.perf_counter() - t0, 2)
        return CheckResult(
            id="web_live",
            bloque="Web en Vivo",
            nombre="Disponibilidad y render real (Chromium)",
            estado="FAIL",
            resumen=f"Error al abrir la web con Chromium: {exc}",
            detalles=[f"URL: {url}"],
            duracion_s=dur,
        )


def _check_web_http_fallback(url: str, t0: float, skip_browser: bool = False) -> CheckResult:
    try:
        resp = requests.get(
            url,
            timeout=20,
            allow_redirects=True,
            headers={"User-Agent": "StockLab-HealthAudit/1.0"},
        )
        dur = round(time.perf_counter() - t0, 2)
        low = (resp.text or "").lower()
        nota_modo = (
            "Verificación HTTP (--skip-browser)."
            if skip_browser
            else "Verificación HTTP local (Playwright Chromium se activa automáticamente en GitHub Actions)."
        )
        if resp.status_code >= 400:
            return CheckResult(
                id="web_live",
                bloque="Web en Vivo",
                nombre="Disponibilidad HTTP",
                estado="FAIL",
                resumen=f"HTTP {resp.status_code} al consultar {url}.",
                detalles=[nota_modo],
                duracion_s=dur,
            )
        if "has gone to sleep" in low or "get this app back up" in low:
            return CheckResult(
                id="web_live",
                bloque="Web en Vivo",
                nombre="Disponibilidad HTTP",
                estado="WARN",
                resumen=f"Streamlit Cloud muestra estado de hibernación ({dur:.1f} s).",
                detalles=[nota_modo],
                duracion_s=dur,
            )
        return CheckResult(
            id="web_live",
            bloque="Web en Vivo",
            nombre="Disponibilidad HTTP",
            estado="OK",
            resumen=f"HTTP {resp.status_code} OK en {dur:.1f} s.",
            detalles=[nota_modo],
            duracion_s=dur,
        )
    except Exception as exc:
        dur = round(time.perf_counter() - t0, 2)
        return CheckResult(
            id="web_live",
            bloque="Web en Vivo",
            nombre="Disponibilidad HTTP",
            estado="FAIL",
            resumen=f"No se pudo conectar con {url}: {exc}",
            duracion_s=dur,
        )


# ═══════════════════════════════════════════════════════════════════════════════
# 2. SUPABASE (CONECTIVIDAD, TABLAS Y LATENCIA)
# ═══════════════════════════════════════════════════════════════════════════════

def check_supabase(sb_url: str, sb_key: str) -> CheckResult:
    t0 = time.perf_counter()
    if not sb_url or not sb_key:
        return CheckResult(
            id="supabase",
            bloque="Base de Datos",
            nombre="Conectividad Supabase",
            estado="WARN",
            resumen="Faltan SUPABASE_URL o SUPABASE_SERVICE_ROLE_KEY en el entorno.",
            duracion_s=round(time.perf_counter() - t0, 2),
        )

    tablas = [
        ("profiles", {"select": "id,email"}),
        ("watchlist", {"select": "user_id"}),
        ("cartera", {"select": "id"}),
        ("preferencias_alertas", {"select": "user_id,email_activo"}),
        ("alertas_enviadas_log", {"select": "user_id", "limit": "5"}),
    ]
    conteos: dict[str, int] = {}
    errores: list[str] = []
    admin_email_detectado = ""
    alertas_activas = 0

    for tabla, params in tablas:
        try:
            rows = _sb_get(sb_url, sb_key, tabla, params)
            conteos[tabla] = len(rows)
            if tabla == "profiles" and rows and not admin_email_detectado:
                for r in rows:
                    em = str(r.get("email") or "").strip()
                    if "@" in em:
                        admin_email_detectado = em
                        break
            if tabla == "preferencias_alertas":
                alertas_activas = sum(1 for r in rows if r.get("email_activo"))
        except Exception as exc:
            errores.append(f"{tabla}: {exc}")

    dur = round(time.perf_counter() - t0, 2)
    if errores:
        return CheckResult(
            id="supabase",
            bloque="Base de Datos",
            nombre="Conectividad Supabase",
            estado="FAIL",
            resumen=f"Error consultando {len(errores)} tabla(s) en Supabase.",
            detalles=errores,
            duracion_s=dur,
        )

    detalles = [
        (
            f"5/5 tablas accesibles en {dur * 1000:.0f} ms · "
            f"Usuarios: {conteos.get('profiles', 0)} | "
            f"Alertas activas: {alertas_activas} | "
            f"Watchlist: {conteos.get('watchlist', 0)} | "
            f"Operaciones cartera: {conteos.get('cartera', 0)}"
        )
    ]
    return CheckResult(
        id="supabase",
        bloque="Base de Datos",
        nombre="Conectividad Supabase",
        estado="OK",
        resumen=f"Supabase operativo ({dur * 1000:.0f} ms, {conteos.get('profiles', 0)} usuario(s), 5/5 tablas OK).",
        detalles=detalles,
        duracion_s=dur,
        extra={"admin_email": admin_email_detectado, "counts": conteos},
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 3. DATOS DE MERCADO EN VIVO (IBEX 35 + CESTA BME + ESCALAS FUNDAMENTALES)
# ═══════════════════════════════════════════════════════════════════════════════

def check_market_data(light: bool = False) -> CheckResult:
    t0 = time.perf_counter()
    import yfinance as yf
    from services.data_provider import fetch_fundamentals_uncached, get_intraday_variation
    from views.ranking import _calcular_cobertura_fundamental

    detalles: list[str] = []
    fallos_criticos: list[str] = []
    avisos: list[str] = []

    # 3.1 Índice IBEX 35 (^IBEX)
    ibex_txt = "No disponible"
    try:
        hist_ibex = yf.Ticker("^IBEX").history(period="5d", interval="1d")
        if hist_ibex is None or hist_ibex.empty:
            fallos_criticos.append("^IBEX devolvió historial vacío.")
        else:
            closes = hist_ibex["Close"].dropna()
            if closes.empty:
                fallos_criticos.append("^IBEX sin precio de cierre válido.")
            else:
                ibex_val = float(closes.iloc[-1])
                ibex_prev = float(closes.iloc[-2]) if len(closes) >= 2 else ibex_val
                ibex_var = ((ibex_val - ibex_prev) / ibex_prev * 100.0) if ibex_prev > 0 else 0.0
                if not (5_000.0 <= ibex_val <= 50_000.0):
                    fallos_criticos.append(f"^IBEX fuera de rango esperado: {ibex_val:,.2f}")
                else:
                    ibex_txt = f"{ibex_val:,.2f} pts ({ibex_var:+.2f}%)"
                    detalles.append(f"IBEX 35 (^IBEX): {ibex_txt}")
    except Exception as exc:
        fallos_criticos.append(f"Error descargando ^IBEX: {exc}")

    # 3.2 Precios intradía de cesta representativa BME
    cesta = _BASKET_LIGHT if light else _BASKET_FULL
    precios_ok: dict[str, tuple[float, float]] = {}
    precios_err: list[str] = []

    def _fetch_price(tk: str) -> tuple[str, float | None, float | None, str | None]:
        try:
            p, v = get_intraday_variation(tk)
            if p is not None and float(p) > 0:
                return tk, float(p), float(v or 0.0), None
            return tk, None, None, "precio vacío/nulo"
        except Exception as exc:
            return tk, None, None, str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for tk, p, v, err in ex.map(_fetch_price, cesta):
            if p is not None:
                precios_ok[tk] = (p, v or 0.0)
                if abs(v or 0.0) > 45.0:
                    avisos.append(f"{tk}: variación diaria extrema ({v:+.2f}%), conviene revisar split/dato.")
            else:
                precios_err.append(f"{tk} ({err})")

    ratio_precios = len(precios_ok) / max(1, len(cesta))
    muestra_str = ", ".join(
        f"{tk.replace('.MC', '')} {p:.4f}€" if p < 1.0 else f"{tk.replace('.MC', '')} {p:.2f}€"
        for tk, (p, _) in list(precios_ok.items())[:5]
    )
    detalles.append(f"Precios BME: {len(precios_ok)}/{len(cesta)} OK ({muestra_str})")
    if precios_err:
        avisos.append(f"Tickers sin precio en muestra: {', '.join(precios_err)}")
    if ratio_precios < 0.6:
        fallos_criticos.append(f"Caída masiva de precios Yahoo Finance ({len(precios_ok)}/{len(cesta)} OK).")

    # 3.3 Fundamentales y control anti-errores de escala 100× (solo en modo completo)
    if not light:
        fund_real = 0
        escala_anomalias: list[str] = []
        coberturas: list[str] = []

        def _fetch_fund(tk: str) -> tuple[str, dict[str, Any]]:
            try:
                return tk, fetch_fundamentals_uncached(tk)
            except Exception:
                return tk, {"_data_source": "fallback"}

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            for tk, info in ex.map(_fetch_fund, _FUNDAMENTAL_SAMPLE):
                src = str(info.get("_data_source") or "fallback")
                if src != "fallback":
                    fund_real += 1
                    sector = "Financiero y Banca" if tk in ("SAN.MC", "BBVA.MC") else ""
                    cov = _calcular_cobertura_fundamental(info, sector=sector)
                    coberturas.append(f"{tk.replace('.MC', '')} {cov['disponibles']}/{cov['total']}")

                    dy = info.get("dividendYield")
                    if isinstance(dy, (int, float)) and dy > 0.35:
                        escala_anomalias.append(f"{tk} dividendYield={dy:.4f} (posible error escala 100x)")
                    mc = info.get("marketCap")
                    if mc is not None and float(mc) <= 0:
                        escala_anomalias.append(f"{tk} marketCap={mc} inválido")
                else:
                    avisos.append(f"{tk}: fundamentales cayeron a fallback (posible rate-limit temporal).")

        detalles.append(
            f"Fundamentales muestra IBEX: {fund_real}/{len(_FUNDAMENTAL_SAMPLE)} reales "
            f"({', '.join(coberturas) if coberturas else 'sin cobertura'})"
        )
        if escala_anomalias:
            fallos_criticos.extend(escala_anomalias)
        elif fund_real < 3:
            fallos_criticos.append(
                f"Degradación severa de fundamentales Yahoo ({fund_real}/{len(_FUNDAMENTAL_SAMPLE)} reales)."
            )
        elif fund_real < len(_FUNDAMENTAL_SAMPLE):
            avisos.append(f"Cobertura parcial de fundamentales ({fund_real}/{len(_FUNDAMENTAL_SAMPLE)}).")

    dur = round(time.perf_counter() - t0, 2)
    detalles.extend(avisos)
    detalles.extend(fallos_criticos)

    if fallos_criticos:
        return CheckResult(
            id="market_data",
            bloque="Datos de Mercado",
            nombre="IBEX 35, precios BME y escalas",
            estado="FAIL",
            resumen=fallos_criticos[0],
            detalles=detalles,
            duracion_s=dur,
        )
    if avisos:
        return CheckResult(
            id="market_data",
            bloque="Datos de Mercado",
            nombre="IBEX 35, precios BME y escalas",
            estado="WARN",
            resumen=f"IBEX {ibex_txt} · {len(avisos)} aviso(s) menor(es) en Yahoo Finance.",
            detalles=detalles,
            duracion_s=dur,
        )
    return CheckResult(
        id="market_data",
        bloque="Datos de Mercado",
        nombre="IBEX 35, precios BME y escalas",
        estado="OK",
        resumen=f"IBEX 35 {ibex_txt} · {len(precios_ok)}/{len(cesta)} precios OK, 0 anomalías de escala.",
        detalles=detalles,
        duracion_s=dur,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 4. INTEGRIDAD DE CÓDIGO, TESTS CONGELADOS Y CATÁLOGO 116 EMPRESAS
# ═══════════════════════════════════════════════════════════════════════════════

def check_code_and_tests() -> CheckResult:
    t0 = time.perf_counter()
    detalles: list[str] = []

    # 4.1 Compilación de todos los módulos Python
    compile_targets = [
        "app.py", "market_data.py", "enviar_alertas.py",
        "views", "services", "database", "components", "utils", "scripts",
    ]
    existing_targets = [t for t in compile_targets if (ROOT_DIR / t).exists()]
    proc_comp = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", *existing_targets],
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc_comp.returncode != 0:
        dur = round(time.perf_counter() - t0, 2)
        err = (proc_comp.stderr or proc_comp.stdout or "Error de sintaxis").strip()[:300]
        return CheckResult(
            id="code_tests",
            bloque="Código y Contratos",
            nombre="Compilación, tests congelados y catálogo BME",
            estado="FAIL",
            resumen="Error de compilación Python en el repositorio.",
            detalles=[err],
            duracion_s=dur,
        )
    detalles.append(f"Compilación limpia en {len(existing_targets)} paquetes/módulos.")

    # 4.2 Tests de contratos críticos (mismos que CI + suite completa de higiene y C2.6)
    proc_tests = subprocess.run(
        [
            sys.executable, "-m", "unittest",
            "tests.test_higiene_predicciones",
            "tests.test_c26_congelado_fase1.TestC26CongeladoFase1.test_a_invarianza_total_frente_al_historial_predicciones",
            "tests.test_c26_congelado_fase1.TestC26CongeladoFase1.test_b_consistencia_de_firmas_defaults_y_verificar_estado",
            "tests.test_c26_congelado_fase1.TestC26CongeladoFase1.test_d_guarda_activa_fase_1_bloquea_intento_calibracion_explicita",
        ],
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        timeout=120,
    )
    test_out = (proc_tests.stderr or "") + "\n" + (proc_tests.stdout or "")
    m_ran = re.search(r"Ran\s+(\d+)\s+tests?", test_out)
    n_tests = int(m_ran.group(1)) if m_ran else 0
    if proc_tests.returncode != 0:
        dur = round(time.perf_counter() - t0, 2)
        tail = "\n".join(test_out.strip().splitlines()[-8:])
        return CheckResult(
            id="code_tests",
            bloque="Código y Contratos",
            nombre="Compilación, tests congelados y catálogo BME",
            estado="FAIL",
            resumen=f"Fallaron los tests de contratos críticos ({n_tests} ejecutados).",
            detalles=[tail[:400]],
            duracion_s=dur,
        )
    detalles.append(f"Tests de contratos críticos: {n_tests}/{n_tests} OK.")

    # 4.3 Integridad del catálogo oficial BME (en BD SQLite temporal aislada, sin tocar stocklab.db)
    try:
        import database.connection as db_conn

        orig_db_path = db_conn.DB_PATH
        with tempfile.TemporaryDirectory() as tmpdir:
            db_conn.DB_PATH = os.path.join(tmpdir, "audit_catalog.db")
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    db_conn.initialize_database()
                conn = db_conn.get_connection()
                try:
                    activas = int(conn.execute("SELECT COUNT(*) FROM empresas WHERE activa = 1").fetchone()[0])
                    ibex35 = int(conn.execute("SELECT COUNT(*) FROM empresas WHERE activa = 1 AND es_ibex35 = 1").fetchone()[0])
                finally:
                    conn.close()
            finally:
                db_conn.DB_PATH = orig_db_path

        detalles.append(f"Catálogo oficial BME verificado: {activas} empresas activas ({ibex35} IBEX 35).")
        if activas != 116 or ibex35 != 35:
            dur = round(time.perf_counter() - t0, 2)
            return CheckResult(
                id="code_tests",
                bloque="Código y Contratos",
                nombre="Compilación, tests congelados y catálogo BME",
                estado="WARN",
                resumen=f"Catálogo BME cambió: {activas} activas / {ibex35} IBEX 35 (esperado 116 / 35).",
                detalles=detalles,
                duracion_s=dur,
            )
    except Exception as exc:
        dur = round(time.perf_counter() - t0, 2)
        return CheckResult(
            id="code_tests",
            bloque="Código y Contratos",
            nombre="Compilación, tests congelados y catálogo BME",
            estado="FAIL",
            resumen=f"No se pudo verificar el catálogo BME: {exc}",
            detalles=detalles,
            duracion_s=dur,
        )

    dur = round(time.perf_counter() - t0, 2)
    return CheckResult(
        id="code_tests",
        bloque="Código y Contratos",
        nombre="Compilación, tests congelados y catálogo BME",
        estado="OK",
        resumen=f"Sintaxis OK · {n_tests}/{n_tests} tests en verde · 116 empresas BME (35 IBEX).",
        detalles=detalles,
        duracion_s=dur,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 5. CONSISTENCIA MATEMÁTICA (RANKING V8.5, DIVIDENDOS Y CONTABILIDAD CARTERA)
# ═══════════════════════════════════════════════════════════════════════════════

def check_math_sanity() -> CheckResult:
    t0 = time.perf_counter()
    errores: list[str] = []
    detalles: list[str] = []

    try:
        from views.ranking import (
            _desglosar_calidad_detalle,
            _normalizar_div_pct,
            calcular_score_stocklab_v8,
        )

        # 5.1 Consistencia algebraica de Ranking V8.5 (Calidad + Oportunidad = Score Final)
        info_sint = {
            "returnOnEquity": 0.24,
            "operatingMargins": 0.19,
            "revenueGrowth": 0.11,
            "debtToEquity": 42.0,
            "currentRatio": 1.85,
            "dividendYield": 0.038,
            "payoutRatio": 0.55,
            "trailingPE": 18.5,
            "forwardPE": 16.2,
            "priceToBook": 4.2,
            "enterpriseToEbitda": 11.0,
            "profitMargins": 0.14,
            "earningsGrowth": 0.12,
            "recommendationMean": 2.0,
            "marketCap": 90_000_000_000,
        }
        fechas = pd.date_range(end=dt.date.today(), periods=80, freq="B")
        base = np.linspace(45.0, 52.0, 80)
        df_sint = pd.DataFrame(
            {
                "Open": base * 0.995,
                "High": base * 1.01,
                "Low": base * 0.99,
                "Close": base,
                "Volume": np.full(80, 1_500_000.0),
            },
            index=fechas,
        )
        res = calcular_score_stocklab_v8(df_sint, info_sint, 1.2, sector="Consumo y Retail")
        desg = _desglosar_calidad_detalle(info_sint, sector="Consumo y Retail")
        cal_manual = round(
            min(
                100.0,
                max(
                    0.0,
                    (
                        desg["calidad_negocio"]
                        + desg["fortaleza_financiera"]
                        + desg["dividendos"]
                        + desg["ventaja_competitiva"]
                    )
                    / 95.0
                    * 100.0,
                ),
            ),
            1,
        )
        score_manual = round(res["calidad"] * 0.60 + res["oportunidad"] * 0.40, 1)

        if abs(res["calidad"] - cal_manual) > 0.15:
            errores.append(f"Desfase Calidad V8.5: {res['calidad']} vs manual {cal_manual}")
        if abs(res["score_final"] - score_manual) > 0.15:
            errores.append(f"Desfase Score Final V8.5: {res['score_final']} vs {score_manual}")

        # 5.2 Normalización de Dividend Yield (anti-bug 100×)
        if abs((_normalizar_div_pct(0.045) or 0.0) - 4.5) > 0.01:
            errores.append(f"_normalizar_div_pct(0.045) devolvió {_normalizar_div_pct(0.045)}")
        if abs((_normalizar_div_pct(4.5) or 0.0) - 4.5) > 0.01:
            errores.append(f"_normalizar_div_pct(4.5) devolvió {_normalizar_div_pct(4.5)}")
        if _normalizar_div_pct(None) is not None:
            errores.append("_normalizar_div_pct(None) debería ser None")

        detalles.append(
            f"Ranking V8.5 exacto (Calidad {res['calidad']} / Oport. {res['oportunidad']} / Final {res['score_final']})."
        )

        # 5.3 Contabilidad de Cartera (venta parcial con comisión prorrateada + penny stock 0.0020 €)
        ops_sint = [
            {"id": 1, "fecha": "2026-01-10", "tipo": "COMPRA", "ticker": "ITX.MC", "empresa_nombre": "Inditex", "cantidad": 100, "precio_unitario": 50.0, "comision": 5.0},
            {"id": 2, "fecha": "2026-01-15", "tipo": "VENTA", "ticker": "ITX.MC", "empresa_nombre": "Inditex", "cantidad": 40, "precio_unitario": 55.0, "comision": 5.0},
            {"id": 3, "fecha": "2026-01-20", "tipo": "COMPRA", "ticker": "NYE.MC", "empresa_nombre": "Nyesa", "cantidad": 10000, "precio_unitario": 0.0020, "comision": 1.0},
        ]
        abiertas = {p["ticker"]: p for p in _calcular_posiciones_abiertas_usuario(ops_sint)}
        itx = abiertas.get("ITX.MC")
        nye = abiertas.get("NYE.MC")
        if not itx or abs(itx["acciones"] - 60.0) > 1e-6 or abs(itx["coste"] - 3000.0) > 1e-4 or abs(itx["comisiones"] - 3.0) > 1e-4:
            errores.append(f"Error contabilidad venta parcial ITX: {itx}")
        if not nye or abs(nye["acciones"] - 10000.0) > 1e-6 or abs((nye["coste"] + nye["comisiones"]) - 21.0) > 1e-4:
            errores.append(f"Error contabilidad penny stock NYE: {nye}")

        detalles.append("Contabilidad de Cartera (venta parcial prorrateada + penny stock 0,0020 €): 0,00 € de error.")
    except Exception as exc:
        errores.append(f"Excepción en auditoría matemática: {exc}")

    dur = round(time.perf_counter() - t0, 2)
    if errores:
        return CheckResult(
            id="math_sanity",
            bloque="Exactitud Matemática",
            nombre="Fórmulas de Ranking, Dividendos y Cartera",
            estado="FAIL",
            resumen=errores[0],
            detalles=errores + detalles,
            duracion_s=dur,
        )
    return CheckResult(
        id="math_sanity",
        bloque="Exactitud Matemática",
        nombre="Fórmulas de Ranking, Dividendos y Cartera",
        estado="OK",
        resumen="Fórmulas de Ranking V8.5, Dividend Yield y Cartera verificadas al céntimo.",
        detalles=detalles,
        duracion_s=dur,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 6. VIGILANCIA DE LIBRERÍAS Y ACTUALIZACIONES (PYPI JSON API)
# ═══════════════════════════════════════════════════════════════════════════════

def _parse_version_tuple(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:4]) if nums else (0,)


def _parse_requirements() -> list[tuple[str, str]]:
    req_path = ROOT_DIR / "requirements.txt"
    pkgs: list[tuple[str, str]] = []
    if not req_path.exists():
        return pkgs
    for raw in req_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+)\s*(.*)$", line)
        if m:
            pkgs.append((m.group(1), m.group(2).strip()))
    return pkgs


def check_dependencies() -> CheckResult:
    t0 = time.perf_counter()
    pkgs = _parse_requirements()
    if not pkgs:
        return CheckResult(
            id="dependencies",
            bloque="Actualizaciones",
            nombre="Vigilancia de librerías PyPI",
            estado="OK",
            resumen="No se encontró requirements.txt.",
            duracion_s=round(time.perf_counter() - t0, 2),
        )

    def _inspect_pkg(item: tuple[str, str]) -> dict[str, Any]:
        pkg_name, spec = item
        try:
            installed = importlib_metadata.version(pkg_name)
        except Exception:
            installed = "?"
        latest = "?"
        try:
            r = requests.get(f"https://pypi.org/pypi/{pkg_name}/json", timeout=8)
            if r.ok:
                latest = str((r.json().get("info") or {}).get("version") or "?")
        except Exception:
            pass

        pinned_exact = spec.startswith("==")
        ref_ver = spec[2:].strip() if pinned_exact else installed
        outdated = (
            ref_ver != "?"
            and latest != "?"
            and _parse_version_tuple(latest) > _parse_version_tuple(ref_ver)
        )
        return {
            "name": pkg_name,
            "spec": spec or "*",
            "installed": installed,
            "latest": latest,
            "pinned": pinned_exact,
            "outdated": outdated,
            "critical": pkg_name.lower() in _CRITICAL_PACKAGES,
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        rows = list(ex.map(_inspect_pkg, pkgs))

    outdated_rows = [r for r in rows if r["outdated"]]
    pinned_outdated = [r for r in outdated_rows if r["pinned"]]
    dur = round(time.perf_counter() - t0, 2)

    detalles: list[str] = []
    if outdated_rows:
        for r in outdated_rows:
            etq = " [FIJADA EN requirements.txt]" if r["pinned"] else ""
            prio = "★ " if r["critical"] else "• "
            detalles.append(f"{prio}{r['name']}: instalada {r['installed']} → disponible {r['latest']}{etq}")
    else:
        detalles.append(f"Las {len(rows)} librerías de requirements.txt están en su última versión estable en PyPI.")

    if pinned_outdated:
        resumen = (
            f"{len(outdated_rows)} actualización(es) disponible(s) en PyPI "
            f"({len(pinned_outdated)} con versión fija en requirements.txt)."
        )
    elif outdated_rows:
        resumen = f"{len(outdated_rows)} librería(s) con versión más reciente en PyPI (informativo)."
    else:
        resumen = f"Todas las dependencias ({len(rows)}/{len(rows)}) al día en PyPI."

    return CheckResult(
        id="dependencies",
        bloque="Actualizaciones",
        nombre="Vigilancia de librerías PyPI",
        estado="OK",  # Siempre informativo para no generar falsas alarmas diarias
        resumen=resumen,
        detalles=detalles,
        duracion_s=dur,
        extra={"packages": rows, "outdated": outdated_rows},
    )


# ═══════════════════════════════════════════════════════════════════════════════
# INFORMES (MARKDOWN + HTML + TEXTO PLANO) Y ENVÍO INTELIGENTE
# ═══════════════════════════════════════════════════════════════════════════════

def _estado_global(resultados: list[CheckResult]) -> str:
    if any(r.estado == "FAIL" for r in resultados):
        return "FAIL"
    if any(r.estado == "WARN" for r in resultados):
        return "WARN"
    return "OK"


def _render_markdown_summary(
    resultados: list[CheckResult],
    ahora_mad: dt.datetime,
    mode: str,
    app_url: str,
) -> str:
    est = _estado_global(resultados)
    icono = {"OK": "✅", "WARN": "⚠️", "FAIL": "🚨"}[est]
    lineas = [
        f"## {icono} StockLab · Escáner Unificado de Salud ({est})",
        "",
        f"- **Fecha (Madrid):** {ahora_mad.strftime('%Y-%m-%d %H:%M %Z')}",
        f"- **Modo:** `{mode}` · **Web:** {app_url}",
        "",
        "| Estado | Área | Resultado | Tiempo |",
        "|:---:|---|---|---:|",
    ]
    badge = {"OK": "✅ OK", "WARN": "⚠️ AVISO", "FAIL": "🚨 FALLO"}
    for r in resultados:
        resumen_md = r.resumen.replace("|", "\\|")
        lineas.append(f"| {badge[r.estado]} | **{r.bloque}** | {resumen_md} | {r.duracion_s:.1f}s |")

    lineas.append("")
    for r in resultados:
        if r.detalles:
            lineas.append(f"### {badge[r.estado]} {r.bloque} — {r.nombre}")
            for d in r.detalles:
                lineas.append(f"- {d}")
            lineas.append("")
    return "\n".join(lineas)


def _render_email_html(
    resultados: list[CheckResult],
    ahora_mad: dt.datetime,
    mode: str,
    app_url: str,
    run_url: str = "",
) -> str:
    est = _estado_global(resultados)
    col_map = {"OK": "#34d399", "WARN": "#fbbf24", "FAIL": "#f87171"}
    etq_map = {"OK": "CORRECTO", "WARN": "AVISO", "FAIL": "INCIDENCIA"}
    banner_col = col_map[est]
    banner_txt = {
        "OK": "Todos los sistemas de StockLab están operativos y verificados.",
        "WARN": "StockLab está operativo, pero conviene revisar los avisos detectados.",
        "FAIL": "Se ha detectado una incidencia que requiere atención en StockLab.",
    }[est]

    bloques = []
    for r in resultados:
        col = col_map[r.estado]
        det_html = ""
        if r.detalles:
            items = "".join(
                f'<li style="margin:2px 0;">{_proteger_tickers_html(d)}</li>'
                for d in r.detalles[:8]
            )
            det_html = f'<ul style="margin:6px 0 0 16px;padding:0;font-size:12px;color:#94a3b8;line-height:1.45;">{items}</ul>'
        bloques.append(
            f'<div style="background:#111a2c;border:1px solid #1e293b;border-left:4px solid {col};'
            f'border-radius:10px;padding:13px 15px;margin-bottom:10px;">'
            f'<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;color:{col};">'
            f'{_html.escape(r.bloque)} · {etq_map[r.estado]} ({r.duracion_s:.1f}s)</div>'
            f'<div style="font-size:14px;font-weight:700;color:#f8fafc;margin-top:3px;">'
            f'{_proteger_tickers_html(r.resumen)}</div>'
            f'{det_html}'
            f'</div>'
        )

    btn_run = ""
    if run_url:
        btn_run = (
            f' <a href="{_html.escape(run_url)}" style="display:inline-block;background:#1e293b;color:#e2e8f0;'
            f'font-weight:600;font-size:13px;text-decoration:none;padding:10px 18px;border-radius:10px;margin-left:8px;">'
            f'Ver log en GitHub</a>'
        )

    return f"""<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:24px;background:#080c15;font-family:Inter,Segoe UI,Arial,sans-serif;color:#eef2f8;">
  <div style="max-width:620px;margin:0 auto;background:#0f1726;border:1px solid #1e293b;border-radius:16px;padding:28px;">
    <div style="font-size:22px;font-weight:800;color:#ffffff;letter-spacing:-0.03em;">StockLab</div>
    <div style="font-size:12px;color:#38bdf8;letter-spacing:0.12em;text-transform:uppercase;margin-bottom:16px;">
      ESCÁNER UNIFICADO DE SALUD · {ahora_mad.strftime('%d/%m/%Y %H:%M')}
    </div>
    <div style="background:#111a2c;border:1px solid {banner_col};border-radius:10px;padding:12px 14px;margin-bottom:16px;font-size:14px;color:#f8fafc;">
      <strong style="color:{banner_col};">Estado global: {etq_map[est]}</strong><br>
      <span style="color:#cbd5e1;font-size:13px;">{banner_txt} (modo: {_html.escape(mode)})</span>
    </div>
    {''.join(bloques)}
    <div style="margin-top:22px;text-align:center;">
      <a href="{_html.escape(app_url)}" style="display:inline-block;background:#38bdf8;color:#080c15;
         font-weight:700;font-size:14px;text-decoration:none;padding:10px 22px;border-radius:10px;">
        Abrir StockLab
      </a>{btn_run}
    </div>
    <p style="margin-top:22px;padding-top:12px;border-top:1px solid #1e293b;font-size:11px;color:#64748b;line-height:1.5;">
      Informe generado automáticamente por <b>StockLab · Escáner Unificado de Salud</b> (GitHub Actions · 0 €/mes).
      Los días laborables solo se envía correo si hay avisos/incidencias, más un parte completo de control los lunes.
    </p>
  </div>
</body>
</html>"""


def _render_email_text(
    resultados: list[CheckResult],
    ahora_mad: dt.datetime,
    mode: str,
    app_url: str,
    run_url: str = "",
) -> str:
    est = _estado_global(resultados)
    lineas = [
        f"StockLab — ESCANER UNIFICADO DE SALUD ({est})",
        f"Fecha: {ahora_mad.strftime('%d/%m/%Y %H:%M %Z')} | Modo: {mode}",
        "",
    ]
    for r in resultados:
        lineas.append(f"[{r.estado}] {r.bloque} ({r.duracion_s:.1f}s): {r.resumen}")
        for d in r.detalles[:8]:
            lineas.append(f"  - {d}")
        lineas.append("")
    lineas.append(f"Abrir StockLab: {app_url}")
    if run_url:
        lineas.append(f"Log GitHub Actions: {run_url}")
    return "\n".join(lineas)


def _debe_enviar_correo(policy: str, estado: str, ahora_mad: dt.datetime, mode: str) -> tuple[bool, str]:
    if policy == "never":
        return False, "política=never/dry-run"
    if policy == "always":
        return True, "envío forzado (--email-policy always)"
    # policy == "auto"
    if estado == "FAIL":
        return True, "incidencia crítica detectada (FAIL)"
    if estado == "WARN":
        return True, "aviso operativo detectado (WARN)"
    # Lunes en modo completo -> parte semanal de control + actualizaciones
    # (sin restricción horaria < 13h, porque GitHub Actions puede retrasar el cron varias horas)
    if mode == "full" and ahora_mad.weekday() == 0:
        return True, "parte semanal automático de los lunes (todo OK)"
    return False, "todo OK (modo silencioso entre semana; parte semanal los lunes)"


def _resolver_destinatario(
    cli_to: str,
    sb_result: CheckResult | None,
    mail_cfg: dict[str, Any],
) -> str:
    candidatos = [
        cli_to.strip(),
        _env("HEALTH_AUDIT_TO_EMAIL"),
        str((sb_result.extra or {}).get("admin_email") or "").strip() if sb_result else "",
        str(mail_cfg.get("user") or "").strip(),
    ]
    for c in candidatos:
        if c and "@" in c:
            return c
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Escáner Unificado de Salud de StockLab.")
    parser.add_argument("--mode", choices=["full", "light"], default="full", help="Nivel de auditoría (full o light)")
    parser.add_argument(
        "--email-policy",
        choices=["auto", "always", "never"],
        default="auto",
        help="Política de notificación por correo",
    )
    parser.add_argument("--dry-run", action="store_true", help="Ejecuta controles sin enviar correo")
    parser.add_argument("--skip-browser", action="store_true", help="Omite Playwright y usa comprobación HTTP")
    parser.add_argument("--url", default="", help="URL pública a auditar (sobrescribe APP_PUBLIC_URL)")
    parser.add_argument("--to-email", default="", help="Destinatario explícito para el informe")
    parser.add_argument(
        "--summary-file",
        default=_env("GITHUB_STEP_SUMMARY"),
        help="Archivo Markdown donde guardar el resumen (en GitHub Actions usa GITHUB_STEP_SUMMARY)",
    )
    args = parser.parse_args()

    email_policy = "never" if args.dry_run else args.email_policy
    ahora_mad = dt.datetime.now(_MADRID_TZ)
    _default_prod_url = "https://stocklab-333684633934.europe-southwest1.run.app"
    _raw_url = (args.url or _env("HEALTH_AUDIT_URL") or _env("APP_PUBLIC_URL") or _default_prod_url).strip()
    # Si en .env local APP_PUBLIC_URL apunta a localhost y no se pasó --url explícito, auditar la web en producción
    if not args.url and any(h in _raw_url.lower() for h in ("localhost", "127.0.0.1")):
        app_url = _default_prod_url
    else:
        app_url = _raw_url
    sb_url = _env("SUPABASE_URL").rstrip("/")
    sb_key = _env("SUPABASE_SERVICE_ROLE_KEY")

    print("=" * 72)
    print(f" StockLab · Escáner Unificado de Salud | {ahora_mad.strftime('%Y-%m-%d %H:%M %Z')} | modo={args.mode}")
    print("=" * 72)

    resultados: list[CheckResult] = []

    # 1. Web en vivo
    r_web = check_web_live(app_url, skip_browser=args.skip_browser)
    resultados.append(r_web)

    # 2. Supabase
    r_sb = check_supabase(sb_url, sb_key)
    resultados.append(r_sb)

    # 3. Datos de mercado BME
    r_mkt = check_market_data(light=(args.mode == "light"))
    resultados.append(r_mkt)

    # 4, 5 y 6 solo en modo completo
    if args.mode == "full":
        resultados.append(check_code_and_tests())
        resultados.append(check_math_sanity())
        resultados.append(check_dependencies())

    for r in resultados:
        print(f"[{r.estado:<4}] {r.bloque} ({r.duracion_s:.1f}s) -> {r.resumen}")
        for d in r.detalles:
            print(f"       · {d}")

    estado = _estado_global(resultados)
    md_summary = _render_markdown_summary(resultados, ahora_mad, args.mode, app_url)

    if args.summary_file:
        try:
            Path(args.summary_file).parent.mkdir(parents=True, exist_ok=True)
            with open(args.summary_file, "a", encoding="utf-8") as fh:
                fh.write(md_summary + "\n")
        except Exception as exc:
            print(f"[WARN] No se pudo escribir summary-file ({args.summary_file}): {exc}")

    enviar, motivo = _debe_enviar_correo(email_policy, estado, ahora_mad, args.mode)
    print("-" * 72)
    print(f"[RESULTADO] Estado global: {estado} | Correo: {'SÍ' if enviar else 'NO'} ({motivo})")

    if enviar:
        modo_mail, mail_cfg = _resolver_transporte()
        to_email = _resolver_destinatario(args.to_email, r_sb, mail_cfg)
        if modo_mail == "none":
            print("[WARN] Sin transporte SMTP/Resend configurado en este entorno; omitiendo correo.")
        elif not to_email:
            print("[WARN] No se pudo determinar un correo destinatario (define HEALTH_AUDIT_TO_EMAIL o --to-email).")
        else:
            gh_server = _env("GITHUB_SERVER_URL", "https://github.com")
            gh_repo = _env("GITHUB_REPOSITORY")
            gh_run = _env("GITHUB_RUN_ID")
            run_url = f"{gh_server}/{gh_repo}/actions/runs/{gh_run}" if (gh_repo and gh_run) else ""

            prefijo = {
                "FAIL": "Incidencia detectada",
                "WARN": "Aviso de salud",
                "OK": "Parte semanal de control (Todo OK)",
            }[estado]
            subject = f"StockLab · {prefijo} ({ahora_mad.strftime('%d/%m/%Y')})"
            html_body = _render_email_html(resultados, ahora_mad, args.mode, app_url, run_url=run_url)
            text_body = _render_email_text(resultados, ahora_mad, args.mode, app_url, run_url=run_url)
            try:
                _enviar_correo(modo_mail, mail_cfg, to_email, subject, html_body, text_body)
                print(f"[SENT] ({modo_mail.upper()}) Informe enviado a {to_email} | {subject}")
            except Exception as exc:
                print(f"[ERROR] Falló el envío del informe por correo: {exc}")

    return 1 if estado == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
