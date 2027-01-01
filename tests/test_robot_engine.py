"""Pruebas unitarias de las reglas matemáticas inviolables del Robot Híbrido Diario."""

import datetime as dt

from services.robot_email import render_informe_diario_html
from services.robot_engine import (
    DEFAULT_ROBOT_CONFIG,
    calcular_coste_operacion,
    calcular_pnl_neto_posicion,
    es_dia_habil_bme,
    es_media_sesion_bme,
    evaluar_niveles_automaticos,
    evaluar_watchlist_robot,
    obtener_tickers_bloqueados_61d,
    preseleccionar_candidatas,
    reconstruir_estado_cartera_desde_ledger,
    validar_compra_propuesta,
    validar_venta_discrecional,
)


def test_calendario_bme():
    assert es_dia_habil_bme(dt.date(2026, 12, 25)) is False  # Navidad
    assert es_dia_habil_bme(dt.date(2026, 12, 26)) is False  # Sábado / San Esteban
    assert es_dia_habil_bme(dt.date(2026, 12, 22)) is True   # Martes hábil
    assert es_dia_habil_bme(dt.date(2026, 4, 3)) is False    # Viernes Santo 2026


def test_comisiones_xtb_y_tasa_tobin():
    # Compra gran empresa (> 1.000 M€): 0 € comisión XTB + 0,20 % Tobin
    c_big = calcular_coste_operacion("COMPRA", 500.0, market_cap=5_000_000_000.0, broker_profile="XTB")
    assert c_big["comision_broker"] == 0.0
    assert c_big["tasa_tobin"] == 1.0
    assert c_big["coste_total"] == 1.0

    # Compra mediana (< 1.000 M€): 0 € total
    c_mid = calcular_coste_operacion("COMPRA", 500.0, market_cap=400_000_000.0, broker_profile="XTB")
    assert c_mid["coste_total"] == 0.0

    # Venta: nunca lleva Tasa Tobin
    v_big = calcular_coste_operacion("VENTA", 550.0, market_cap=5_000_000_000.0, broker_profile="XTB")
    assert v_big["tasa_tobin"] == 0.0
    assert v_big["coste_total"] == 0.0


def test_escalado_dinamico_25pct_y_validacion_compra():
    por_ticker = {
        "IBE.MC": {
            "ticker": "IBE.MC",
            "nombre": "Iberdrola",
            "sector": "Energía",
            "precio": 14.0,
            "market_cap": 80_000_000_000.0,
            "score_calidad": 80.0,
            "score_oportunidad": 74.0,
            "score_combinado": 78.0,
            "tecnico": {"atr_pct": 1.9, "rsi": 52.0},
        }
    }
    # Con patrimonio 2.100 € -> bloque 25 % = 525 € -> floor(525 / 14) = 37 acc = 518 € + 1.04 € Tobin
    prop = {"ticker": "IBE.MC", "stop_loss": 10.0, "objetivo": 15.2, "confianza": 78, "tesis": "Sólida"}
    orden, err = validar_compra_propuesta(
        prop=prop,
        por_ticker=por_ticker,
        liquidez_disponible=2100.0,
        patrimonio_total=2100.0,
        num_posiciones_abiertas=0,
        tickers_abiertos=set(),
        sectores_abiertos={},
        bloqueados_61d={},
        broker_profile="XTB",
        amplitud_bme={"suben": 60, "bajan": 40},
        cfg=DEFAULT_ROBOT_CONFIG,
    )
    assert err == ""
    assert orden is not None
    assert orden["acciones"] == 37.0
    assert orden["tasa_tobin"] == 1.04
    # Stop propuesto de 10.0 (-28 %) debe ser clamped al mínimo permitido (-7,5 % = 12.95)
    assert orden["stop_loss"] == round(14.0 * 0.925, 4)


def test_regla_beneficio_neto_estricto():
    plan = {
        "ticker": "SAN.MC",
        "acciones": 100.0,
        "precio_entrada": 5.00,
        "comision_entrada": 0.0,
        "tasa_tobin_entrada": 1.00,
        "stop_actual": 4.75,
        "objetivo_actual": 5.40,
    }
    # Precio 5.01 -> +1.00€ bruto, pero con 1.00€ de Tobin el neto es 0.00€ (< 0.50€) -> BLOQUEADA
    val, err = validar_venta_discrecional(
        {"ticker": "SAN.MC", "motivo": "OBJETIVO_BENEFICIO", "tesis": "Recoger"},
        plan,
        {"precio": 5.01},
        "XTB",
        DEFAULT_ROBOT_CONFIG,
    )
    assert val is None
    assert "beneficio neto" in err.lower()

    # Precio 5.05 -> +5.00€ bruto - 1.00€ Tobin = +4.00€ neto -> PERMITIDA
    val2, err2 = validar_venta_discrecional(
        {"ticker": "SAN.MC", "motivo": "OBJETIVO_BENEFICIO", "tesis": "Recoger"},
        plan,
        {"precio": 5.05},
        "XTB",
        DEFAULT_ROBOT_CONFIG,
    )
    assert err2 == ""
    assert val2 is not None
    assert val2["pnl"]["pnl_neto_eur"] == 4.0


