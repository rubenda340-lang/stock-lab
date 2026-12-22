"""
scripts/setup_robot_account.py — Inicialización idempotente de la cuenta aislada del Robot Diario IA.

Qué hace (100 % idempotente y seguro):
  1. Comprueba si existe `robot.stocklab@stock-lab.app` en Supabase Auth; si no existe, la crea
     confirmada con contraseña segura (impresa solo al crearla).
  2. Garantiza en `public.profiles`: `sin_anuncios = TRUE` (regla crítica anti-baneo AdSense)
     y `full_name = 'StockLab Robot IA'`.
  3. Garantiza en `public.preferencias_alertas`: `email_activo = FALSE`, `resumen_diario = FALSE`
     y `email_destino = 'rubenda340@gmail.com'` para que el motor general nunca envíe correos
     a la dirección sintética del robot.
  4. Si `public.cartera` del robot está vacía y se pasa `--seed-capital`, ingresa los `2.000,00 €`
     iniciales en `SIMULADA` (`INGRESO_EFECTIVO`) y crea la Temporada `T1` en `robot_temporadas`.

Uso:
  python scripts/setup_robot_account.py                 # Crea/verifica cuenta + blindaje sin_anuncios
  python scripts/setup_robot_account.py --seed-capital  # Además inicializa 2.000 € y Temporada T1
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import secrets
import string
import sys
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
load_dotenv()

ROBOT_EMAIL_DEFAULT = "robot.stocklab@stock-lab.app"
OWNER_EMAIL_DEFAULT = "rubenda340@gmail.com"
HTTP_TIMEOUT = 20


def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _headers(service_key: str) -> dict[str, str]:
    h = {"apikey": service_key, "Content-Type": "application/json"}
    if service_key.startswith("eyJ"):
        h["Authorization"] = f"Bearer {service_key}"
    return h


def _buscar_usuario_por_email(sb_url: str, sb_key: str, email: str) -> dict[str, Any] | None:
    email_l = email.strip().lower()
    resp = requests.get(
        f"{sb_url}/auth/v1/admin/users",
        headers=_headers(sb_key),
        params={"page": 1, "per_page": 100},
        timeout=HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    users = data.get("users", []) if isinstance(data, dict) else []
    for u in users:
        if str(u.get("email") or "").strip().lower() == email_l:
            return u
    return None


def _generar_password_segura(n: int = 20) -> str:
    alf = string.ascii_letters + string.digits + "!@#%&*+-"
    return "".join(secrets.choice(alf) for _ in range(n))


def _crear_usuario_robot(sb_url: str, sb_key: str, email: str, password: str) -> dict[str, Any]:
    resp = requests.post(
        f"{sb_url}/auth/v1/admin/users",
        headers=_headers(sb_key),
        json={
            "email": email,
            "password": password,
            "email_confirm": True,
            "user_metadata": {
                "full_name": "StockLab Robot IA",
                "is_robot": True,
            },
        },
        timeout=HTTP_TIMEOUT,
    )
    if not resp.ok:
        raise RuntimeError(f"Error creando usuario Auth ({resp.status_code}): {resp.text[:300]}")
    return resp.json()


def _tabla_existe(sb_url: str, sb_key: str, table: str) -> bool:
    resp = requests.get(
        f"{sb_url}/rest/v1/{table}",
        headers=_headers(sb_key),
        params={"select": "*", "limit": 1},
        timeout=HTTP_TIMEOUT,
    )
    return resp.status_code == 200


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap de la cuenta aislada del Robot Diario IA.")
    parser.add_argument("--email", default=ROBOT_EMAIL_DEFAULT, help="Email de la cuenta del robot")
    parser.add_argument("--owner-email", default=OWNER_EMAIL_DEFAULT, help="Email del propietario para informes")
    parser.add_argument("--password", default="", help="Contraseña opcional (si se omite al crear, se genera aleatoria)")
    parser.add_argument("--capital", type=float, default=2000.0, help="Capital virtual inicial en EUR (default: 2000)")
    parser.add_argument("--temporada", default="T1", help="ID de temporada inicial (default: T1)")
    parser.add_argument("--seed-capital", action="store_true", help="Inicializar ingreso de 2.000 € y Temporada T1 si no existen")
    args = parser.parse_args()

    sb_url = _env("SUPABASE_URL").rstrip("/")
    sb_key = _env("SUPABASE_SERVICE_ROLE_KEY")
    if not sb_url or not sb_key:
        print("[ERROR] Faltan SUPABASE_URL y/o SUPABASE_SERVICE_ROLE_KEY en .env")
        return 1

    hdrs = _headers(sb_key)
    user = _buscar_usuario_por_email(sb_url, sb_key, args.email)
    created_pwd = None
    if user:
        uid = user["id"]
        print(f"[OK] Cuenta robot ya existente: {args.email} | user_id={uid}")
    else:
        created_pwd = args.password.strip() or _generar_password_segura()
        user = _crear_usuario_robot(sb_url, sb_key, args.email, created_pwd)
        uid = user["id"]
        print(f"[CREATED] Cuenta robot creada: {args.email} | user_id={uid}")
        print(f"[CREDENTIAL] Contraseña generada (guárdala en tu gestor para entrar en stock-lab.app): {created_pwd}")

    # 1. Blindar `profiles` (sin_anuncios = TRUE OBLIGATORIO anti-AdSense)
    r_prof = requests.patch(
        f"{sb_url}/rest/v1/profiles",
        headers={**hdrs, "Prefer": "return=representation"},
        params={"id": f"eq.{uid}"},
        json={"sin_anuncios": True, "full_name": "StockLab Robot IA"},
        timeout=HTTP_TIMEOUT,
    )
    r_prof.raise_for_status()
    prof_rows = r_prof.json()
    if not prof_rows:
        # Si el trigger no la creó por cualquier motivo, insertarla
        r_ins = requests.post(
            f"{sb_url}/rest/v1/profiles",
            headers={**hdrs, "Prefer": "return=representation"},
            json={
                "id": uid,
                "email": args.email,
                "full_name": "StockLab Robot IA",
                "plan": "free",
                "sin_anuncios": True,
            },
            timeout=HTTP_TIMEOUT,
        )
        r_ins.raise_for_status()
        prof_rows = r_ins.json()
    print(f"[OK] Perfil blindado: sin_anuncios={prof_rows[0].get('sin_anuncios')} | plan={prof_rows[0].get('plan')}")

    # 2. Desactivar alertas genéricas para la cuenta robot (los informes diarios van a rubenda340@gmail.com)
    r_pref = requests.patch(
        f"{sb_url}/rest/v1/preferencias_alertas",
        headers={**hdrs, "Prefer": "return=minimal"},
        params={"user_id": f"eq.{uid}"},
        json={
            "email_activo": False,
            "resumen_diario": False,
            "email_destino": args.owner_email,
        },
        timeout=HTTP_TIMEOUT,
    )
    if not r_pref.ok:
        print(f"[WARN] preferencias_alertas PATCH HTTP {r_pref.status_code}: {r_pref.text[:200]}")
    else:
        print(f"[OK] Alertas genéricas desactivadas para el robot (informes exclusivos -> {args.owner_email})")

    # 3. Comprobar si ya se ejecutó migration_robot_diario.sql
    tablas_ok = all(
        _tabla_existe(sb_url, sb_key, t)
        for t in ("robot_temporadas", "robot_posiciones_plan", "robot_operaciones_log", "robot_diario")
    )
    if not tablas_ok:
        print("[PENDIENTE SQL] Aún faltan las tablas `robot_*` en Supabase.")
        print("                Ejecuta `supabase/migration_robot_diario.sql` en Supabase -> SQL Editor -> Run,")
        print("                y luego vuelve a lanzar `python scripts/setup_robot_account.py --seed-capital`.")
        return 0

    print("[OK] Las 4 tablas de Caja Negra (`robot_*`) están activas en Supabase.")

    if args.seed_capital:
        # 4. Ingreso inicial 2.000,00 € en cartera SIMULADA (idempotente)
        r_cart = requests.get(
            f"{sb_url}/rest/v1/cartera",
            headers=hdrs,
            params={"user_id": f"eq.{uid}", "tipo_cartera": "eq.SIMULADA", "select": "id,tipo,importe_total", "limit": 5},
            timeout=HTTP_TIMEOUT,
        )
        r_cart.raise_for_status()
        cart_rows = r_cart.json()
        hoy_iso = dt.date.today().isoformat()
        if not cart_rows:
            r_dep = requests.post(
                f"{sb_url}/rest/v1/cartera",
                headers={**hdrs, "Prefer": "return=minimal"},
                json={
                    "user_id": uid,
                    "tipo_cartera": "SIMULADA",
                    "ticker": None,
                    "empresa_nombre": None,
                    "tipo": "INGRESO_EFECTIVO",
                    "cantidad": 0.0,
                    "precio_unitario": 0.0,
                    "importe_total": round(float(args.capital), 2),
                    "comision": 0.0,
                    "fecha": hoy_iso,
                    "notas": f"[ROBOT {args.temporada} | v1.0] Capital inicial virtual de simulación BME.",
                },
                timeout=HTTP_TIMEOUT,
            )
            r_dep.raise_for_status()
            print(f"[SEED] Ingreso inicial de {args.capital:,.2f} € registrado en cartera SIMULADA.")
        else:
            print(f"[OK] Cartera SIMULADA del robot ya tiene {len(cart_rows)} movimiento(s) (no se duplica ingreso).")

        # 5. Temporada inicial T1 en robot_temporadas (idempotente)
        r_temp = requests.get(
            f"{sb_url}/rest/v1/robot_temporadas",
            headers=hdrs,
            params={"id": f"eq.{args.temporada}", "select": "id,estado,capital_inicial,ibex_inicial"},
            timeout=HTTP_TIMEOUT,
        )
        r_temp.raise_for_status()
        temp_rows = r_temp.json()
        if not temp_rows:
            ibex_init = None
            try:
                import market_data
                ibex_data = market_data.get_stock_data("^IBEX") or {}
                p_ib = ibex_data.get("precio_actual")
                if p_ib and float(p_ib) > 0:
                    ibex_init = round(float(p_ib), 2)
            except Exception:
                pass
            r_tins = requests.post(
                f"{sb_url}/rest/v1/robot_temporadas",
                headers={**hdrs, "Prefer": "return=minimal"},
                json={
                    "id": args.temporada,
                    "version_robot": "v1.0",
                    "nombre": "Temporada 1 · Simulador Híbrido BME (2.000 € · XTB)",
                    "estado": "PREPARACION",
                    "robot_user_id": uid,
                    "tipo_cartera": "SIMULADA",
                    "broker_profile": "XTB",
                    "capital_inicial": round(float(args.capital), 2),
                    "ibex_inicial": ibex_init,
                    "fecha_inicio": hoy_iso,
                    "config_json": {
                        "bloque_pct": 0.25,
                        "max_posiciones_base": 3,
                        "max_posiciones_total": 4,
                        "stop_min_pct": -3.0,
                        "stop_max_pct": -7.5,
                        "beneficio_neto_min_eur": 0.50,
                        "trailing_trigger_pct": 3.5,
                        "regla_61_dias": True,
                        "max_compras_dia": 1,
                    },
                },
                timeout=HTTP_TIMEOUT,
            )
            r_tins.raise_for_status()
            print(f"[SEED] Temporada {args.temporada} registrada en estado PREPARACION (IBEX ref={ibex_init}).")
        else:
            print(f"[OK] Temporada {args.temporada} ya registrada: {temp_rows[0]}")

    print(f"\n[RESUMEN] ROBOT_USER_ID={uid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
