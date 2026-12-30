"""
scripts/run_daily_robot.py — Orquestador diario (09:45 y 16:50 L–V) del Robot Híbrido StockLab.

Uso:
  # Prueba completa en seco (escanea 116 BME + Gemini en vivo, NO modifica Supabase ni manda email)
  python scripts/run_daily_robot.py --turno TARDE --dry-run --force --preview-html scratch_robot_preview.html

  # Prueba en seco enviando 1 correo de prueba real a rubenda340@gmail.com
  python scripts/run_daily_robot.py --turno TARDE --dry-run --force --send-email

  # Ejecución real programada (GitHub Actions)
  python scripts/run_daily_robot.py --turno MANANA
  python scripts/run_daily_robot.py --turno TARDE --send-email
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Silenciar avisos benignos de st.cache_data al correr headless en CLI / GitHub Actions
logging.getLogger("streamlit").setLevel(logging.ERROR)
logging.getLogger("streamlit.runtime.caching.cache_data_api").setLevel(logging.ERROR)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
load_dotenv()

from services.robot_email import (  # noqa: E402
    enviar_informe_diario,
    render_informe_diario_html,
    render_informe_diario_texto,
)
from services.robot_engine import (  # noqa: E402
    DEFAULT_ROBOT_CONFIG,
    SupabaseAdminClient,
    ahora_madrid,
    calcular_coste_operacion,
    calcular_pnl_neto_posicion,
    consultar_cerebro_gemini,
    detectar_dividendos_pendientes,
    enriquecer_con_noticias,
    es_dia_habil_bme,
    es_media_sesion_bme,
    escanear_universo_bme,
    evaluar_niveles_automaticos,
    evaluar_watchlist_robot,
    obtener_tickers_bloqueados_61d,
    preseleccionar_candidatas,
    reconstruir_estado_cartera_desde_ledger,
    validar_compra_propuesta,
    validar_venta_discrecional,
)

DEFAULT_ROBOT_EMAIL = "robot.stocklab@stock-lab.app"
DEFAULT_REPORT_EMAIL = "rubenda340@gmail.com"


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _resolver_robot_user_id(sb: SupabaseAdminClient) -> str:
    uid = _env("ROBOT_USER_ID")
    if uid:
        return uid
    rows = sb.get("profiles", {"email": f"eq.{DEFAULT_ROBOT_EMAIL}", "select": "id,email,sin_anuncios", "limit": 1})
    if rows:
        return str(rows[0]["id"])
    raise RuntimeError(
        "No se encontró ROBOT_USER_ID ni el perfil robot.stocklab@stock-lab.app. "
        "Ejecuta primero `python scripts/setup_robot_account.py`."
    )


def _verificar_ventana_horaria(turno: str, ahora: dt.datetime) -> tuple[bool, str]:
    """
    Evita ejecuciones fuera de horario de mercado Madrid:
      - MANANA: válido entre 09:15 y 11:30 Madrid.
      - TARDE:  válido entre 16:25 y 18:30 Madrid (y desde 13:15 en medias sesiones BME 24/31 dic).
    """
    hm = (ahora.hour, ahora.minute)
    if turno == "MANANA":
        if not ((9, 15) <= hm <= (11, 30)):
            return False, f"Fuera de ventana MANANA ({ahora.strftime('%H:%M')} Madrid; ventana 09:15–11:30)."
    elif turno == "TARDE":
        inicio_tarde = (13, 15) if es_media_sesion_bme(ahora.date()) else (16, 25)
        if not (inicio_tarde <= hm <= (18, 30)):
            ini_s = f"{inicio_tarde[0]:02d}:{inicio_tarde[1]:02d}"
            return False, f"Fuera de ventana TARDE ({ahora.strftime('%H:%M')} Madrid; ventana {ini_s}–18:30)."
    return True, "OK"


def _cargar_temporada(sb: SupabaseAdminClient, temporada_id: str, robot_uid: str) -> tuple[dict[str, Any], bool]:
    """Devuelve `(temporada_dict, tablas_robot_existen)`."""
    if not sb.table_exists("robot_temporadas"):
        return (
            {
                "id": temporada_id,
                "version_robot": "v1.0",
                "estado": "PREPARACION",
                "robot_user_id": robot_uid,
                "tipo_cartera": "SIMULADA",
                "broker_profile": "XTB",
                "capital_inicial": 2000.0,
                "ibex_inicial": None,
                "fecha_inicio": ahora_madrid().date().isoformat(),
                "config_json": dict(DEFAULT_ROBOT_CONFIG),
            },
            False,
        )
    rows = sb.get("robot_temporadas", {"id": f"eq.{temporada_id}", "limit": 1})
    if rows:
        t = dict(rows[0])
        cfg = dict(DEFAULT_ROBOT_CONFIG)
        if isinstance(t.get("config_json"), dict):
            cfg.update(t["config_json"])
        t["config_json"] = cfg
        return t, True
    return (
        {
            "id": temporada_id,
            "version_robot": "v1.0",
            "estado": "PREPARACION",
            "robot_user_id": robot_uid,
            "tipo_cartera": "SIMULADA",
            "broker_profile": "XTB",
            "capital_inicial": 2000.0,
            "ibex_inicial": None,
            "fecha_inicio": ahora_madrid().date().isoformat(),
            "config_json": dict(DEFAULT_ROBOT_CONFIG),
        },
        True,
    )


def _ejecutar_venta(
    sb: SupabaseAdminClient,
    tablas_ok: bool,
    dry_run: bool,
    temporada: dict[str, Any],
    robot_uid: str,
    turno: str,
    hoy_iso: str,
    venta: dict[str, Any],
    ibex_nivel: float | None,
    fuentes_web: list[dict[str, str]],
) -> dict[str, Any]:
    plan = venta["plan"]
    mkt = venta["mkt"]
    pnl = venta["pnl"]
    tk = str(plan["ticker"]).upper()
    nom = str(plan.get("empresa_nombre") or mkt.get("nombre") or tk)
    acc = float(plan["acciones"])
    precio = float(mkt["precio"])
    imp_bruto = round(acc * precio, 2)
    broker = str(temporada.get("broker_profile") or "XTB")
    costes_v = calcular_coste_operacion("VENTA", imp_bruto, market_cap=None, broker_profile=broker)
    motivo = str(venta.get("motivo_tecnico") or "VENTA")
    tesis = str(venta.get("tesis") or "")
    try:
        dias_mant = (dt.date.fromisoformat(hoy_iso) - dt.date.fromisoformat(str(plan["fecha_entrada"])[:10])).days
    except Exception:
        dias_mant = 0

    op_registro = {
        "temporada_id": temporada["id"],
        "robot_user_id": robot_uid,
        "fecha": hoy_iso,
        "turno": turno,
        "ticker": tk,
        "empresa_nombre": nom,
        "sector": plan.get("sector") or mkt.get("sector"),
        "accion": "VENTA",
        "acciones": acc,
        "precio": precio,
        "importe_bruto": imp_bruto,
        "comision_broker": costes_v["comision_broker"],
        "tasa_tobin": 0.0,
        "coste_total_tx": costes_v["coste_total"],
        "stop_fijado": plan.get("stop_actual"),
        "objetivo_fijado": plan.get("objetivo_actual"),
        "pnl_bruto_eur": pnl["pnl_bruto_eur"],
        "pnl_neto_eur": pnl["pnl_neto_eur"],
        "pnl_neto_pct": pnl["pnl_neto_pct"],
        "dias_mantenida": max(0, dias_mant),
        "motivo_tecnico": motivo,
        "tesis_gemini": tesis,
        "fuentes_web_json": fuentes_web,
        "indicadores_entrada_json": plan.get("indicadores_entrada_json") or {},
        "indicadores_salida_json": {
            "precio": precio,
            "variacion_dia": mkt.get("variacion_dia"),
            "score_calidad": mkt.get("score_calidad"),
            "score_oportunidad": mkt.get("score_oportunidad"),
            "tecnico": mkt.get("tecnico"),
            "sentimiento": mkt.get("sentimiento_resumen"),
        },
        "ibex_nivel": ibex_nivel,
        "dry_run": dry_run,
    }

    if not dry_run:
        # 1. Escribir venta en `public.cartera` (visible en Mi Cartera de StockLab)
        sb.insert(
            "cartera",
            {
                "user_id": robot_uid,
                "tipo_cartera": temporada.get("tipo_cartera", "SIMULADA"),
                "ticker": tk,
                "empresa_nombre": nom,
                "tipo": "VENTA",
                "cantidad": acc,
                "precio_unitario": precio,
                "importe_total": imp_bruto,
                "comision": costes_v["coste_total"],
                "fecha": hoy_iso,
                "notas": f"[ROBOT {temporada['id']} | {motivo}] Neto {pnl['pnl_neto_eur']:+.2f}€ ({pnl['pnl_neto_pct']:+.2f}%). {tesis[:280]}",
            },
        )
        # 2. Marcar plan cerrado + guardar Caja Negra
        if tablas_ok:
            if plan.get("id"):
                sb.patch("robot_posiciones_plan", {"id": f"eq.{plan['id']}"}, {"estado": "CERRADA", "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()})
            sb.insert("robot_operaciones_log", op_registro)

    return op_registro


def _ejecutar_compra(
    sb: SupabaseAdminClient,
    tablas_ok: bool,
    dry_run: bool,
    temporada: dict[str, Any],
    robot_uid: str,
    turno: str,
    hoy_iso: str,
    orden: dict[str, Any],
    ibex_nivel: float | None,
    fuentes_web: list[dict[str, str]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    tk = orden["ticker"]
    nom = orden["empresa_nombre"]
    acc = float(orden["acciones"])
    precio = float(orden["precio"])
    imp_bruto = float(orden["importe_bruto"])
    coste_tx = float(orden["coste_total_tx"])

    plan_nuevo = {
        "temporada_id": temporada["id"],
        "robot_user_id": robot_uid,
        "ticker": tk,
        "empresa_nombre": nom,
        "sector": orden["sector"],
        "fecha_entrada": hoy_iso,
        "precio_entrada": precio,
        "acciones": acc,
        "coste_total_con_comision": round(imp_bruto + coste_tx, 2),
        "comision_entrada": orden["comision_broker"],
        "tasa_tobin_entrada": orden["tasa_tobin"],
        "stop_inicial": orden["stop_loss"],
        "stop_actual": orden["stop_loss"],
        "objetivo_actual": orden["objetivo"],
        "max_precio_visto": precio,
        "trailing_activo": False,
        "confianza_entrada": orden["confianza"],
        "tesis_entrada": orden["tesis"],
        "indicadores_entrada_json": orden["indicadores_snapshot"],
        "estado": "ABIERTA",
    }

    op_registro = {
        "temporada_id": temporada["id"],
        "robot_user_id": robot_uid,
        "fecha": hoy_iso,
        "turno": turno,
        "ticker": tk,
        "empresa_nombre": nom,
        "sector": orden["sector"],
        "accion": "COMPRA",
        "acciones": acc,
        "precio": precio,
        "importe_bruto": imp_bruto,
        "comision_broker": orden["comision_broker"],
        "tasa_tobin": orden["tasa_tobin"],
        "coste_total_tx": coste_tx,
        "stop_fijado": orden["stop_loss"],
        "objetivo_fijado": orden["objetivo"],
        "motivo_tecnico": "COMPRA_CUARTA_TACTICA" if orden.get("es_cuarta_posicion") else "COMPRA_BASE",
        "tesis_gemini": orden["tesis"],
        "fuentes_web_json": fuentes_web,
        "indicadores_entrada_json": orden["indicadores_snapshot"],
        "indicadores_salida_json": {},
        "ibex_nivel": ibex_nivel,
        "dry_run": dry_run,
    }

    if not dry_run:
        # 1. Escribir compra en `public.cartera`
        sb.insert(
            "cartera",
            {
                "user_id": robot_uid,
                "tipo_cartera": temporada.get("tipo_cartera", "SIMULADA"),
                "ticker": tk,
                "empresa_nombre": nom,
                "tipo": "COMPRA",
                "cantidad": acc,
                "precio_unitario": precio,
                "importe_total": imp_bruto,
                "comision": coste_tx,
                "fecha": hoy_iso,
                "notas": (
                    f"[ROBOT {temporada['id']} | Conf {orden['confianza']:.0f}%] "
                    f"Stop {orden['stop_loss']:.3f}€ | Obj {orden['objetivo']:.3f}€ "
                    f"(Tobin {orden['tasa_tobin']:.2f}€). {orden['tesis'][:240]}"
                ),
            },
        )
        # 2. Guardar plan activo + Caja Negra + retirar de Watchlist si estaba en vigilancia
        if tablas_ok:
            res_p = sb.insert("robot_posiciones_plan", plan_nuevo)
            if res_p and isinstance(res_p[0], dict) and res_p[0].get("id"):
                plan_nuevo["id"] = res_p[0]["id"]
            sb.insert("robot_operaciones_log", op_registro)
        try:
            sb.delete("watchlist", {"user_id": f"eq.{robot_uid}", "ticker": f"eq.{tk}"})
        except Exception:
            pass

    return op_registro, plan_nuevo


def _actualizar_watchlist_robot(
    sb: SupabaseAdminClient,
    robot_uid: str,
    dry_run: bool,
    hoy_iso: str,
    sugerencias: list[dict[str, Any]],
    por_ticker: dict[str, dict[str, Any]],
    tickers_abiertos: set[str],
) -> list[dict[str, Any]]:
    """Sincroniza hasta 5 objetivos tácticos en `public.watchlist` del robot."""
    limpias: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for w in sugerencias or []:
        tk = str(w.get("ticker") or "").strip().upper()
        if not tk or tk in vistos or tk in tickers_abiertos or tk not in por_ticker:
            continue
        vistos.add(tk)
        p_act = float(por_ticker[tk]["precio"])
        try:
            po = float(w.get("precio_objetivo") or 0.0)
        except (TypeError, ValueError):
            po = 0.0
        if po <= 0:
            po = round(p_act * 0.96, 3)
        tipo_obj = str(w.get("tipo_objetivo") or "COMPRA_EN_CAIDA").upper()
        if tipo_obj not in ("COMPRA_EN_CAIDA", "COMPRA_EN_RUPTURA"):
            tipo_obj = "COMPRA_EN_CAIDA"
        item = {
            "ticker": tk,
            "precio_adicion": p_act,
            "precio_objetivo": round(po, 4),
            "tipo_objetivo": tipo_obj,
            "motivo": str(w.get("motivo") or "Candidata en seguimiento por el Robot IA.")[:260],
        }
        limpias.append(item)
        if not dry_run:
            sb.insert(
                "watchlist",
                {
                    "user_id": robot_uid,
                    "ticker": tk,
                    "fecha_adicion": hoy_iso,
                    "precio_adicion": p_act,
                    "precio_objetivo": round(po, 4),
                    "tipo_objetivo": tipo_obj,
                    "motivo": f"[ROBOT] {item['motivo']}",
                },
                upsert=True,
            )
        if len(limpias) >= 5:
            break
    return limpias


def main() -> int:
    parser = argparse.ArgumentParser(description="Robot Híbrido Diario de Simulación y Auditoría StockLab.")
    parser.add_argument("--turno", choices=["MANANA", "TARDE", "MANUAL"], default="TARDE", help="Turno de ejecución")
    parser.add_argument("--temporada", default="T1", help="ID de temporada (default: T1)")
    parser.add_argument("--dry-run", action="store_true", help="Ejecuta análisis y Gemini sin escribir en Supabase")
    parser.add_argument("--force", action="store_true", help="Ignora calendario BME y ventana horaria Madrid")
    parser.add_argument("--no-search", action="store_true", help="Desactivar Google Search grounding en Gemini")
    parser.add_argument("--send-email", action="store_true", help="Enviar informe diario por correo a ROBOT_REPORT_EMAIL")
    parser.add_argument("--preview-html", default="", help="Ruta opcional para guardar vista previa HTML del correo")
    args = parser.parse_args()

    ahora = ahora_madrid()
    hoy_iso = ahora.date().isoformat()
    turno = args.turno

    print(f"[ROBOT] Inicio {hoy_iso} {ahora.strftime('%H:%M %Z')} | turno={turno} | dry_run={args.dry_run} | force={args.force}")

    if not args.force:
        if not es_dia_habil_bme(ahora.date()):
            print(f"[SKIP] {hoy_iso} es fin de semana o festivo oficial BME.")
            return 0
        ok_win, msg_win = _verificar_ventana_horaria(turno, ahora)
        if not ok_win:
            print(f"[SKIP] {msg_win}")
            return 0

    sb = SupabaseAdminClient()
    robot_uid = _resolver_robot_user_id(sb)
    temporada, tablas_ok = _cargar_temporada(sb, args.temporada, robot_uid)
    cfg = temporada["config_json"]
    broker_profile = str(temporada.get("broker_profile") or "XTB")
    tipo_cartera = str(temporada.get("tipo_cartera") or "SIMULADA")
    capital_inicial = float(temporada.get("capital_inicial") or 2000.0)

    if not args.dry_run and not tablas_ok:
        print("[ERROR] Las tablas `robot_*` aún no existen en Supabase. Ejecuta `supabase/migration_robot_diario.sql` primero.")
        return 1

    # Kill-switch seguro: si la temporada está en PREPARACION o CERRADA, no operar en automático
    if not args.dry_run and not args.force and str(temporada.get("estado") or "").upper() != "ACTIVA":
        print(f"[SKIP] Temporada {temporada['id']} en estado '{temporada.get('estado')}'. Ponla en 'ACTIVA' para operar.")
        return 0

    # Evitar doble ejecución real del mismo turno en el mismo día (protección ante doble cron CET/CEST)
    if not args.dry_run and not args.force and tablas_ok:
        prev_run = sb.get(
            "robot_diario",
            {"temporada_id": f"eq.{temporada['id']}", "fecha": f"eq.{hoy_iso}", "turno": f"eq.{turno}", "dry_run": "eq.false", "limit": 1},
        )
        if prev_run:
            print(f"[SKIP] El turno {turno} de {hoy_iso} ya se ejecutó correctamente.")
            return 0

    # 1. Leer estado actual de cartera, planes abiertos e historial del robot
    ops_cartera = sb.get("cartera", {"user_id": f"eq.{robot_uid}", "tipo_cartera": f"eq.{tipo_cartera}", "select": "*"})
    if not ops_cartera and args.dry_run:
        # En dry-run previo al seed inicial, simular capital base de 2.000 € limpio
        ops_cartera = [{"id": 1, "tipo": "INGRESO_EFECTIVO", "importe_total": capital_inicial, "comision": 0.0, "fecha": hoy_iso}]
    ledger = reconstruir_estado_cartera_desde_ledger(ops_cartera)

    planes_abiertos: list[dict[str, Any]] = []
    ops_log_hist: list[dict[str, Any]] = []
    acciones_manana_hoy: list[dict[str, Any]] = []
    watchlist_rows_db: list[dict[str, Any]] = []
    try:
        watchlist_rows_db = sb.get("watchlist", {"user_id": f"eq.{robot_uid}", "select": "*"})
    except Exception:
        watchlist_rows_db = []

    if tablas_ok:
        planes_abiertos = sb.get(
            "robot_posiciones_plan",
            {"temporada_id": f"eq.{temporada['id']}", "estado": "eq.ABIERTA", "select": "*"},
        )
        ops_log_hist = sb.get(
            "robot_operaciones_log",
            {"temporada_id": f"eq.{temporada['id']}", "dry_run": "eq.false", "order": "fecha.desc,id.desc", "limit": 60},
        )
        if turno == "TARDE":
            acciones_manana_hoy = [
                o for o in ops_log_hist if str(o.get("fecha") or "")[:10] == hoy_iso and o.get("turno") == "MANANA"
            ]

    # 1b. Detectar y abonar automáticamente dividendos reales (netos tras 19 % IRPF) de posiciones abiertas
    dividendos_cobrados: list[dict[str, Any]] = []
    if planes_abiertos:
        ret_irpf = float(cfg.get("retencion_dividendo_es", 0.19))
        dividendos_cobrados = detectar_dividendos_pendientes(
            planes_abiertos=planes_abiertos,
            ops_cartera=ops_cartera,
            hoy=ahora.date(),
            retencion_irpf=ret_irpf,
        )
        for dv in dividendos_cobrados:
            ledger["liquidez"] = round(float(ledger["liquidez"]) + float(dv["importe_neto"]), 2)
            if not args.dry_run:
                sb.insert(
                    "cartera",
                    {
                        "user_id": robot_uid,
                        "tipo_cartera": tipo_cartera,
                        "ticker": dv["ticker"],
                        "empresa_nombre": dv["empresa_nombre"],
                        "tipo": "DIVIDENDO",
                        "cantidad": dv["acciones"],
                        "precio_unitario": dv["dividendo_por_accion"],
                        "importe_total": dv["importe_bruto"],
                        "comision": dv["retencion_irpf"],
                        "fecha": dv["fecha"],
                        "notas": (
                            f"[ROBOT {temporada['id']} | DIVIDENDO] {int(round(dv['acciones']))} acc × "
                            f"{dv['dividendo_por_accion']:.4f}€ = {dv['importe_bruto']:.2f}€ bruto "
                            f"(-{dv['retencion_irpf']:.2f}€ IRPF 19% -> +{dv['importe_neto']:.2f}€ netos)."
                        ),
                    },
                )

    # 2. Escanear BME: en MANANA solo posiciones abiertas (si las hay) + IBEX; en TARDE/MANUAL las 116 empresas completas
    tickers_abiertos_init = [str(p["ticker"]).upper() for p in planes_abiertos]
    if turno == "MANANA":
        scan = escanear_universo_bme(solo_tickers=tickers_abiertos_init, incluir_fundamentales=False)
    else:
        scan = escanear_universo_bme(solo_tickers=None, incluir_fundamentales=True)

    por_ticker = scan["por_ticker"]
    anomalias = list(scan["anomalias"])
    ibex_nivel = scan.get("ibex_nivel")

    # Si es la primera ejecución real sin ibex_inicial fijado, registrarlo como benchmark base
    ibex_inicial = temporada.get("ibex_inicial")
    if ibex_inicial is None and ibex_nivel:
        ibex_inicial = ibex_nivel
        if not args.dry_run and tablas_ok:
            sb.patch("robot_temporadas", {"id": f"eq.{temporada['id']}"}, {"ibex_inicial": ibex_nivel, "estado": "ACTIVA"})

    # Auditoría contable: verificar coherencia entre `cartera` y `robot_posiciones_plan`
    tks_ledger = {p["ticker"] for p in ledger["posiciones"]}
    tks_planes = {str(p["ticker"]).upper() for p in planes_abiertos}
    if tks_ledger != tks_planes and not (args.dry_run and not tablas_ok):
        anomalias.append(
            {
                "tipo": "descuadre_ledger_vs_plan",
                "detalle": f"Ledger cartera={sorted(tks_ledger)} difiere de robot_posiciones_plan={sorted(tks_planes)}.",
            }
        )

    # 3. Capa 1: Evaluar stops, trailing stops y alertas sobre posiciones abiertas
    eval_auto = evaluar_niveles_automaticos(planes_abiertos, por_ticker, broker_profile, cfg)
    if eval_auto.get("anomalias_stop"):
        anomalias.extend(eval_auto["anomalias_stop"])
    acciones_turno: list[dict[str, Any]] = []
    liquidez = float(ledger["liquidez"])
    planes_vigentes = {str(p["ticker"]).upper(): dict(p) for p in planes_abiertos}

    # Actualizar trailing / max_precio_visto
    for upd in eval_auto["actualizaciones_plan"]:
        tk_u = upd["ticker"]
        if tk_u in planes_vigentes:
            planes_vigentes[tk_u]["max_precio_visto"] = upd["max_precio_visto"]
            planes_vigentes[tk_u]["stop_actual"] = upd["stop_actual"]
            planes_vigentes[tk_u]["trailing_activo"] = upd["trailing_activo"]
        if not args.dry_run and tablas_ok and upd.get("id"):
            sb.patch(
                "robot_posiciones_plan",
                {"id": f"eq.{upd['id']}"},
                {
                    "max_precio_visto": upd["max_precio_visto"],
                    "stop_actual": upd["stop_actual"],
                    "trailing_activo": upd["trailing_activo"],
                    "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                },
            )

    # Ejecutar ventas obligatorias por Stop-Loss / Trailing Stop
    for v_ob in eval_auto["ventas_obligatorias"]:
        op_v = _ejecutar_venta(
            sb, tablas_ok, args.dry_run, temporada, robot_uid, turno, hoy_iso, v_ob, ibex_nivel, fuentes_web=[]
        )
        acciones_turno.append(op_v)
        liquidez = round(liquidez + op_v["importe_bruto"] - op_v["coste_total_tx"], 2)
        planes_vigentes.pop(op_v["ticker"], None)

    # 4. Capa 2: Cerebro Gemini + Google Search
    #    - En TARDE/MANUAL: siempre analiza cartera + top 7 candidatas BME.
    #    - En MANANA: solo consulta Gemini si hay alertas (objetivo alcanzado o volatilidad extrema).
    debe_llamar_gemini = (turno != "MANANA") or bool(eval_auto["alertas_para_gemini"])
    bloqueados_61d = obtener_tickers_bloqueados_61d(ops_log_hist, hoy=ahora.date())

    # Recalcular patrimonio actual
    valor_inv_pre = sum(
        float(p["acciones"]) * float((por_ticker.get(tk) or {}).get("precio") or p["precio_entrada"])
        for tk, p in planes_vigentes.items()
    )
    patrimonio_pre = round(liquidez + valor_inv_pre, 2)
    bloque_dinamico = round(patrimonio_pre * float(cfg.get("bloque_pct", 0.25)), 2)

    sectores_abiertos: dict[str, int] = {}
    for p in planes_vigentes.values():
        sec = str(p.get("sector") or "Otros")
        sectores_abiertos[sec] = sectores_abiertos.get(sec, 0) + 1

    candidatas: list[dict[str, Any]] = []
    watchlist_evaluada: list[dict[str, Any]] = []
    max_news = int(cfg.get("max_noticias_por_valor", 6))
    media_sesion = es_media_sesion_bme(ahora.date())

    if turno != "MANANA":
        es_cuarta = len(planes_vigentes) >= int(cfg.get("max_posiciones_base", 3))
        watchlist_evaluada = evaluar_watchlist_robot(
            watchlist_rows=watchlist_rows_db,
            por_ticker=por_ticker,
            tickers_abiertos=set(planes_vigentes.keys()),
            bloqueados_61d=bloqueados_61d,
        )
        candidatas = preseleccionar_candidatas(
            activos=scan["activos"],
            tickers_abiertos=set(planes_vigentes.keys()),
            sectores_abiertos=sectores_abiertos,
            bloqueados_61d=bloqueados_61d,
            bloque_eur=min(bloque_dinamico, liquidez),
            es_cuarta_posicion=es_cuarta,
            cfg=cfg,
            watchlist_evaluada=watchlist_evaluada,
        )
        # Enriquecer con 6 titulares fechados recientes SOLO posiciones abiertas + candidatas
        foco = [por_ticker[tk] for tk in planes_vigentes if tk in por_ticker] + candidatas
        enriquecer_con_noticias(foco, max_items=max_news)
    elif eval_auto["alertas_para_gemini"]:
        foco_m = [por_ticker[a["ticker"]] for a in eval_auto["alertas_para_gemini"] if a["ticker"] in por_ticker]
        enriquecer_con_noticias(foco_m, max_items=max_news)

    res_gemini: dict[str, Any] = {
        "ok": True,
        "modelo": "solo_reglas_manana",
        "ventas": [],
        "compras": [],
        "watchlist": [],
        "resumen_dia": (
            f"Pasada de mañana ({ahora.strftime('%H:%M')}): vigiladas {len(planes_abiertos)} posiciones; "
            f"{len(acciones_turno)} venta(s) automática(s) por stop/trailing."
        ),
        "fuentes_web": [],
    }
    watchlist_actualizada: list[dict[str, Any]] = []

    if debe_llamar_gemini:
        dias_estanc = int(cfg.get("dias_time_stop_estancada", 28))
        pos_para_prompt = []
        for tk, p in planes_vigentes.items():
            mkt = por_ticker.get(tk) or {}
            p_act = float(mkt.get("precio") or p["precio_entrada"])
            pnl_i = calcular_pnl_neto_posicion(
                p["acciones"], p["precio_entrada"], p.get("comision_entrada", 0.0), p.get("tasa_tobin_entrada", 0.0), p_act, broker_profile
            )
            try:
                dias_cart = max(0, (ahora.date() - dt.date.fromisoformat(str(p.get("fecha_entrada") or hoy_iso)[:10])).days)
            except Exception:
                dias_cart = 0
            estancada = (dias_cart >= dias_estanc) and (-1.5 <= pnl_i["pnl_neto_pct"] <= 1.5)
            pos_para_prompt.append(
                {
                    "ticker": tk,
                    "nombre": p.get("empresa_nombre"),
                    "sector": p.get("sector"),
                    "fecha_entrada": p.get("fecha_entrada"),
                    "dias_en_cartera": dias_cart,
                    "estancada_time_stop": estancada,
                    "precio_entrada": p.get("precio_entrada"),
                    "precio_actual": p_act,
                    "variacion_dia_pct": mkt.get("variacion_dia"),
                    "pnl_neto_eur": pnl_i["pnl_neto_eur"],
                    "pnl_neto_pct": pnl_i["pnl_neto_pct"],
                    "stop_actual": p.get("stop_actual"),
                    "objetivo_actual": p.get("objetivo_actual"),
                    "trailing_activo": p.get("trailing_activo"),
                    "tesis_entrada": p.get("tesis_entrada"),
                    "eventos_proximos": mkt.get("eventos_proximos", []),
                    "noticias": mkt.get("noticias", []),
                }
            )

        memoria_ultimos_trades = [
            {
                "fecha": o.get("fecha"),
                "ticker": o.get("ticker"),
                "pnl_neto_eur": o.get("pnl_neto_eur"),
                "pnl_neto_pct": o.get("pnl_neto_pct"),
                "motivo": o.get("motivo_tecnico"),
            }
            for o in ops_log_hist
            if o.get("accion") == "VENTA"
        ][:8]

        contexto_prompt = {
            "fecha": hoy_iso,
            "hora_madrid": ahora.strftime("%H:%M"),
            "media_sesion_bme_cierre_14h": media_sesion,
            "broker": broker_profile,
            "mercado": {
                "ibex_nivel": ibex_nivel,
                "ibex_var_dia_pct": scan.get("ibex_var_dia"),
                "amplitud_bme": scan.get("amplitud"),
                "marea": scan.get("marea_mercado"),
            },
            "cartera": {
                "patrimonio_total_eur": patrimonio_pre,
                "liquidez_eur": liquidez,
                "bloque_dinamico_25pct_eur": bloque_dinamico,
                "posiciones_abiertas_count": len(planes_vigentes),
                "max_base": cfg["max_posiciones_base"],
                "max_total_con_colchon": cfg["max_posiciones_total"],
                "posiciones_abiertas": pos_para_prompt,
            },
            "watchlist_activa_del_robot": watchlist_evaluada,
            "dividendos_cobrados_hoy": dividendos_cobrados,
            "alertas_urgentes_abiertas": eval_auto["alertas_para_gemini"],
            "memoria_ultimas_ventas": memoria_ultimos_trades,
            "candidatas_preseleccionadas_bme": candidatas if turno != "MANANA" else [],
            "permite_comprar_en_este_turno": (turno != "MANANA") and (len(planes_vigentes) < int(cfg["max_posiciones_total"])),
        }

        res_gemini = consultar_cerebro_gemini(
            turno=turno,
            contexto_prompt=contexto_prompt,
            usar_google_search=not args.no_search,
        )

        # 5. Validar y ejecutar ventas discrecionales propuestas por Gemini
        for prop_v in res_gemini.get("ventas") or []:
            tk_v = str(prop_v.get("ticker") or "").strip().upper()
            if tk_v not in planes_vigentes or tk_v not in por_ticker:
                continue
            val_v, rech_v = validar_venta_discrecional(prop_v, planes_vigentes[tk_v], por_ticker[tk_v], broker_profile, cfg)
            if val_v is None:
                print(f"[GUARDRAIL] {rech_v}")
                continue
            op_v = _ejecutar_venta(
                sb, tablas_ok, args.dry_run, temporada, robot_uid, turno, hoy_iso, val_v, ibex_nivel, res_gemini.get("fuentes_web") or []
            )
            acciones_turno.append(op_v)
            liquidez = round(liquidez + op_v["importe_bruto"] - op_v["coste_total_tx"], 2)
            sec_old = str(planes_vigentes[tk_v].get("sector") or "Otros")
            sectores_abiertos[sec_old] = max(0, sectores_abiertos.get(sec_old, 1) - 1)
            planes_vigentes.pop(tk_v, None)

        # 6. Validar y ejecutar compras propuestas por Gemini (solo TARDE/MANUAL, máx. 1/día)
        compras_hechas_hoy = sum(
            1 for o in (acciones_manana_hoy + acciones_turno) if str(o.get("accion") or "").upper() == "COMPRA"
        )
        if turno != "MANANA" and compras_hechas_hoy < int(cfg.get("max_compras_dia", 1)):
            for prop_c in (res_gemini.get("compras") or [])[:1]:
                orden_ok, rech_c = validar_compra_propuesta(
                    prop=prop_c,
                    por_ticker=por_ticker,
                    liquidez_disponible=liquidez,
                    patrimonio_total=patrimonio_pre,
                    num_posiciones_abiertas=len(planes_vigentes),
                    tickers_abiertos=set(planes_vigentes.keys()),
                    sectores_abiertos=sectores_abiertos,
                    bloqueados_61d=bloqueados_61d,
                    broker_profile=broker_profile,
                    amplitud_bme=scan.get("amplitud") or {},
                    cfg=cfg,
                )
                if orden_ok is None:
                    print(f"[GUARDRAIL] Compra rechazada: {rech_c}")
                    continue
                op_c, plan_c = _ejecutar_compra(
                    sb, tablas_ok, args.dry_run, temporada, robot_uid, turno, hoy_iso, orden_ok, ibex_nivel, res_gemini.get("fuentes_web") or []
                )
                acciones_turno.append(op_c)
                liquidez = round(liquidez - op_c["importe_bruto"] - op_c["coste_total_tx"], 2)
                planes_vigentes[op_c["ticker"]] = plan_c
                sec_c = plan_c.get("sector") or "Otros"
                sectores_abiertos[sec_c] = sectores_abiertos.get(sec_c, 0) + 1
                break

        # 7. Actualizar Watchlist del robot (solo TARDE/MANUAL)
        if turno != "MANANA" and res_gemini.get("watchlist"):
            watchlist_actualizada = _actualizar_watchlist_robot(
                sb, robot_uid, args.dry_run, hoy_iso, res_gemini["watchlist"], por_ticker, set(planes_vigentes.keys())
            )

    # 8. Snapshot final de patrimonio, benchmark IBEX 35 y Caja Negra (`robot_diario`)
    posiciones_resumen = []
    valor_invertido = 0.0
    for tk, p in planes_vigentes.items():
        mkt = por_ticker.get(tk) or {}
        p_act = float(mkt.get("precio") or p["precio_entrada"])
        pnl_i = calcular_pnl_neto_posicion(
            p["acciones"], p["precio_entrada"], p.get("comision_entrada", 0.0), p.get("tasa_tobin_entrada", 0.0), p_act, broker_profile
        )
        valor_invertido += pnl_i["valor_actual"]
        posiciones_resumen.append(
            {
                "ticker": tk,
                "empresa_nombre": p.get("empresa_nombre") or tk,
                "acciones": p["acciones"],
                "precio_entrada": p["precio_entrada"],
                "precio_actual": p_act,
                "pnl_neto_eur": pnl_i["pnl_neto_eur"],
                "pnl_neto_pct": pnl_i["pnl_neto_pct"],
                "stop_actual": p["stop_actual"],
                "objetivo_actual": p["objetivo_actual"],
                "trailing_activo": p.get("trailing_activo", False),
            }
        )

    patrimonio_final = round(liquidez + valor_invertido, 2)
    pnl_acum_eur = round(patrimonio_final - capital_inicial, 2)
    pnl_acum_pct = round((pnl_acum_eur / capital_inicial) * 100.0, 2) if capital_inicial > 0 else 0.0
    ibex_pct_inicio = None
    alfa_pct = None
    if ibex_nivel and ibex_inicial and float(ibex_inicial) > 0:
        ibex_pct_inicio = round(((float(ibex_nivel) - float(ibex_inicial)) / float(ibex_inicial)) * 100.0, 2)
        alfa_pct = round(pnl_acum_pct - ibex_pct_inicio, 2)

    acciones_dia_completo = acciones_manana_hoy + acciones_turno

    # Unificar dividendos cobrados hoy (en turno MANANA + turno TARDE) para el correo diario
    dividendos_dia_completo = list(dividendos_cobrados)
    if turno == "TARDE":
        ya_div = {(d["ticker"], d["fecha"]) for d in dividendos_dia_completo}
        for op in ops_cartera:
            if str(op.get("tipo") or "").upper() == "DIVIDENDO" and str(op.get("fecha") or "")[:10] == hoy_iso:
                tk_d = str(op.get("ticker") or "").strip().upper()
                if tk_d and (tk_d, hoy_iso) not in ya_div:
                    bruto_d = float(op.get("importe_total") or 0.0)
                    ret_d = float(op.get("comision") or 0.0)
                    dividendos_dia_completo.append(
                        {
                            "ticker": tk_d,
                            "empresa_nombre": str(op.get("empresa_nombre") or tk_d),
                            "fecha": hoy_iso,
                            "acciones": float(op.get("cantidad") or 0.0),
                            "dividendo_por_accion": float(op.get("precio_unitario") or 0.0),
                            "importe_bruto": round(bruto_d, 2),
                            "retencion_irpf": round(ret_d, 2),
                            "importe_neto": round(max(0.0, bruto_d - ret_d), 2),
                        }
                    )

    informe = {
        "fecha": hoy_iso,
        "turno": turno,
        "temporada_id": temporada["id"],
        "version_robot": temporada.get("version_robot", "v1.0"),
        "broker_profile": broker_profile,
        "dry_run": args.dry_run,
        "modelo_gemini": res_gemini.get("modelo", "reglas"),
        "patrimonio_total": patrimonio_final,
        "liquidez": round(liquidez, 2),
        "capital_invertido": round(valor_invertido, 2),
        "pnl_acumulado_eur": pnl_acum_eur,
        "pnl_acumulado_pct": pnl_acum_pct,
        "ibex_nivel": ibex_nivel,
        "ibex_var_dia": scan.get("ibex_var_dia"),
        "ibex_pct_desde_inicio": ibex_pct_inicio,
        "alfa_vs_ibex_pct": alfa_pct,
        "amplitud_bme": scan.get("amplitud") or {},
        "resumen_gemini": res_gemini.get("resumen_dia") or "",
        "acciones_dia": acciones_dia_completo,
        "dividendos_cobrados": dividendos_dia_completo,
        "media_sesion_bme": media_sesion,
        "posiciones_abiertas": posiciones_resumen,
        "watchlist_sugerida": watchlist_actualizada,
        "anomalias": anomalias,
        "fuentes_web": res_gemini.get("fuentes_web") or [],
    }

    # Guardar vista previa HTML local si se pidió
    if args.preview_html:
        p_out = Path(args.preview_html)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        p_out.write_text(render_informe_diario_html(informe, _env("APP_PUBLIC_URL", "https://stock-lab.app")), encoding="utf-8")
        print(f"[PREVIEW] Vista previa HTML guardada en: {p_out}")

    # Enviar correo diario (en TARDE o cuando se pide explícitamente --send-email)
    correo_enviado = False
    if args.send_email:
        report_to = _env("ROBOT_REPORT_EMAIL", DEFAULT_REPORT_EMAIL)
        app_url = _env("APP_PUBLIC_URL", "https://stock-lab.app")
        try:
            ok_m, msg_m = enviar_informe_diario(report_to, informe, app_url=app_url)
            correo_enviado = ok_m
            print(f"[EMAIL] {msg_m}")
        except Exception as exc:
            print(f"[EMAIL ERROR] No se pudo enviar correo diario: {exc}")

    # Registrar fila en `robot_diario` (solo fuera de dry-run)
    if not args.dry_run and tablas_ok:
        sb.insert(
            "robot_diario",
            {
                "temporada_id": temporada["id"],
                "robot_user_id": robot_uid,
                "fecha": hoy_iso,
                "turno": turno,
                "patrimonio_total": patrimonio_final,
                "liquidez": round(liquidez, 2),
                "capital_invertido": round(valor_invertido, 2),
                "num_posiciones": len(posiciones_resumen),
                "pnl_acumulado_eur": pnl_acum_eur,
                "pnl_acumulado_pct": pnl_acum_pct,
                "ibex_nivel": ibex_nivel,
                "ibex_pct_desde_inicio": ibex_pct_inicio,
                "alfa_vs_ibex_pct": alfa_pct,
                "amplitud_bme_json": scan.get("amplitud") or {},
                "acciones_realizadas_json": acciones_turno,
                "candidatas_evaluadas_json": [
                    {
                        "ticker": c["ticker"],
                        "score_combinado": c["score_combinado"],
                        "score_calidad": c["score_calidad"],
                        "score_oportunidad": c["score_oportunidad"],
                        "precio": c["precio"],
                    }
                    for c in candidatas
                ],
                "resumen_gemini": res_gemini.get("resumen_dia") or "",
                "anomalias_stocklab_json": anomalias,
                "modelo_gemini": res_gemini.get("modelo", "reglas"),
                "correo_enviado": correo_enviado,
                "dry_run": False,
            },
            upsert=True,
            on_conflict="temporada_id,fecha,turno,dry_run",
        )

    # Salida clara en consola
    print("\n" + render_informe_diario_texto(informe, _env("APP_PUBLIC_URL", "https://stock-lab.app")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