def test_regla_61_dias_hacienda():
    hoy = dt.date(2026, 12, 22)
    ops = [
        {"accion": "VENTA", "ticker": "TEF.MC", "fecha": "2026-11-20", "pnl_neto_eur": -18.5, "dry_run": False},
        {"accion": "VENTA", "ticker": "IBE.MC", "fecha": "2026-11-20", "pnl_neto_eur": +24.0, "dry_run": False},
        {"accion": "VENTA", "ticker": "BBVA.MC", "fecha": "2026-10-01", "pnl_neto_eur": -10.0, "dry_run": False},
    ]
    bloq = obtener_tickers_bloqueados_61d(ops, hoy=hoy)
    assert "TEF.MC" in bloq      # 32 días -> bloqueada
    assert "IBE.MC" not in bloq  # vendida en ganancias -> libre
    assert "BBVA.MC" not in bloq # 82 días (> 61) -> libre


def test_trailing_stop_y_stop_loss_automatico():
    plan = {
        "id": 1,
        "ticker": "ITX.MC",
        "empresa_nombre": "Inditex",
        "acciones": 10.0,
        "precio_entrada": 50.0,
        "comision_entrada": 0.0,
        "tasa_tobin_entrada": 1.0,
        "stop_actual": 47.5,
        "objetivo_actual": 55.0,
        "max_precio_visto": 50.0,
        "trailing_activo": False,
    }
    # Sube +4 % (52.00) -> debe subir stop a break-even neto (~50.25) y activar trailing
    ev1 = evaluar_niveles_automaticos(
        [plan],
        {"ITX.MC": {"precio": 52.0, "variacion_dia": 1.2, "tecnico": {"atr_pct": 2.0}}},
        "XTB",
        DEFAULT_ROBOT_CONFIG,
    )
    assert not ev1["ventas_obligatorias"]
    assert len(ev1["actualizaciones_plan"]) == 1
    assert ev1["actualizaciones_plan"][0]["trailing_activo"] is True
    assert ev1["actualizaciones_plan"][0]["stop_actual"] > 50.1

    # Cae a 47.0 -> dispara venta obligatoria STOP_LOSS
    ev2 = evaluar_niveles_automaticos(
        [plan],
        {"ITX.MC": {"precio": 47.0, "variacion_dia": -3.0, "tecnico": {"atr_pct": 2.0}}},
        "XTB",
        DEFAULT_ROBOT_CONFIG,
    )
    assert len(ev2["ventas_obligatorias"]) == 1
    assert ev2["ventas_obligatorias"][0]["motivo_tecnico"] == "STOP_LOSS"


def test_ledger_contable():
    ops = [
        {"id": 1, "tipo": "INGRESO_EFECTIVO", "importe_total": 2000.0, "comision": 0.0, "fecha": "2026-12-22"},
        {"id": 2, "tipo": "COMPRA", "ticker": "IBE.MC", "empresa_nombre": "Iberdrola", "cantidad": 35, "importe_total": 490.0, "comision": 0.98, "fecha": "2026-12-22"},
    ]
    st = reconstruir_estado_cartera_desde_ledger(ops)
    assert st["liquidez"] == 1509.02
    assert len(st["posiciones"]) == 1
    assert st["posiciones"][0]["acciones"] == 35
    pnl = calcular_pnl_neto_posicion(35, 14.0, 0.0, 0.98, 14.5, "XTB")
    assert pnl["pnl_neto_eur"] == 16.52


def test_media_sesion_bme():
    assert es_media_sesion_bme(dt.date(2026, 12, 24)) is True
    assert es_media_sesion_bme(dt.date(2026, 12, 31)) is True
    assert es_media_sesion_bme(dt.date(2026, 12, 23)) is False
    assert es_media_sesion_bme(dt.date(2026, 12, 25)) is False


