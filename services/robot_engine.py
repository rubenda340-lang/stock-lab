"""
services/robot_engine.py — Motor Core del Robot Híbrido Diario de StockLab (Fase 4).

Arquitectura en 2 capas:
  - Capa 1 (Reglas Matemáticas Inviolables en Python):
      * Calendario de festivos BME (Bolsa de Madrid) + horario Europe/Madrid (CET/CEST).
      * Bloques dinámicos del 25 % del patrimonio actual (3 base + 1 colchón táctico).
      * Comisiones reales (XTB por defecto: 0 € + 0,20 % Tasa Tobin en compras > 1.000 M€).
      * Stop-Loss obligatorio [-3,0 %, -7,5 %], Trailing Stop automático desde +3,5 % neto.
      * Beneficio neto estricto (> +0,50 € tras todos los costes) en tomas de beneficio.
      * Diversificación sectorial, regla fiscal española de 61 días tras venta en pérdidas,
        y máx. 1 compra nueva por día.
  - Capa 2 (Cerebro Gemini + Google Search en vivo):
      * Analiza las posiciones abiertas + top 6–8 candidatas del BME (116 cotizadas),
        contrasta noticias recientes / hechos relevantes en Google y devuelve decisiones
        estructuradas en JSON con tesis y fuentes verificadas.
  - Auditoría silenciosa de datos de StockLab:
      * Detecta precios nulos/anómalos, cobertura fundamental y consistencia contable.

Diseñado para ejecutarse 100 % headless (GitHub Actions o CLI local) sin tocar los
contratos congelados de StockLab ni cargar jamás scripts de AdSense.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import math
import os
import re
import warnings
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()

MADRID_TZ = ZoneInfo("Europe/Madrid")
HTTP_TIMEOUT = 20

# Umbral oficial del Impuesto sobre Transacciones Financieras en España (Ley 5/2020)
TOBIN_TAX_CAP_THRESHOLD_EUR = 1_000_000_000.0
TOBIN_TAX_RATE = 0.0020  # 0,20 % únicamente en compras

# Perfiles de bróker soportados (parametrizables por temporada)
BROKER_PROFILES: dict[str, dict[str, Any]] = {
    "XTB": {
        "nombre": "XTB (0 € + Tasa Tobin 0,20 % > 1.000 M€)",
        "comision_fija": 0.0,
        "comision_pct": 0.0,
        "comision_min": 0.0,
        "canon_bme_est": 0.0,
    },
    "TRADE_REPUBLIC": {
        "nombre": "Trade Republic (1 € + Tasa Tobin)",
        "comision_fija": 1.0,
        "comision_pct": 0.0,
        "comision_min": 1.0,
        "canon_bme_est": 0.0,
    },
    "MYINVESTOR": {
        "nombre": "MyInvestor (0,12 % mín. 2 € + Tasa Tobin)",
        "comision_fija": 0.0,
        "comision_pct": 0.0012,
        "comision_min": 2.0,
        "canon_bme_est": 0.0,
    },
    "OPENBANK": {
        "nombre": "Openbank (1 € + cánones BME + Tasa Tobin)",
        "comision_fija": 1.0,
        "comision_pct": 0.0,
        "comision_min": 1.0,
        "canon_bme_est": 1.25,
    },
}

DEFAULT_ROBOT_CONFIG: dict[str, Any] = {
    "bloque_pct": 0.25,                 # 25 % del patrimonio por bloque (500 € en 2.000 €; 525 € en 2.100 €)
    "max_posiciones_base": 3,           # 3 bloques normales + 1 colchón táctico (25 %)
    "max_posiciones_total": 4,          # 4ª posición solo ante convicción excepcional
    "confianza_min_compra": 68,         # Umbral mínimo para compra normal
    "confianza_min_cuarta": 82,         # Umbral alto para desplegar el 4º bloque táctico
    "score_min_cuarta": 72.0,           # Score combinado mínimo para usar el colchón
    "stop_min_pct": -3.0,               # Stop mínimo permitido (-3 %)
    "stop_max_pct": -7.5,               # Stop máximo permitido (-7,5 %)
    "objetivo_min_pct": 3.0,            # Objetivo mínimo al abrir (+3 %)
    "beneficio_neto_min_eur": 0.50,     # Nunca vender por "beneficio" si neto <= 0,50 €
    "trailing_breakeven_pct": 3.5,      # Al superar +3,5 % neto -> subir stop a break-even neto
    "trailing_dinamico_pct": 6.0,       # Al superar +6,0 % -> trailing dinámico bajo máximo
    "regla_61_dias": True,              # Regla fiscal Hacienda (2 meses tras venta en pérdidas)
    "max_compras_dia": 1,               # Evitar sobre-operativa en un mismo día
    "precio_min_accion": 0.25,          # Evitar micro-chicharros extremos
    "importe_min_operacion": 150.0,     # No abrir micro-posiciones ineficientes
    "max_candidatas_gemini": 7,         # Candidatas detalladas enviadas a Gemini en pasada de tarde
    "dias_alerta_resultados": 3,        # Aviso explícito si presenta resultados en <= 3 días
    "dias_bloqueo_resultados": 2,       # Bloquear nuevas compras si presenta resultados en <= 2 días
    "var_extrema_manana_pct": 5.0,      # En pasada de mañana, consultar Gemini si |var| >= 5 %
    "var_corrupta_max_pct": 20.0,       # Escudo anti-ticks corruptos/splits (descarta candidatas con |var| >= 20 %)
    "caida_recheck_stop_pct": -15.0,    # Doble verificación de precio antes de stop si caída diaria <= -15 %
    "dias_time_stop_estancada": 28,     # ~20 días laborables: avisar a Gemini si posición plana (-1,5 % a +1,5 %)
    "retencion_dividendo_es": 0.19,     # Retención IRPF España sobre dividendos (19 %)
    "max_noticias_por_valor": 6,        # 6 titulares fechados por empresa foco
}

# Cascada de modelos Gemini (prioridad: Gemini 4 Hydrogen xHigh → High → Flash 3.8/3.7/Lite)
ROBOT_GEMINI_MODELS: list[tuple[str, str | None]] = [
    ("gemini-4-hydrogen", "XHIGH"),
    ("gemini-4-hydrogen", "HIGH"),
    ("gemini-3.8-flash", None),
    ("gemini-3.7-flash", None),
    ("gemini-3.5-flash-lite", None),
    ("gemini-flash-latest", None),
    ("gemini-2.5-flash", None),
]


def _build_thinking_config(types_mod: Any, thinking_level: str | None) -> Any:
    """Construye ThinkingConfig compatible con google-genai 2.x y 3.x (LOW/MEDIUM/HIGH/XHIGH)."""
    if not thinking_level:
        return None
    lvl = str(thinking_level).strip().upper()
    tl_enum = getattr(types_mod, "ThinkingLevel", None)
    val = getattr(tl_enum, lvl, lvl) if tl_enum is not None else lvl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        return types_mod.ThinkingConfig(thinking_level=val)


# ═══════════════════════════════════════════════════════════════════════════
# 1. CALENDARIO BME Y UTILIDADES DE FECHA
# ═══════════════════════════════════════════════════════════════════════════

def _pascua_gregoriana(year: int) -> dt.date:
    """Algoritmo de Meeus/Jones/Butcher para calcular el Domingo de Pascua."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return dt.date(year, month, day)


def festivos_bme(year: int) -> set[dt.date]:
    """Festivos oficiales de cierre de Bolsa de Madrid (BME / TARGET)."""
    pascua = _pascua_gregoriana(year)
    return {
        dt.date(year, 1, 1),                # Año Nuevo
        pascua - dt.timedelta(days=2),      # Viernes Santo
        pascua + dt.timedelta(days=1),      # Lunes de Pascua
        dt.date(year, 5, 1),                # Día del Trabajo
        dt.date(year, 12, 25),              # Navidad
        dt.date(year, 12, 26),              # San Esteban (cierre BME)
    }


def es_dia_habil_bme(fecha: dt.date | None = None) -> bool:
    """True si la fecha es día laborable de negociación en Bolsa de Madrid."""
    f = fecha or dt.datetime.now(MADRID_TZ).date()
    if f.weekday() >= 5:
        return False
    return f not in festivos_bme(f.year)


def es_media_sesion_bme(fecha: dt.date | None = None) -> bool:
    """True en medias sesiones oficiales de Bolsa de Madrid (24 dic y 31 dic, cierre a las 14:00)."""
    f = fecha or dt.datetime.now(MADRID_TZ).date()
    return es_dia_habil_bme(f) and (f.month == 12 and f.day in (24, 31))


