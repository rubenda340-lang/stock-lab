"""Pruebas unitarias de las reglas matemáticas inviolables del Robot Híbrido Diario."""

import datetime as dt

from services.robot_engine import (
    DEFAULT_ROBOT_CONFIG,
    calcular_coste_operacion,
    calcular_pnl_neto_posicion,
    es_dia_habil_bme,
    evaluar_niveles_automaticos,
    obtener_tickers_bloqueados_61d,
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