def test_escudo_tick_corrupto_y_pre_resultados():
    activos = [
        {
            "ticker": "OHLA.MC", "nombre": "OHLA", "sector": "Construcción", "es_ibex35": False,
            "precio": 3.5, "variacion_dia": 916.05, "score_calidad": 90.0, "score_oportunidad": 90.0,
            "score_combinado": 90.0, "senal_5d": "ALCISTA", "senal_20d": "ALCISTA",
            "tecnico": {"rsi": 50.0, "vol_medio_eur": 500_000.0}, "eventos_proximos": [],
        },
        {
            "ticker": "BBVA.MC", "nombre": "BBVA", "sector": "Banca", "es_ibex35": True,
            "precio": 20.0, "variacion_dia": 1.1, "score_calidad": 85.0, "score_oportunidad": 80.0,
            "score_combinado": 83.0, "senal_5d": "ALCISTA", "senal_20d": "ALCISTA",
            "tecnico": {"rsi": 55.0, "vol_medio_eur": 5_000_000.0},
            "eventos_proximos": [{"tipo": "resultados", "evento": "Presentación Resultados", "fecha": "2026-12-23", "dias": 1}],
        },
        {
            "ticker": "IBE.MC", "nombre": "Iberdrola", "sector": "Energía", "es_ibex35": True,
            "precio": 14.0, "variacion_dia": 0.6, "score_calidad": 78.0, "score_oportunidad": 72.0,
            "score_combinado": 75.0, "senal_5d": "ALCISTA", "senal_20d": "LATERAL",
            "tecnico": {"rsi": 48.0, "vol_medio_eur": 5_000_000.0}, "eventos_proximos": [],
        },
    ]
    cands = preseleccionar_candidatas(activos, set(), {}, {}, 500.0, False, DEFAULT_ROBOT_CONFIG)
    assert [c["ticker"] for c in cands] == ["IBE.MC"]

    por_tk = {a["ticker"]: a for a in activos}
    ord_ohla, err_ohla = validar_compra_propuesta(
        {"ticker": "OHLA.MC", "confianza": 95}, por_tk, 2000.0, 2000.0, 0, set(), {}, {}, "XTB", {"suben": 60, "bajan": 30}, DEFAULT_ROBOT_CONFIG
    )
    assert ord_ohla is None and "anómalo" in err_ohla.lower()

    ord_bbva, err_bbva = validar_compra_propuesta(
        {"ticker": "BBVA.MC", "confianza": 90}, por_tk, 2000.0, 2000.0, 0, set(), {}, {}, "XTB", {"suben": 60, "bajan": 30}, DEFAULT_ROBOT_CONFIG
    )
    assert ord_bbva is None and "pre-resultados" in err_bbva.lower()


def test_memoria_watchlist_prioriza_objetivo_alcanzado():
    activos = [
        {
            "ticker": "IBE.MC", "nombre": "Iberdrola", "sector": "Energía", "es_ibex35": True,
            "precio": 14.0, "variacion_dia": 0.5, "score_calidad": 82.0, "score_oportunidad": 78.0,
            "score_combinado": 80.0, "senal_5d": "ALCISTA", "senal_20d": "ALCISTA",
            "tecnico": {"rsi": 52.0, "vol_medio_eur": 5_000_000.0}, "eventos_proximos": [],
        },
        {
            "ticker": "ACX.MC", "nombre": "Acerinox", "sector": "Industria", "es_ibex35": True,
            "precio": 14.70, "variacion_dia": -0.8, "score_calidad": 74.0, "score_oportunidad": 70.0,
            "score_combinado": 72.0, "senal_5d": "LATERAL", "senal_20d": "ALCISTA",
            "tecnico": {"rsi": 44.0, "vol_medio_eur": 2_000_000.0}, "eventos_proximos": [],
        },
    ]
    wl_rows = [{"ticker": "ACX.MC", "precio_objetivo": 14.85, "tipo_objetivo": "COMPRA_EN_CAIDA", "motivo": "Soporte táctico"}]
    wl_eval = evaluar_watchlist_robot(wl_rows, {a["ticker"]: a for a in activos}, set(), {})
    assert wl_eval[0]["estado_watchlist"] == "OBJETIVO_WATCHLIST_ALCANZADO"
    cands = preseleccionar_candidatas(activos, set(), {}, {}, 500.0, False, DEFAULT_ROBOT_CONFIG, watchlist_evaluada=wl_eval)
    assert cands[0]["ticker"] == "ACX.MC"
    assert cands[0]["watchlist_robot"]["estado"] == "OBJETIVO_WATCHLIST_ALCANZADO"