def ahora_madrid() -> dt.datetime:
    return dt.datetime.now(MADRID_TZ)


# ═══════════════════════════════════════════════════════════════════════════
# 2. SIMULADOR DE COMISIONES REALES Y TASA TOBIN ESPAÑA
# ═══════════════════════════════════════════════════════════════════════════

def calcular_coste_operacion(
    accion: str,
    importe_bruto: float,
    market_cap: float | None = None,
    broker_profile: str = "XTB",
) -> dict[str, float]:
    """
    Calcula comisión de bróker, Tasa Tobin (0,20 % en compras > 1.000 M€) y coste total.
    """
    prof = BROKER_PROFILES.get(str(broker_profile or "XTB").upper(), BROKER_PROFILES["XTB"])
    bruto = max(0.0, float(importe_bruto or 0.0))
    if prof["comision_pct"] > 0:
        com = max(float(prof["comision_min"]), bruto * float(prof["comision_pct"]))
    else:
        com = float(prof["comision_fija"])
    com += float(prof.get("canon_bme_est", 0.0))
    com = round(com, 2)

    tobin = 0.0
    if str(accion).upper() == "COMPRA":
        cap = float(market_cap or 0.0)
        # Conservador: si falta el market_cap en fuente, asumimos que podría superar 1.000 M€ solo si cap==0?
        # Mejor: aplicamos Tobin si cap >= 1.000 M€ (dato verificado en fundamentales).
        if cap >= TOBIN_TAX_CAP_THRESHOLD_EUR:
            tobin = round(bruto * TOBIN_TAX_RATE, 2)

    total = round(com + tobin, 2)
    return {
        "comision_broker": com,
        "tasa_tobin": tobin,
        "coste_total": total,
    }


def calcular_pnl_neto_posicion(
    acciones: float,
    precio_entrada: float,
    comision_entrada: float,
    tasa_tobin_entrada: float,
    precio_actual: float,
    broker_profile: str = "XTB",
) -> dict[str, float]:
    """Calcula P&L bruto y P&L neto real si vendiéramos hoy al `precio_actual`."""
    acc = float(acciones or 0.0)
    p_ent = float(precio_entrada or 0.0)
    p_act = float(precio_actual or 0.0)
    imp_compra = acc * p_ent
    imp_venta = acc * p_act
    costes_entrada = float(comision_entrada or 0.0) + float(tasa_tobin_entrada or 0.0)
    coste_venta = calcular_coste_operacion("VENTA", imp_venta, market_cap=None, broker_profile=broker_profile)["coste_total"]
    coste_total_inv = imp_compra + costes_entrada
    pnl_bruto = imp_venta - imp_compra
    pnl_neto = imp_venta - coste_venta - coste_total_inv
    pnl_neto_pct = (pnl_neto / coste_total_inv * 100.0) if coste_total_inv > 0 else 0.0
    break_even_precio = ((coste_total_inv + coste_venta) / acc) if acc > 0 else p_ent
    return {
        "valor_actual": round(imp_venta, 2),
        "coste_total_inversion": round(coste_total_inv, 2),
        "coste_venta_est": round(coste_venta, 2),
        "pnl_bruto_eur": round(pnl_bruto, 2),
        "pnl_neto_eur": round(pnl_neto, 2),
        "pnl_neto_pct": round(pnl_neto_pct, 2),
        "break_even_precio": round(break_even_precio, 4),
    }


# ═══════════════════════════════════════════════════════════════════════════
# 3. CLIENTE REST SUPABASE (SERVICE ROLE · HEADLESS)
# ═══════════════════════════════════════════════════════════════════════════

