"""
scripts/robot_reporte_temporada.py — Analizador de «Caja Negra» para Re-Entrenar el Robot cada 2–3 Meses.

Lee `robot_temporadas`, `robot_operaciones_log` y `robot_diario` en Supabase y genera un informe
cuantitativo en Markdown con:
  - Rentabilidad neta acumulada, Profit Factor, Win Rate, Drawdown máximo y Alfa vs IBEX 35.
  - Desglose de rendimiento por motivo de salida, sector, rango de Calidad, Oportunidad y RSI al entrar.
  - Recomendaciones automáticas objetivas para ajustar la siguiente versión del robot (v2, v3...).

Uso:
  python scripts/robot_reporte_temporada.py --temporada T1
  python scripts/robot_reporte_temporada.py --temporada T1 --output reporte_T1.md
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
load_dotenv()

from services.robot_engine import SupabaseAdminClient  # noqa: E402


def _bucket_score(val: Any) -> str:
    if val is None:
        return "Sin dato"
    v = float(val)
    if v >= 75:
        return ">= 75 (Alto)"
    if v >= 60:
        return "60–74 (Medio)"
    return "< 60 (Bajo)"


def _bucket_rsi(val: Any) -> str:
    if val is None:
        return "Sin dato"
    v = float(val)
    if v < 40:
        return "RSI < 40 (Sobreventa)"
    if v <= 60:
        return "RSI 40–60 (Sano)"
    return "RSI > 60 (Extendido)"


def _tabla_agrupada(ventas: list[dict[str, Any]], key_fn, titulo: str) -> list[str]:
    grupos: dict[str, list[float]] = defaultdict(list)
    for v in ventas:
        k = key_fn(v)
        grupos[k].append(float(v.get("pnl_neto_eur") or 0.0))

    out = [f"### {titulo}", "| Grupo | Operaciones | Aciertos | Win Rate | P&L Neto Total | Media / Op |", "|---|---:|---:|---:|---:|---:|"]
    for k, vals in sorted(grupos.items(), key=lambda kv: sum(kv[1]), reverse=True):
        n = len(vals)
        wins = sum(1 for x in vals if x > 0)
        wr = (wins / n * 100.0) if n else 0.0
        tot = sum(vals)
        med = tot / n if n else 0.0
        out.append(f"| {k} | {n} | {wins} | {wr:.1f}% | {tot:+.2f} € | {med:+.2f} € |")
    out.append("")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Informe cuantitativo de Caja Negra por temporada del Robot.")
    parser.add_argument("--temporada", default="T1", help="ID de temporada (ej. T1)")
    parser.add_argument("--output", default="", help="Archivo Markdown opcional de salida")
    args = parser.parse_args()

    sb = SupabaseAdminClient()
    if not sb.table_exists("robot_temporadas"):
        print("[ERROR] Las tablas `robot_*` aún no existen en Supabase.")
        return 1

    temps = sb.get("robot_temporadas", {"id": f"eq.{args.temporada}", "limit": 1})
    if not temps:
        print(f"[ERROR] No existe la temporada {args.temporada}.")
        return 1
    temp = temps[0]

    ops = sb.get(
        "robot_operaciones_log",
        {"temporada_id": f"eq.{args.temporada}", "dry_run": "eq.false", "order": "fecha.asc,id.asc"},
    )
    diario = sb.get(
        "robot_diario",
        {"temporada_id": f"eq.{args.temporada}", "dry_run": "eq.false", "order": "fecha.asc,id.asc"},
    )

    ventas = [o for o in ops if str(o.get("accion") or "").upper() == "VENTA"]
    compras = [o for o in ops if str(o.get("accion") or "").upper() == "COMPRA"]
    costes_tot = sum(float(o.get("coste_total_tx") or 0.0) for o in ops)
    tobin_tot = sum(float(o.get("tasa_tobin") or 0.0) for o in ops)

    n_v = len(ventas)
    ganadoras = [float(v.get("pnl_neto_eur") or 0.0) for v in ventas if float(v.get("pnl_neto_eur") or 0.0) > 0]
    perdedoras = [float(v.get("pnl_neto_eur") or 0.0) for v in ventas if float(v.get("pnl_neto_eur") or 0.0) <= 0]
    win_rate = (len(ganadoras) / n_v * 100.0) if n_v else 0.0
    suma_gan = sum(ganadoras)
    suma_per = abs(sum(perdedoras))
    profit_factor = (suma_gan / suma_per) if suma_per > 0 else (float("inf") if suma_gan > 0 else 0.0)

    # Max drawdown sobre serie diaria
    pico = float(temp.get("capital_inicial") or 2000.0)
    max_dd = 0.0
    ultimo = diario[-1] if diario else {}
    for d in diario:
        pat = float(d.get("patrimonio_total") or pico)
        if pat > pico:
            pico = pat
        dd = ((pat - pico) / pico * 100.0) if pico > 0 else 0.0
        if dd < max_dd:
            max_dd = dd

    md = [
        f"# Auditoría de Temporada · {temp['id']} ({temp.get('version_robot', 'v1.0')})",
        "",
        f"- **Inicio:** `{temp.get('fecha_inicio')}` | **Bróker:** `{temp.get('broker_profile')}` | **Estado:** `{temp.get('estado')}`",
        f"- **Capital inicial:** `{float(temp.get('capital_inicial') or 2000):.2f} €` | **Patrimonio actual:** `{float(ultimo.get('patrimonio_total') or temp.get('capital_inicial') or 2000):.2f} €`",
        f"- **P&L Acumulado:** `{float(ultimo.get('pnl_acumulado_eur') or 0):+.2f} €` (`{float(ultimo.get('pnl_acumulado_pct') or 0):+.2f}%`) | **IBEX 35:** `{float(ultimo.get('ibex_pct_desde_inicio') or 0):+.2f}%` | **Alfa:** `{float(ultimo.get('alfa_vs_ibex_pct') or 0):+.2f}%`",
        f"- **Operaciones:** `{len(compras)}` compras · `{n_v}` cerradas | **Win Rate:** `{win_rate:.1f}%` | **Profit Factor:** `{profit_factor:.2f}` | **Max Drawdown:** `{max_dd:.2f}%`",
        f"- **Costes reales pagados:** `{costes_tot:.2f} €` (Tasa Tobin: `{tobin_tot:.2f} €`)",
        "",
    ]

    if ventas:
        md.extend(_tabla_agrupada(ventas, lambda v: str(v.get("motivo_tecnico") or "OTRO"), "Rendimiento por Motivo de Salida"))
        md.extend(_tabla_agrupada(ventas, lambda v: str(v.get("sector") or "Otros"), "Rendimiento por Sector"))
        md.extend(_tabla_agrupada(ventas, lambda v: _bucket_score((v.get("indicadores_entrada_json") or {}).get("score_calidad")), "Rendimiento por Calidad al Entrar"))
        md.extend(_tabla_agrupada(ventas, lambda v: _bucket_rsi(((v.get("indicadores_entrada_json") or {}).get("tecnico") or {}).get("rsi")), "Rendimiento por RSI al Entrar"))
    else:
        md.append("_Aún no hay operaciones cerradas en esta temporada para calcular desgloses estadísticos._\n")

    txt = "\n".join(md)
    if args.output:
        Path(args.output).write_text(txt, encoding="utf-8")
        print(f"[OK] Informe guardado en {args.output}")
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