def test_rotacion_estancada_y_email_dividendos():
    plan = {
        "ticker": "REP.MC", "acciones": 40.0, "precio_entrada": 12.50,
        "comision_entrada": 0.0, "tasa_tobin_entrada": 1.00,
        "stop_actual": 11.80, "objetivo_actual": 13.80,
    }
    v_ok, err_ok = validar_venta_discrecional(
        {"ticker": "REP.MC", "motivo": "ROTACION_ESTANCADA", "tesis": "30 días plana"},
        plan, {"precio": 12.50}, "XTB", DEFAULT_ROBOT_CONFIG,
    )
    assert err_ok == "" and v_ok is not None

    v_no, err_no = validar_venta_discrecional(
        {"ticker": "REP.MC", "motivo": "ROTACION_ESTANCADA", "tesis": "En pérdidas fuertes"},
        plan, {"precio": 12.00}, "XTB", DEFAULT_ROBOT_CONFIG,
    )
    assert v_no is None and "bloqueada" in err_no.lower()

    html = render_informe_diario_html({
        "fecha": "2026-12-24", "media_sesion_bme": True, "patrimonio_total": 2012.50,
        "liquidez": 1512.50, "capital_invertido": 500.0, "pnl_acumulado_eur": 12.50, "pnl_acumulado_pct": 0.63,
        "dividendos_cobrados": [{"ticker": "IBE.MC", "empresa_nombre": "Iberdrola", "importe_bruto": 10.0, "retencion_irpf": 1.9, "importe_neto": 8.1}],
        "acciones_dia": [], "posiciones_abiertas": [],
    })
    assert "Media sesión BME (14:00)" in html
    assert "Dividendos netos cobrados" in html
    assert "IBE&#8203;.MC" in html


def test_cascada_gemini_4_hydrogen_robot_y_web():
    from google.genai import types
    from services import llm_agent
    from services.robot_engine import ROBOT_GEMINI_MODELS, _build_thinking_config

    assert ROBOT_GEMINI_MODELS[0] == ("gemini-4-hydrogen", "XHIGH")
    assert ROBOT_GEMINI_MODELS[1] == ("gemini-4-hydrogen", "HIGH")
    assert ROBOT_GEMINI_MODELS[2][0] == "gemini-3.8-flash"

    tc_x = _build_thinking_config(types, "XHIGH")
    tc_h = _build_thinking_config(types, "HIGH")
    assert tc_x is not None and tc_h is not None
    assert str(getattr(tc_x.thinking_level, "value", tc_x.thinking_level)).upper() == "XHIGH"
    assert str(getattr(tc_h.thinking_level, "value", tc_h.thinking_level)).upper() == "HIGH"

    assert "Gemini 4 Hydrogen xHigh" in llm_agent.MODELOS_CONFIG
    assert "Gemini 4 Hydrogen High" in llm_agent.MODELOS_CONFIG
    assert llm_agent.MODELOS_CONFIG["Gemini 4 Hydrogen xHigh"][0] == "gemini-4-hydrogen"
    assert llm_agent.MODELOS_THINKING_LEVEL["Gemini 4 Hydrogen xHigh"] == "XHIGH"
    assert llm_agent.MODELOS_THINKING_LEVEL["Gemini 4 Hydrogen High"] == "HIGH"
    assert llm_agent.DEFAULT_MODELO == "Gemini 4 Hydrogen High"


def test_ventanas_horarias_normal_y_media_sesion():
    from zoneinfo import ZoneInfo
    from scripts.run_daily_robot import _verificar_ventana_horaria

    tz = ZoneInfo("Europe/Madrid")
    ok_m, _ = _verificar_ventana_horaria("MANANA", dt.datetime(2026, 12, 31, 9, 40, tzinfo=tz))
    ok_t_media, _ = _verificar_ventana_horaria("TARDE", dt.datetime(2026, 12, 31, 13, 40, tzinfo=tz))
    ok_t_norm, _ = _verificar_ventana_horaria("TARDE", dt.datetime(2027, 1, 4, 16, 40, tzinfo=tz))
    no_t_norm, _ = _verificar_ventana_horaria("TARDE", dt.datetime(2027, 1, 4, 13, 40, tzinfo=tz))
    assert ok_m and ok_t_media and ok_t_norm and (not no_t_norm)


def test_live_refresh_respeta_festivos_y_medias_sesiones_bme():
    from zoneinfo import ZoneInfo
    from services.live_refresh import esta_mercado_bme_abierto

    tz = ZoneInfo("Europe/Madrid")
    # 1 enero 2027 (viernes festivo Año Nuevo) -> CERRADO aunque sean las 12:00
    assert esta_mercado_bme_abierto(dt.datetime(2027, 1, 1, 12, 0, tzinfo=tz)) is False
    # 31 diciembre 2026 (media sesión hasta 14:15) -> ABIERTO a las 12:00, CERRADO a las 15:00
    assert esta_mercado_bme_abierto(dt.datetime(2026, 12, 31, 12, 0, tzinfo=tz)) is True
    assert esta_mercado_bme_abierto(dt.datetime(2026, 12, 31, 15, 0, tzinfo=tz)) is False
    # 4 enero 2027 (lunes hábil normal) -> ABIERTO a las 12:00, CERRADO a las 18:00
    assert esta_mercado_bme_abierto(dt.datetime(2027, 1, 4, 12, 0, tzinfo=tz)) is True
    assert esta_mercado_bme_abierto(dt.datetime(2027, 1, 4, 18, 0, tzinfo=tz)) is False