class SupabaseAdminClient:
    """Cliente REST ligero con service_role para operar sobre la cuenta del robot."""

    def __init__(self, url: str | None = None, service_key: str | None = None):
        self.url = (url or os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
        self.key = (service_key or os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not self.url or not self.key:
            raise RuntimeError("Faltan SUPABASE_URL y/o SUPABASE_SERVICE_ROLE_KEY.")

    def _headers(self, prefer: str | None = None) -> dict[str, str]:
        h = {"apikey": self.key, "Content-Type": "application/json"}
        if self.key.startswith("eyJ"):
            h["Authorization"] = f"Bearer {self.key}"
        if prefer:
            h["Prefer"] = prefer
        return h

    def table_exists(self, table: str) -> bool:
        try:
            r = requests.get(
                f"{self.url}/rest/v1/{table}",
                headers=self._headers(),
                params={"select": "*", "limit": 1},
                timeout=HTTP_TIMEOUT,
            )
            return r.status_code == 200
        except Exception:
            return False

    def get(self, table: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        r = requests.get(
            f"{self.url}/rest/v1/{table}",
            headers=self._headers(),
            params=params or {},
            timeout=HTTP_TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def insert(
        self,
        table: str,
        payload: dict[str, Any] | list[dict[str, Any]],
        upsert: bool = False,
        on_conflict: str | None = None,
    ) -> list[dict[str, Any]]:
        prefer = "resolution=merge-duplicates,return=representation" if upsert else "return=representation"
        params = {"on_conflict": on_conflict} if (upsert and on_conflict) else None
        r = requests.post(
            f"{self.url}/rest/v1/{table}",
            headers=self._headers(prefer=prefer),
            params=params,
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        if not r.ok:
            raise RuntimeError(f"Supabase POST {table} HTTP {r.status_code}: {r.text[:300]}")
        data = r.json() if r.text.strip() else []
        return data if isinstance(data, list) else [data]

    def patch(self, table: str, params: dict[str, Any], payload: dict[str, Any]) -> None:
        r = requests.patch(
            f"{self.url}/rest/v1/{table}",
            headers=self._headers(prefer="return=minimal"),
            params=params,
            json=payload,
            timeout=HTTP_TIMEOUT,
        )
        if not r.ok:
            raise RuntimeError(f"Supabase PATCH {table} HTTP {r.status_code}: {r.text[:300]}")

    def delete(self, table: str, params: dict[str, Any]) -> None:
        r = requests.delete(
            f"{self.url}/rest/v1/{table}",
            headers=self._headers(prefer="return=minimal"),
            params=params,
            timeout=HTTP_TIMEOUT,
        )
        if not r.ok:
            raise RuntimeError(f"Supabase DELETE {table} HTTP {r.status_code}: {r.text[:300]}")


# ═══════════════════════════════════════════════════════════════════════════
# 4. ESCANEO UNIFICADO DEL MERCADO BME (116 EMPRESAS) + AUDITORÍA STOCKLAB
# ═══════════════════════════════════════════════════════════════════════════

def reconstruir_estado_cartera_desde_ledger(ops_cartera: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Reconstruye liquidez y posiciones abiertas desde las filas reales de `public.cartera`
    (misma lógica contable que database/cartera.py).
    """
    ops_ord = sorted(
        ops_cartera or [],
        key=lambda r: (str(r.get("fecha") or ""), int(r.get("id") or 0)),
    )
    liquidez = 0.0
    capital_aportado = 0.0
    posiciones: dict[str, dict[str, Any]] = {}

    for op in ops_ord:
        tipo = str(op.get("tipo") or "").upper()
        tk = str(op.get("ticker") or "").strip().upper()
        nom = str(op.get("empresa_nombre") or tk)
        cant = float(op.get("cantidad") or 0.0)
        imp = float(op.get("importe_total") or 0.0)
        com = float(op.get("comision") or 0.0)
        fecha = str(op.get("fecha") or "")[:10]

        if tipo == "INGRESO_EFECTIVO":
            liquidez += imp
            capital_aportado += imp
        elif tipo == "RETIRADA_EFECTIVO":
            liquidez -= imp
            capital_aportado -= imp
        elif tipo == "DIVIDENDO":
            liquidez += max(0.0, imp - com)
        elif tipo == "COMISION":
            liquidez -= (imp + com)
        elif tipo == "COMPRA" and tk:
            liquidez -= (imp + com)
            p = posiciones.setdefault(
                tk,
                {
                    "ticker": tk,
                    "empresa_nombre": nom,
                    "acciones": 0.0,
                    "coste_bruto": 0.0,
                    "comisiones": 0.0,
                    "fecha_primera_compra": fecha,
                },
            )
            p["acciones"] += cant
            p["coste_bruto"] += imp
            p["comisiones"] += com
        elif tipo == "VENTA" and tk:
            liquidez += (imp - com)
            if tk in posiciones and posiciones[tk]["acciones"] > 0:
                p = posiciones[tk]
                ratio = min(1.0, cant / p["acciones"])
                p["acciones"] = max(0.0, p["acciones"] - cant)
                p["coste_bruto"] = max(0.0, p["coste_bruto"] * (1.0 - ratio))
                p["comisiones"] = max(0.0, p["comisiones"] * (1.0 - ratio))
                if p["acciones"] <= 1e-6:
                    del posiciones[tk]

    abiertas = []
    for tk, p in posiciones.items():
        if p["acciones"] > 1e-6:
            p["precio_medio"] = p["coste_bruto"] / p["acciones"]
            abiertas.append(p)

    return {
        "liquidez": round(liquidez, 2),
        "capital_aportado": round(capital_aportado, 2),
        "posiciones": abiertas,
    }


def escanear_universo_bme(
    solo_tickers: list[str] | None = None,
    incluir_fundamentales: bool = True,
) -> dict[str, Any]:
    """
    Escanea el universo BME de StockLab reutilizando los motores oficiales:
      - database.connection.init_db + empresas activas (116)
      - data_provider (precios intradía + histórico 1y batch)
      - views.ranking (fundamentales + score Calidad/Oportunidad V8.5)
      - services.signal_engine (marea IBEX + indicadores técnicos RSI/ATR/SMA/señal)
      - services.event_sync (próximos dividendos y resultados)
    """
    import market_data
    from database.connection import init_db, query_all
    from services.data_provider import get_intraday_variation, get_price_batch
    from services import signal_engine

    init_db()
    empresas_rows = query_all(
        "SELECT ticker, nombre, sector, mercado, es_ibex35 "
        "FROM empresas WHERE activa = 1 AND mercado = 'BME' ORDER BY nombre"
    )
    if solo_tickers:
        wanted = {t.strip().upper() for t in solo_tickers}
        empresas_rows = [e for e in empresas_rows if str(e["ticker"]).strip().upper() in wanted]

    tickers = [str(e["ticker"]).strip().upper() for e in empresas_rows]
    anomalias: list[dict[str, Any]] = []

    # 1. IBEX 35 (benchmark + marea de mercado)
    ibex_info = {}
    df_ibex_1y = pd.DataFrame()
    try:
        ibex_info = market_data.get_stock_data("^IBEX") or {}
    except Exception as exc:
        anomalias.append({"tipo": "ibex_quote_error", "detalle": str(exc)[:180]})
    try:
        df_ibex_1y = market_data.get_price_history("^IBEX", period="1y", interval="1d")
        if df_ibex_1y is None:
            df_ibex_1y = pd.DataFrame()
    except Exception:
        df_ibex_1y = pd.DataFrame()

    marea = signal_engine.calcular_marea_mercado(df_ibex_1y if not df_ibex_1y.empty else None)

    # 2. Precios intradía en paralelo + batch histórico 1y
    variaciones_map: dict[str, tuple[float, float]] = {}

    def _fetch_var(tk: str):
        try:
            p, v = get_intraday_variation(tk)
            if p and float(p) > 0:
                return tk, float(p), float(v or 0.0)
        except Exception:
            pass
        return tk, None, None

    if tickers:
        with concurrent.futures.ThreadPoolExecutor(max_workers=14) as ex:
            for tk, p, v in ex.map(_fetch_var, tickers):
                if p is not None:
                    variaciones_map[tk] = (p, v if v is not None else 0.0)

    df_batch = pd.DataFrame()
    if tickers:
        try:
            df_batch = get_price_batch(tuple(tickers), period="1y")
        except TypeError:
            df_batch = get_price_batch(tuple(tickers))
        except Exception as exc:
            anomalias.append({"tipo": "batch_history_error", "detalle": str(exc)[:180]})

    # 3. Fundamentales + Scoring oficial StockLab (solo si incluir_fundamentales=True)
    fund_dict: dict[str, dict[str, Any]] = {}
    calc_score_fn = None
    if incluir_fundamentales and tickers:
        try:
            from views.ranking import (
                cargar_todos_los_fundamentales_en_paralelo,
                calcular_score_stocklab_v7,
            )
            fund_dict = cargar_todos_los_fundamentales_en_paralelo(tickers) or {}
            calc_score_fn = calcular_score_stocklab_v7
        except Exception as exc:
            anomalias.append({"tipo": "fundamentales_error", "detalle": str(exc)[:180]})

    # 4. Eventos corporativos próximos
    eventos_por_ticker: dict[str, list[dict[str, Any]]] = {}
    try:
        from services.event_sync import obtener_eventos_db, sincronizar_eventos_db
        try:
            sincronizar_eventos_db()
        except Exception:
            pass
        hoy = ahora_madrid().date()
        for ev in obtener_eventos_db() or []:
            f_ev = ev.get("fecha")
            if isinstance(f_ev, str):
                try:
                    f_ev = dt.date.fromisoformat(f_ev[:10])
                except Exception:
                    continue
            if not isinstance(f_ev, dt.date) or f_ev < hoy:
                continue
            tk_ev = str(ev.get("ticker") or "").strip().upper()
            if tk_ev:
                eventos_por_ticker.setdefault(tk_ev, []).append(
                    {
                        "evento": str(ev.get("evento") or ""),
                        "tipo": str(ev.get("tipo") or ""),
                        "fecha": f_ev.isoformat(),
                        "dias": (f_ev - hoy).days,
                        "importancia": str(ev.get("importancia") or ""),
                    }
                )
    except Exception as exc:
        anomalias.append({"tipo": "eventos_error", "detalle": str(exc)[:180]})

    # 5. Consolidar ficha cuantitativa de cada cotizada
    activos: list[dict[str, Any]] = []
    sin_precio = 0
    sin_fundamentales = 0
    suben = bajan = planas = 0

    for emp in empresas_rows:
        tk = str(emp["ticker"]).strip().upper()
        nom = str(emp["nombre"] or tk)
        sector = str(emp.get("sector") or "Otros")
        es_ibex = bool(int(emp.get("es_ibex35") or 0))

        sub = signal_engine.obtener_serie_ticker(df_batch, tk) if not df_batch.empty else None
        precio, var_dia = variaciones_map.get(tk, (None, None))
        if precio is None and sub is not None and not sub.empty:
            try:
                p_fb, v_fb = get_intraday_variation(tk, df_historico=sub)
                if p_fb and float(p_fb) > 0:
                    precio, var_dia = float(p_fb), float(v_fb or 0.0)
            except Exception:
                pass

        if precio is None or precio <= 0:
            sin_precio += 1
            continue

        var_dia = float(var_dia or 0.0)
        if var_dia > 0.05:
            suben += 1
        elif var_dia < -0.05:
            bajan += 1
        else:
            planas += 1

        if abs(var_dia) >= 25.0:
            anomalias.append(
                {
                    "tipo": "variacion_extrema",
                    "ticker": tk,
                    "detalle": f"{nom} ({tk}) muestra variación diaria extrema {var_dia:+.2f}% (posible split o tick anómalo).",
                }
            )

        info_f = fund_dict.get(tk, {}) if isinstance(fund_dict, dict) else {}
        if incluir_fundamentales and not info_f:
            sin_fundamentales += 1

        score_cal = 50.0
        score_opo = 50.0
        if calc_score_fn is not None and sub is not None and not sub.empty:
            try:
                sc = calc_score_fn(sub, info_f, var_dia, sector=sector) or {}
                score_cal = float(sc.get("score_calidad") or 50.0)
                score_opo = float(sc.get("score_oportunidad") or 50.0)
            except Exception:
                pass

        # Indicadores técnicos y señal del Radar IA oficial (sin modificar signal_engine)
        ind_tec: dict[str, Any] = {}
        senal_5d = senal_20d = "LATERAL"
        score_tec_5d = score_tec_20d = 0.0
        if sub is not None and len(sub) >= 35:
            try:
                ind_raw = signal_engine.calcular_indicadores(sub) or {}
                fila_sig = signal_engine.calcular_fila_ticker(sub, marea, tilt=0.0, ticker=tk, nombre=nom) or {}
                atr_abs = float(ind_raw.get("atr") or 0.0)
                atr_pct = (atr_abs / precio * 100.0) if (atr_abs > 0 and precio > 0) else 2.4
                ind_tec = {
                    "rsi": round(float(ind_raw.get("rsi") or 50.0), 1),
                    "adx": round(float(ind_raw.get("adx") or 20.0), 1),
                    "atr_pct": round(atr_pct, 2),
                    "rvol": round(float(ind_raw.get("rvol") or 1.0), 2),
                    "dist_sma20_pct": round(float(ind_raw.get("dist_sma20") or 0.0) * 100.0, 2),
                    "dist_sma50_pct": round(float(ind_raw.get("dist_sma50") or 0.0) * 100.0, 2),
                    "soporte": round(float(ind_raw.get("soporte") or 0.0), 3) if ind_raw.get("soporte") else None,
                    "resistencia": round(float(ind_raw.get("resistencia") or 0.0), 3) if ind_raw.get("resistencia") else None,
                    "vol_medio_eur": round(float(sub["Close"].tail(20).mean() * sub["Volume"].tail(20).mean()), 0)
                    if ("Volume" in sub.columns and len(sub) >= 20)
                    else 0.0,
                }
                s5 = fila_sig.get("5d") or fila_sig.get("corto") or {}
                s20 = fila_sig.get("20d") or fila_sig.get("medio") or {}
                if isinstance(s5, dict):
                    senal_5d = str(s5.get("senal") or s5.get("direccion") or "LATERAL")
                    score_tec_5d = round(float(s5.get("score") or 0.0), 2)
                if isinstance(s20, dict):
                    senal_20d = str(s20.get("senal") or s20.get("direccion") or "LATERAL")
                    score_tec_20d = round(float(s20.get("score") or 0.0), 2)
            except Exception:
                pass

        mcap = float(info_f.get("marketCap") or 0.0) if isinstance(info_f, dict) else 0.0
        per = info_f.get("trailingPE") or info_f.get("forwardPE") if isinstance(info_f, dict) else None
        roe = info_f.get("returnOnEquity") if isinstance(info_f, dict) else None
        div_y = info_f.get("dividendYield") if isinstance(info_f, dict) else None

        # Score combinado del robot para preselección (Calidad + Oportunidad + Técnico)
        bonus_tec = (10.0 if senal_20d == "ALCISTA" else (-10.0 if senal_20d == "BAJISTA" else 0.0)) + (
            5.0 if senal_5d == "ALCISTA" else (-5.0 if senal_5d == "BAJISTA" else 0.0)
        )
        score_combinado = round(0.45 * score_cal + 0.45 * score_opo + 0.10 * (50.0 + bonus_tec * 2.5), 1)

        activos.append(
            {
                "ticker": tk,
                "nombre": nom,
                "sector": sector,
                "es_ibex35": es_ibex,
                "precio": round(precio, 4),
                "variacion_dia": round(var_dia, 2),
                "market_cap": mcap,
                "aplica_tobin": mcap >= TOBIN_TAX_CAP_THRESHOLD_EUR,
                "per": round(float(per), 2) if per is not None and not pd.isna(per) else None,
                "roe_pct": round(float(roe) * 100.0 if abs(float(roe)) <= 5.0 else float(roe), 2)
                if roe is not None and not pd.isna(roe)
                else None,
                "dividendo_pct": round(float(div_y) * 100.0 if float(div_y) <= 0.4 else float(div_y), 2)
                if div_y is not None and not pd.isna(div_y) and float(div_y) >= 0
                else None,
                "score_calidad": round(score_cal, 1),
                "score_oportunidad": round(score_opo, 1),
                "score_combinado": score_combinado,
                "senal_5d": senal_5d,
                "senal_20d": senal_20d,
                "score_tec_5d": score_tec_5d,
                "score_tec_20d": score_tec_20d,
                "tecnico": ind_tec,
                "eventos_proximos": eventos_por_ticker.get(tk, []),
            }
        )

    if not solo_tickers and sin_precio >= 8:
        anomalias.append(
            {
                "tipo": "cobertura_precios_baja",
                "detalle": f"{sin_precio} empresas BME sin precio disponible en el escaneo.",
            }
        )
    if incluir_fundamentales and not solo_tickers and sin_fundamentales >= 20:
        anomalias.append(
            {
                "tipo": "cobertura_fundamentales_baja",
                "detalle": f"{sin_fundamentales} empresas BME sin fundamentales cargados.",
            }
        )

    ibex_precio = None
    ibex_var_dia = None
    try:
        if ibex_info.get("precio_actual"):
            ibex_precio = round(float(ibex_info["precio_actual"]), 2)
        if ibex_info.get("variacion_diaria") is not None:
            ibex_var_dia = round(float(ibex_info["variacion_diaria"]), 2)
    except Exception:
        pass

    return {
        "fecha": ahora_madrid().date().isoformat(),
        "hora_madrid": ahora_madrid().strftime("%H:%M"),
        "ibex_nivel": ibex_precio,
        "ibex_var_dia": ibex_var_dia,
        "marea_mercado": marea if isinstance(marea, dict) else {},
        "amplitud": {
            "cotizadas": len(activos),
            "suben": suben,
            "planas": planas,
            "bajan": bajan,
            "sin_precio": sin_precio,
        },
        "activos": activos,
        "por_ticker": {a["ticker"]: a for a in activos},
        "anomalias": anomalias,
    }


def enriquecer_con_noticias(activos_lista: list[dict[str, Any]], max_items: int = 4) -> None:
    """Añade titulares recientes + sentimiento de StockLab solo a las empresas foco (abiertas + candidatas)."""
    try:
        from services.news_sentiment import obtener_noticias
    except Exception:
        return

    for act in activos_lista:
        try:
            noticias = obtener_noticias(act["nombre"], act["ticker"], max_items=max_items) or []
            resumen = []
            pos = neg = neu = 0
            for n in noticias[:max_items]:
                sent = str(n.get("sentimiento") or "neutral").lower()
                if "pos" in sent:
                    pos += 1
                elif "neg" in sent:
                    neg += 1
                else:
                    neu += 1
                resumen.append(
                    {
                        "titulo": str(n.get("titulo") or "")[:140],
                        "fuente": str(n.get("fuente") or ""),
                        "fecha": str(n.get("fecha_str") or n.get("fecha") or ""),
                        "sentimiento": sent,
                    }
                )
            act["noticias"] = resumen
            act["sentimiento_resumen"] = {"positivas": pos, "neutrales": neu, "negativas": neg}
        except Exception:
            act["noticias"] = []
            act["sentimiento_resumen"] = {"positivas": 0, "neutrales": 0, "negativas": 0}


# ═══════════════════════════════════════════════════════════════════════════
# 5. REGLAS DURAS INVIOLABLES (STOPS, TRAILING, 61 DÍAS, PRESELECCIÓN)
# ═══════════════════════════════════════════════════════════════════════════

def obtener_tickers_bloqueados_61d(
    ops_log: list[dict[str, Any]],
    hoy: dt.date | None = None,
) -> dict[str, str]:
    """
    Regla fiscal española de los 2 meses (61 días naturales):
    si un valor se vendió con pérdidas netas en los últimos 61 días, queda bloqueado para recompra.
    """
    ref = hoy or ahora_madrid().date()
    bloqueados: dict[str, str] = {}
    for op in ops_log or []:
        if str(op.get("accion") or "").upper() != "VENTA":
            continue
        if op.get("dry_run"):
            continue
        pnl = op.get("pnl_neto_eur")
        if pnl is None or float(pnl) >= 0:
            continue
        try:
            f_op = dt.date.fromisoformat(str(op.get("fecha") or "")[:10])
        except Exception:
            continue
        dias = (ref - f_op).days
        if 0 <= dias < 61:
            tk = str(op.get("ticker") or "").strip().upper()
            desbloqueo = (f_op + dt.timedelta(days=61)).isoformat()
            if tk and (tk not in bloqueados or desbloqueo > bloqueados[tk]):
                bloqueados[tk] = desbloqueo
    return bloqueados


def _tiene_resultados_inminentes(eventos: list[dict[str, Any]] | None, dias_bloqueo: int = 2) -> tuple[bool, str]:
    """True si la empresa presenta resultados corporativos dentro de `<= dias_bloqueo` días naturales."""
    for ev in eventos or []:
        tipo = str(ev.get("tipo") or "").lower()
        titulo = str(ev.get("evento") or "").lower()
        dias = ev.get("dias")
        if dias is None:
            continue
        if ("resultado" in tipo or "resultado" in titulo) and 0 <= int(dias) <= dias_bloqueo:
            return True, f"Presentación de resultados en {int(dias)} día(s) ({ev.get('fecha')})."
    return False, ""


def _doble_verificacion_precio_stop(ticker: str, precio_detectado: float) -> tuple[bool, float, str]:
    """
    Escudo anti-tick corrupto para stops ante caídas diarias extremas (<= -15 %):
    consulta una segunda lectura independiente vía market_data.get_stock_data().
    Si discrepa > 8 %, bloquea el falso stop y registra anomalía.
    """
    try:
        import market_data
        fresh = market_data.get_stock_data(ticker) or {}
        p2 = fresh.get("precio_actual")
        if p2 is not None and float(p2) > 0:
            p2f = float(p2)
            diff_pct = abs(p2f - precio_detectado) / max(p2f, 1e-6) * 100.0
            if diff_pct > 8.0:
                return (
                    False,
                    p2f,
                    f"Posible tick corrupto en {ticker}: lectura 1={precio_detectado:.3f} € vs verificación={p2f:.3f} € (desfase {diff_pct:.1f}%).",
                )
            return True, p2f, ""
    except Exception:
        pass
    return True, precio_detectado, ""


def evaluar_watchlist_robot(
    watchlist_rows: list[dict[str, Any]],
    por_ticker: dict[str, dict[str, Any]],
    tickers_abiertos: set[str],
    bloqueados_61d: dict[str, str],
) -> list[dict[str, Any]]:
    """
    Lee la Watchlist propia del robot y marca qué valores han alcanzado o están a <= 3 %
    de su precio objetivo para priorizarlos automáticamente en el dossier de Gemini.
    """
    evaluada: list[dict[str, Any]] = []
    for row in watchlist_rows or []:
        tk = str(row.get("ticker") or "").strip().upper()
        if not tk or tk in tickers_abiertos or tk in bloqueados_61d or tk not in por_ticker:
            continue
        mkt = por_ticker[tk]
        p_act = float(mkt["precio"])
        try:
            p_obj = float(row.get("precio_objetivo") or 0.0)
        except (TypeError, ValueError):
            p_obj = 0.0
        tipo_obj = str(row.get("tipo_objetivo") or "COMPRA_EN_CAIDA").upper()
        estado = "SEGUIMIENTO"
        dist_pct = None
        if p_obj > 0:
            dist_pct = round(((p_act - p_obj) / p_obj) * 100.0, 2)
            if tipo_obj == "COMPRA_EN_RUPTURA":
                if p_act >= p_obj:
                    estado = "OBJETIVO_WATCHLIST_ALCANZADO"
                elif ((p_obj - p_act) / p_obj) * 100.0 <= 3.0:
                    estado = "CERCA_OBJETIVO_WATCHLIST"
            else:  # COMPRA_EN_CAIDA
                if p_act <= p_obj:
                    estado = "OBJETIVO_WATCHLIST_ALCANZADO"
                elif ((p_act - p_obj) / p_obj) * 100.0 <= 3.0:
                    estado = "CERCA_OBJETIVO_WATCHLIST"
        evaluada.append(
            {
                "ticker": tk,
                "nombre": mkt.get("nombre", tk),
                "precio_actual": p_act,
                "precio_objetivo": p_obj if p_obj > 0 else None,
                "tipo_objetivo": tipo_obj,
                "distancia_pct": dist_pct,
                "estado_watchlist": estado,
                "motivo_guardado": str(row.get("motivo") or ""),
            }
        )
    # Priorizar los alcanzados primero, luego los cercanos
    orden_prio = {"OBJETIVO_WATCHLIST_ALCANZADO": 0, "CERCA_OBJETIVO_WATCHLIST": 1, "SEGUIMIENTO": 2}
    evaluada.sort(key=lambda x: (orden_prio.get(x["estado_watchlist"], 9), abs(x["distancia_pct"] or 999.0)))
    return evaluada


def detectar_dividendos_pendientes(
    planes_abiertos: list[dict[str, Any]],
    ops_cartera: list[dict[str, Any]],
    hoy: dt.date | None = None,
    retencion_irpf: float = 0.19,
) -> list[dict[str, Any]]:
    """
    Detecta dividendos reales (fechas ex-dividend entre `fecha_entrada + 1d` y `hoy`)
    para las posiciones abiertas del robot que aún no estén abonados en `public.cartera`,
    aplicando la retención fiscal española (19 % IRPF) para reflejar el cobro neto real.
    """
    ref = hoy or ahora_madrid().date()
    ya_cobrados: set[tuple[str, str]] = set()
    for op in ops_cartera or []:
        if str(op.get("tipo") or "").upper() == "DIVIDENDO" and op.get("ticker"):
            ya_cobrados.add((str(op["ticker"]).strip().upper(), str(op.get("fecha") or "")[:10]))

    pendientes: list[dict[str, Any]] = []
    try:
        import yfinance as yf
    except Exception:
        return pendientes

    for plan in planes_abiertos or []:
        tk = str(plan.get("ticker") or "").strip().upper()
        acc = float(plan.get("acciones") or 0.0)
        if not tk or acc <= 0:
            continue
        try:
            f_ent = dt.date.fromisoformat(str(plan.get("fecha_entrada") or "")[:10])
        except Exception:
            continue
        if f_ent >= ref:
            continue
        try:
            divs = yf.Ticker(tk).dividends
            if divs is None or divs.empty:
                continue
            for ts_idx, div_val in divs.tail(4).items():
                f_ex = ts_idx.date() if hasattr(ts_idx, "date") else dt.date.fromisoformat(str(ts_idx)[:10])
                # Para tener derecho a dividendo hay que haber comprado ANTES de la fecha ex-dividend
                if not (f_ent < f_ex <= ref):
                    continue
                div_ps = float(div_val or 0.0)
                if div_ps <= 0:
                    continue
                f_ex_iso = f_ex.isoformat()
                if (tk, f_ex_iso) in ya_cobrados:
                    continue
                bruto = round(acc * div_ps, 2)
                ret = round(bruto * float(retencion_irpf), 2)
                neto = round(bruto - ret, 2)
                if neto <= 0:
                    continue
                pendientes.append(
                    {
                        "ticker": tk,
                        "empresa_nombre": str(plan.get("empresa_nombre") or tk),
                        "fecha": f_ex_iso,
                        "acciones": acc,
                        "dividendo_por_accion": round(div_ps, 4),
                        "importe_bruto": bruto,
                        "retencion_irpf": ret,
                        "importe_neto": neto,
                    }
                )
        except Exception:
            continue
    return pendientes


def evaluar_niveles_automaticos(
    planes_abiertos: list[dict[str, Any]],
    por_ticker: dict[str, dict[str, Any]],
    broker_profile: str,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """
    Evalúa reglas matemáticas automáticas sobre posiciones abiertas:
      - Actualiza `max_precio_visto` y sube `trailing stop` si procede (nunca baja un stop).
      - Detecta ventas obligatorias por Stop-Loss / Trailing Stop (con doble verificación ante
        caídas diarias extremas <= -15 % para bloquear falsos stops por ticks corruptos).
      - Detecta posiciones que han alcanzado su objetivo (con beneficio neto > min) o
        tienen movimiento intradía extremo (para elevarlas a consulta Gemini).
    """
    ventas_obligatorias: list[dict[str, Any]] = []
    actualizaciones_plan: list[dict[str, Any]] = []
    alertas_para_gemini: list[dict[str, Any]] = []
    anomalias_stop: list[dict[str, Any]] = []

    be_trigger = float(cfg.get("trailing_breakeven_pct", 3.5))
    tr_trigger = float(cfg.get("trailing_dinamico_pct", 6.0))
    neto_min = float(cfg.get("beneficio_neto_min_eur", 0.50))
    var_ext_umbral = float(cfg.get("var_extrema_manana_pct", 5.0))
    caida_recheck = float(cfg.get("caida_recheck_stop_pct", -15.0))

    for plan in planes_abiertos:
        tk = str(plan["ticker"]).strip().upper()
        mkt = por_ticker.get(tk)
        if not mkt:
            continue
        precio = float(mkt["precio"])
        var_dia = float(mkt.get("variacion_dia") or 0.0)
        atr_pct = float((mkt.get("tecnico") or {}).get("atr_pct") or 2.4)
        pnl_info = calcular_pnl_neto_posicion(
            acciones=plan["acciones"],
            precio_entrada=plan["precio_entrada"],
            comision_entrada=plan.get("comision_entrada", 0.0),
            tasa_tobin_entrada=plan.get("tasa_tobin_entrada", 0.0),
            precio_actual=precio,
            broker_profile=broker_profile,
        )

        stop_act = float(plan["stop_actual"])
        obj_act = float(plan["objetivo_actual"])
        max_visto = max(float(plan.get("max_precio_visto") or plan["precio_entrada"]), precio)
        trailing_on = bool(plan.get("trailing_activo", False))
        nuevo_stop = stop_act

        # 1. Subir trailing stop automáticamente (protege beneficios ya ganados)
        if pnl_info["pnl_neto_pct"] >= be_trigger:
            be_protegido = round(pnl_info["break_even_precio"] * 1.003, 4)
            if be_protegido > nuevo_stop:
                nuevo_stop = be_protegido
                trailing_on = True

        ganancia_max_pct = ((max_visto - float(plan["precio_entrada"])) / float(plan["precio_entrada"])) * 100.0
        if ganancia_max_pct >= tr_trigger:
            dist_tr = max(0.022, min(0.042, (atr_pct / 100.0) * 1.35))
            stop_tr = round(max_visto * (1.0 - dist_tr), 4)
            if stop_tr > nuevo_stop and stop_tr < precio:
                nuevo_stop = stop_tr
                trailing_on = True

        if max_visto > float(plan.get("max_precio_visto") or 0) or nuevo_stop > stop_act or trailing_on != bool(plan.get("trailing_activo")):
            actualizaciones_plan.append(
                {
                    "id": plan["id"],
                    "ticker": tk,
                    "max_precio_visto": round(max_visto, 4),
                    "stop_actual": round(nuevo_stop, 4),
                    "trailing_activo": trailing_on,
                }
            )

        # 2. Comprobar ejecución automática de Stop-Loss / Trailing Stop
        if precio <= nuevo_stop:
            # Escudo anti-tick corrupto si la caída diaria parece anómala (<= -15 %)
            if var_dia <= caida_recheck:
                ok_p2, _, msg_p2 = _doble_verificacion_precio_stop(tk, precio)
                if not ok_p2:
                    anomalias_stop.append({"tipo": "stop_bloqueado_tick_anomalo", "ticker": tk, "detalle": msg_p2})
                    continue

            motivo = "TRAILING_STOP" if trailing_on and pnl_info["pnl_neto_eur"] > 0 else "STOP_LOSS"
            ventas_obligatorias.append(
                {
                    "plan": plan,
                    "mkt": mkt,
                    "pnl": pnl_info,
                    "motivo_tecnico": motivo,
                    "tesis": (
                        f"Ejecución automática de {motivo} al tocar {precio:.3f} € "
                        f"(stop vigente {nuevo_stop:.3f} €; resultado neto estimado {pnl_info['pnl_neto_eur']:+.2f} €)."
                    ),
                }
            )
            continue

        # 3. Comprobar objetivo alcanzado o movimiento intradía extremo
        if precio >= obj_act and pnl_info["pnl_neto_eur"] >= neto_min:
            alertas_para_gemini.append(
                {
                    "ticker": tk,
                    "razon": "OBJETIVO_ALCANZADO",
                    "detalle": f"Alcanzó objetivo {obj_act:.3f} € (actual {precio:.3f} €, P&L neto {pnl_info['pnl_neto_eur']:+.2f} € / {pnl_info['pnl_neto_pct']:+.2f}%).",
                    "pnl": pnl_info,
                }
            )
        elif abs(var_dia) >= var_ext_umbral:
            alertas_para_gemini.append(
                {
                    "ticker": tk,
                    "razon": "VOLATILIDAD_EXTREMA",
                    "detalle": f"Variación diaria de {var_dia:+.2f}% en posición abierta (P&L neto {pnl_info['pnl_neto_eur']:+.2f} €).",
                    "pnl": pnl_info,
                }
            )

    return {
        "ventas_obligatorias": ventas_obligatorias,
        "actualizaciones_plan": actualizaciones_plan,
        "alertas_para_gemini": alertas_para_gemini,
        "anomalias_stop": anomalias_stop,
    }


def preseleccionar_candidatas(
    activos: list[dict[str, Any]],
    tickers_abiertos: set[str],
    sectores_abiertos: dict[str, int],
    bloqueados_61d: dict[str, str],
    bloque_eur: float,
    es_cuarta_posicion: bool,
    cfg: dict[str, Any],
    watchlist_evaluada: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """
    Filtra las 116 cotizadas BME hasta las 6–8 mejores candidatas operables con `bloque_eur`
    (evitando chicharros, ticks corruptos |var|>=20%, resultados <= 2 días, precios > bloque,
    sectores saturados y valores bloqueados por 61 días). Prioriza valores de la Watchlist
    propia del robot que hayan alcanzado su precio objetivo.
    """
    p_min = float(cfg.get("precio_min_accion", 0.25))
    imp_min = float(cfg.get("importe_min_operacion", 150.0))
    max_cand = int(cfg.get("max_candidatas_gemini", 7))
    var_max = float(cfg.get("var_corrupta_max_pct", 20.0))
    dias_bloq_res = int(cfg.get("dias_bloqueo_resultados", 2))

    wl_map = {w["ticker"]: w for w in (watchlist_evaluada or [])}
    candidatas = []

    for a in activos:
        tk = a["ticker"]
        precio = float(a["precio"] or 0.0)
        var_dia = float(a.get("variacion_dia") or 0.0)
        if tk in tickers_abiertos or tk in bloqueados_61d:
            continue
        # Escudo anti-tick corrupto / split / OPA extrema
        if abs(var_dia) >= var_max:
            continue
        # Freno pre-resultados (<= 2 días evita cara o cruz por gap)
        bloq_res, _ = _tiene_resultados_inminentes(a.get("eventos_proximos"), dias_bloqueo=dias_bloq_res)
        if bloq_res:
            continue
        if precio < p_min or precio > (bloque_eur * 0.995):
            continue
        acc_est = math.floor((bloque_eur * 0.995) / precio)
        if acc_est < 1 or (acc_est * precio) < imp_min:
            continue
        # Diversificación sectorial
        sec = a.get("sector") or "Otros"
        max_sec = 2 if es_cuarta_posicion else 1
        if sectores_abiertos.get(sec, 0) >= max_sec:
            continue
        # Evitar acciones con señal técnica fuertemente bajista en ambos horizontes
        if a.get("senal_5d") == "BAJISTA" and a.get("senal_20d") == "BAJISTA":
            continue
        # Evitar RSI muy sobrecomprado (> 76)
        rsi = float((a.get("tecnico") or {}).get("rsi") or 50.0)
        if rsi > 76.0:
            continue
        # Evitar liquidez casi inexistente (< 15.000 €/día en media 20d si está disponible)
        vol_eur = float((a.get("tecnico") or {}).get("vol_medio_eur") or 0.0)
        if 0 < vol_eur < 15_000.0:
            continue

        item = dict(a)
        wl_info = wl_map.get(tk)
        if wl_info:
            item["watchlist_robot"] = {
                "estado": wl_info["estado_watchlist"],
                "precio_objetivo": wl_info["precio_objetivo"],
                "motivo": wl_info["motivo_guardado"],
            }
        candidatas.append(item)

    def _prio_wl(x: dict[str, Any]) -> int:
        est = (x.get("watchlist_robot") or {}).get("estado")
        if est == "OBJETIVO_WATCHLIST_ALCANZADO":
            return 2
        if est == "CERCA_OBJETIVO_WATCHLIST":
            return 1
        return 0

    candidatas.sort(
        key=lambda x: (
            _prio_wl(x),
            float(x.get("score_combinado") or 0.0),
            1.0 if x.get("es_ibex35") else 0.0,
            float(x.get("score_calidad") or 0.0),
        ),
        reverse=True,
    )
    return candidatas[:max_cand]


# ═══════════════════════════════════════════════════════════════════════════
# 6. CEREBRO GEMINI + GOOGLE SEARCH EN VIVO (JSON ESTRUCTURADO + FALLBACK)
# ═══════════════════════════════════════════════════════════════════════════

def _extraer_json_de_texto(texto: str) -> dict[str, Any] | None:
    """Extrae de forma tolerante el primer objeto JSON válido de la respuesta de Gemini."""
    if not texto:
        return None
    limpio = texto.strip()
    # Quitar cercas ```json ... ```
    m_code = re.search(r"```(?:json)?\s*(\{.*\})\s*```", limpio, flags=re.DOTALL | re.IGNORECASE)
    if m_code:
        limpio = m_code.group(1).strip()
    else:
        i0 = limpio.find("{")
        i1 = limpio.rfind("}")
        if i0 != -1 and i1 > i0:
            limpio = limpio[i0 : i1 + 1]
    try:
        obj = json.loads(limpio)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _extraer_fuentes_grounding(resp: Any) -> list[dict[str, str]]:
    fuentes: list[dict[str, str]] = []
    vistos: set[str] = set()
    try:
        for cand in getattr(resp, "candidates", None) or []:
            gm = getattr(cand, "grounding_metadata", None)
            chunks = getattr(gm, "grounding_chunks", None) or []
            for ch in chunks:
                web = getattr(ch, "web", None)
                uri = getattr(web, "uri", None) if web else None
                title = getattr(web, "title", None) if web else None
                if uri and uri not in vistos:
                    vistos.add(uri)
                    fuentes.append({"titulo": str(title or uri)[:120], "url": str(uri)})
    except Exception:
        pass
    return fuentes[:8]


def consultar_cerebro_gemini(
    turno: str,
    contexto_prompt: dict[str, Any],
    usar_google_search: bool = True,
) -> dict[str, Any]:
    """
    Invoca a Gemini (con Google Search grounding si está disponible) para decidir
    ventas discrecionales, compras (máx. 1) y Watchlist en formato JSON estricto.
    Si falla cuota/red, degrada limpiamente a modo conservador (sin compras ciegas).
    """
    api_key = (
        os.getenv("STOCKLAB_GEMINI_API_KEY")
        or os.getenv("GEMINI_API_KEY")
        or ""
    ).strip()
    if not api_key:
        return {
            "ok": False,
            "modelo": "sin_api_key",
            "ventas": [],
            "compras": [],
            "watchlist": [],
            "resumen_dia": "Modo reglas puro (falta STOCKLAB_GEMINI_API_KEY): se mantienen posiciones y controles automáticos de stop/trailing.",
            "fuentes_web": [],
        }

    try:
        from google import genai
        from google.genai import types
    except Exception as exc:
        return {
            "ok": False,
            "modelo": "sdk_no_disponible",
            "ventas": [],
            "compras": [],
            "watchlist": [],
            "resumen_dia": f"SDK google-genai no disponible ({exc}); solo reglas automáticas.",
            "fuentes_web": [],
        }

    system_instruction = (
        "Eres el Gestor Cuantitativo del Robot Diario de Simulación de StockLab (bolsa española BME). "
        "Tu misión es obtener beneficio neto real sostenible (por modesto que sea, SIEMPRE superior a "
        "comisiones y Tasa Tobin del 0,20 % en grandes valores) protegiendo el capital de 2.000 €.\n"
        "REGLAS ESTRICTAS:\n"
        "1. Responde ÚNICAMENTE con un objeto JSON válido (sin texto fuera del JSON).\n"
        "2. Nunca recomiendes comprar más de 1 valor por sesión. Si ninguna candidata tiene relación "
        "riesgo/beneficio clara o el mercado está muy débil, responde con \"compras\": [] (esperar en liquidez es una gran decisión).\n"
        "3. Presta atención prioritaria a candidatas marcadas con `OBJETIVO_WATCHLIST_ALCANZADO` (planes previos que acaban de llegar a tu soporte objetivo) "
        "y respeta las fechas de las noticias (distingue titulares recientes de hoy/esta semana frente a noticias antiguas).\n"
        "4. Para cada COMPRA, fija un `stop_loss` entre -3 % y -7,5 % del precio actual (apoyándote en ATR y soporte) "
        "y un `objetivo` claro (mínimo +3 % y superior a costes), además de `confianza` (0-100) y `tesis` breve en español.\n"
        "5. Para cada VENTA discrecional: (a) solo propón `OBJETIVO_BENEFICIO` si el beneficio NETO tras costes es > 0,50 €; "
        "(b) si una posición lleva `estancada_time_stop: true` (> 20 días laborables sin moverse) y hay una candidata mucho más fuerte, puedes proponer `ROTACION_ESTANCADA` si es neto positivo o cerca de break-even; "
        "(c) si la tesis fundamental/noticias se ha deteriorado gravemente, propón `DETERIORO_TESIS`.\n"
        "6. Si tienes Google Search activo, verifica noticias críticas de última hora (OPA, ampliación, resultados, profit warning).\n"
        "7. Esquema JSON EXACTO obligatorio:\n"
        "{\n"
        "  \"ventas\": [{\"ticker\": \"XXX.MC\", \"motivo\": \"OBJETIVO_BENEFICIO|ROTACION_ESTANCADA|DETERIORO_TESIS\", \"tesis\": \"...\"}],\n"
        "  \"compras\": [{\"ticker\": \"YYY.MC\", \"stop_loss\": 12.30, \"objetivo\": 13.80, \"confianza\": 78, \"tesis\": \"...\"}],\n"
        "  \"watchlist\": [{\"ticker\": \"ZZZ.MC\", \"precio_objetivo\": 10.50, \"tipo_objetivo\": \"COMPRA_EN_CAIDA\", \"motivo\": \"...\"}],\n"
        "  \"resumen_dia\": \"Resumen ejecutivo en 2-3 frases en español explicando la lectura del BME y el porqué de las decisiones (o de esperar).\"\n"
        "}"
    )

    user_prompt = (
        f"TURNO ACTUAL: {turno}\n"
        f"CONTEXTO COMPLETO DE MERCADO, CARTERA, MEMORIA Y CANDIDATAS (JSON):\n"
        f"{json.dumps(contexto_prompt, ensure_ascii=False, indent=2)}"
    )

    client = genai.Client(api_key=api_key)
    ultimo_error = ""

    # Orden por modelo primero: cada modelo intenta con Google Search y, si Search no está
    # disponible en capa gratuita, cae al MISMO modelo sin Search (usando los 6 titulares de StockLab)
    # antes de bajar al siguiente modelo de la cascada.
    intentos_search = [True, False] if usar_google_search else [False]
    for modelo_item in ROBOT_GEMINI_MODELS:
        modelo, thinking_level = modelo_item if isinstance(modelo_item, tuple) else (str(modelo_item), None)
        for con_search in intentos_search:
            try:
                cfg_kwargs: dict[str, Any] = {
                    "system_instruction": system_instruction,
                    "temperature": 0.25,
                }
                if thinking_level and modelo.startswith("gemini-4-"):
                    cfg_kwargs["thinking_config"] = _build_thinking_config(types, thinking_level)
                if con_search:
                    cfg_kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
                else:
                    cfg_kwargs["response_mime_type"] = "application/json"

                resp = client.models.generate_content(
                    model=modelo,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                txt = getattr(resp, "text", None) or ""
                parsed = _extraer_json_de_texto(txt)
                if parsed is not None:
                    fuentes = _extraer_fuentes_grounding(resp)
                    etiqueta_modelo = f"{modelo} ({thinking_level.lower()})" if thinking_level else modelo
                    return {
                        "ok": True,
                        "modelo": f"{etiqueta_modelo}{'+search' if con_search else ''}",
                        "ventas": parsed.get("ventas") if isinstance(parsed.get("ventas"), list) else [],
                        "compras": parsed.get("compras") if isinstance(parsed.get("compras"), list) else [],
                        "watchlist": parsed.get("watchlist") if isinstance(parsed.get("watchlist"), list) else [],
                        "resumen_dia": str(parsed.get("resumen_dia") or "").strip(),
                        "fuentes_web": fuentes,
                    }
                ultimo_error = f"{modelo}: JSON no parseable"
            except Exception as exc:
                ultimo_error = f"{modelo} ({thinking_level or 'std'}, search={con_search}): {str(exc)[:160]}"
                continue

    return {
        "ok": False,
        "modelo": "fallback_reglas",
        "ventas": [],
        "compras": [],
        "watchlist": [],
        "resumen_dia": f"Gemini no disponible en este turno ({ultimo_error}); mantenida disciplina estricta de reglas matemáticas.",
        "fuentes_web": [],
    }


# ═══════════════════════════════════════════════════════════════════════════
# 7. VALIDADOR FINAL DE COMPRA/VENTA CONTRA BARANDILLAS INVIOLABLES
# ═══════════════════════════════════════════════════════════════════════════

def validar_compra_propuesta(
    prop: dict[str, Any],
    por_ticker: dict[str, dict[str, Any]],
    liquidez_disponible: float,
    patrimonio_total: float,
    num_posiciones_abiertas: int,
    tickers_abiertos: set[str],
    sectores_abiertos: dict[str, int],
    bloqueados_61d: dict[str, str],
    broker_profile: str,
    amplitud_bme: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    """
    Valida y ajusta una compra propuesta por Gemini contra TODAS las reglas duras.
    Retorna `(orden_validada, motivo_rechazo)`.
    """
    tk = str(prop.get("ticker") or "").strip().upper()
    if tk not in por_ticker:
        return None, f"Ticker {tk} no encontrado en escaneo BME."
    if tk in tickers_abiertos:
        return None, f"{tk} ya está en cartera."
    if cfg.get("regla_61_dias", True) and tk in bloqueados_61d:
        return None, f"{tk} bloqueado por regla fiscal 61 días hasta {bloqueados_61d[tk]}."

    max_base = int(cfg.get("max_posiciones_base", 3))
    max_total = int(cfg.get("max_posiciones_total", 4))
    if num_posiciones_abiertas >= max_total:
        return None, f"Cartera llena ({num_posiciones_abiertas}/{max_total} posiciones)."

    es_cuarta = num_posiciones_abiertas >= max_base
    confianza = float(prop.get("confianza") or 0.0)
    mkt = por_ticker[tk]

    if es_cuarta:
        min_conf_4 = float(cfg.get("confianza_min_cuarta", 82))
        min_sc_4 = float(cfg.get("score_min_cuarta", 72.0))
        suben = int(amplitud_bme.get("suben") or 0)
        bajan = int(amplitud_bme.get("bajan") or 0)
        if confianza < min_conf_4 or float(mkt.get("score_combinado") or 0.0) < min_sc_4:
            return None, f"4º bloque táctico reservado (confianza {confianza:.0f} < {min_conf_4:.0f} o score < {min_sc_4:.0f})."
        if bajan > (suben * 1.5) and (suben + bajan) > 20:
            return None, "4º bloque táctico bloqueado por amplitud de mercado bajista."
    else:
        min_conf = float(cfg.get("confianza_min_compra", 68))
        if confianza < min_conf:
            return None, f"Confianza insuficiente ({confianza:.0f} < {min_conf:.0f})."

    # Diversificación sectorial
    sec = mkt.get("sector") or "Otros"
    if sectores_abiertos.get(sec, 0) >= (2 if es_cuarta else 1):
        return None, f"Sector '{sec}' ya cubierto en cartera."

    precio = float(mkt["precio"])
    if precio < float(cfg.get("precio_min_accion", 0.25)):
        return None, f"Precio {precio:.4f} € por debajo del mínimo anti-chicharro."
    if abs(float(mkt.get("variacion_dia") or 0.0)) >= float(cfg.get("var_corrupta_max_pct", 20.0)):
        return None, f"{tk} bloqueado por escudo anti-tick anómalo ({mkt.get('variacion_dia'):+.2f}%)."
    bloq_res, msg_res = _tiene_resultados_inminentes(
        mkt.get("eventos_proximos"),
        dias_bloqueo=int(cfg.get("dias_bloqueo_resultados", 2)),
    )
    if bloq_res:
        return None, f"{tk} bloqueado por freno pre-resultados: {msg_res}"

    # Bloque dinámico proporcional (25 % del patrimonio actual), topeado por liquidez disponible
    bloque_objetivo = patrimonio_total * float(cfg.get("bloque_pct", 0.25))
    presupuesto = min(bloque_objetivo, liquidez_disponible)
    if presupuesto < float(cfg.get("importe_min_operacion", 150.0)):
        return None, f"Liquidez insuficiente para bloque mínimo ({presupuesto:.2f} €)."

    # Calcular acciones enteras asegurando que importe_bruto + comision + tobin <= presupuesto
    acciones = math.floor(presupuesto / precio)
    while acciones > 0:
        bruto = round(acciones * precio, 2)
        costes = calcular_coste_operacion("COMPRA", bruto, market_cap=mkt.get("market_cap"), broker_profile=broker_profile)
        if (bruto + costes["coste_total"]) <= (liquidez_disponible + 0.01):
            break
        acciones -= 1

    if acciones < 1:
        return None, f"Precio unitario ({precio:.2f} €) excede presupuesto del bloque ({presupuesto:.2f} €)."

    importe_bruto = round(acciones * precio, 2)
    if importe_bruto < float(cfg.get("importe_min_operacion", 150.0)):
        return None, f"Importe efectivo ({importe_bruto:.2f} €) inferior al mínimo operativo."

    costes = calcular_coste_operacion("COMPRA", importe_bruto, market_cap=mkt.get("market_cap"), broker_profile=broker_profile)

    # Barandillas de Stop-Loss [-7,5 %, -3,0 %] y Objetivo [>= +3,0 % y > costes]
    atr_pct = float((mkt.get("tecnico") or {}).get("atr_pct") or 2.4)
    stop_min_abs = precio * (1.0 + float(cfg.get("stop_max_pct", -7.5)) / 100.0)
    stop_max_abs = precio * (1.0 + float(cfg.get("stop_min_pct", -3.0)) / 100.0)
    stop_default = precio * (1.0 - max(0.032, min(0.065, (atr_pct / 100.0) * 1.8)))

    raw_stop = prop.get("stop_loss")
    try:
        stop_val = float(raw_stop) if raw_stop is not None else stop_default
    except (TypeError, ValueError):
        stop_val = stop_default
    stop_val = round(max(stop_min_abs, min(stop_max_abs, stop_val)), 4)

    obj_min_abs = precio * (1.0 + float(cfg.get("objetivo_min_pct", 3.0)) / 100.0)
    obj_default = precio * (1.0 + max(0.055, min(0.11, (atr_pct / 100.0) * 3.0)))
    raw_obj = prop.get("objetivo")
    try:
        obj_val = float(raw_obj) if raw_obj is not None else obj_default
    except (TypeError, ValueError):
        obj_val = obj_default
    obj_val = round(max(obj_min_abs, obj_val), 4)

    return (
        {
            "ticker": tk,
            "empresa_nombre": mkt["nombre"],
            "sector": sec,
            "acciones": float(acciones),
            "precio": precio,
            "importe_bruto": importe_bruto,
            "comision_broker": costes["comision_broker"],
            "tasa_tobin": costes["tasa_tobin"],
            "coste_total_tx": costes["coste_total"],
            "stop_loss": stop_val,
            "objetivo": obj_val,
            "confianza": round(confianza, 1),
            "tesis": str(prop.get("tesis") or "Entrada seleccionada por calidad, momentum y control de riesgo.").strip(),
            "es_cuarta_posicion": es_cuarta,
            "indicadores_snapshot": {
                "score_calidad": mkt.get("score_calidad"),
                "score_oportunidad": mkt.get("score_oportunidad"),
                "score_combinado": mkt.get("score_combinado"),
                "senal_5d": mkt.get("senal_5d"),
                "senal_20d": mkt.get("senal_20d"),
                "per": mkt.get("per"),
                "roe_pct": mkt.get("roe_pct"),
                "dividendo_pct": mkt.get("dividendo_pct"),
                "market_cap": mkt.get("market_cap"),
                "variacion_dia": mkt.get("variacion_dia"),
                "tecnico": mkt.get("tecnico"),
                "sentimiento": mkt.get("sentimiento_resumen"),
                "eventos_proximos": mkt.get("eventos_proximos"),
            },
        },
        "",
    )


def validar_venta_discrecional(
    prop: dict[str, Any],
    plan: dict[str, Any],
    mkt: dict[str, Any],
    broker_profile: str,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any] | None, str]:
    """
    Valida una venta propuesta por Gemini:
      - Si es por `OBJETIVO_BENEFICIO`, exige beneficio neto real >= `beneficio_neto_min_eur` (0,50 €).
      - Si es por `DETERIORO_TESIS`, se permite para cortar riesgo ante noticia grave o empeoramiento.
    """
    motivo = str(prop.get("motivo") or "OBJETIVO_BENEFICIO").strip().upper()
    pnl = calcular_pnl_neto_posicion(
        acciones=plan["acciones"],
        precio_entrada=plan["precio_entrada"],
        comision_entrada=plan.get("comision_entrada", 0.0),
        tasa_tobin_entrada=plan.get("tasa_tobin_entrada", 0.0),
        precio_actual=mkt["precio"],
        broker_profile=broker_profile,
    )
    neto_min = float(cfg.get("beneficio_neto_min_eur", 0.50))
    if motivo == "OBJETIVO_BENEFICIO" and pnl["pnl_neto_eur"] < neto_min:
        return (
            None,
            f"Venta de {plan['ticker']} bloqueada por regla de beneficio neto "
            f"(neto {pnl['pnl_neto_eur']:+.2f} € < mínimo +{neto_min:.2f} € tras costes).",
        )
    if motivo == "ROTACION_ESTANCADA" and pnl["pnl_neto_eur"] < -5.0:
        return (
            None,
            f"Rotación estancada de {plan['ticker']} bloqueada (pérdida {pnl['pnl_neto_eur']:+.2f} €; usar STOP_LOSS o DETERIORO_TESIS si corresponde).",
        )
    return (
        {
            "plan": plan,
            "mkt": mkt,
            "pnl": pnl,
            "motivo_tecnico": motivo,
            "tesis": str(prop.get("tesis") or f"Cierre {motivo} decidido por Gemini.").strip(),
        },
        "",
    )
