"""
services/robot_email.py — Plantilla HTML + texto plano y envío del Informe Diario del Robot.

Reutiliza el transporte verificado de StockLab (`enviar_alertas._resolver_transporte` y
`enviar_alertas._enviar_correo` -> Gmail SMTP o Resend API) y envía exclusivamente al
correo del propietario (`ROBOT_REPORT_EMAIL`, por defecto `rubenda340@gmail.com`).
"""

from __future__ import annotations

import html as _html
from typing import Any


def _fmt_eur(val: float | None, signed: bool = False) -> str:
    if val is None:
        return "—"
    v = float(val)
    sgn = "+" if (signed and v > 0) else ""
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sgn}{s} €"


def _fmt_pct(val: float | None, signed: bool = True) -> str:
    if val is None:
        return "—"
    v = float(val)
    sgn = "+" if (signed and v > 0) else ""
    return f"{sgn}{v:.2f}%".replace(".", ",")


def _color_delta(val: float | None) -> str:
    if val is None:
        return "#94a3b8"
    return "#34d399" if float(val) >= 0 else "#f87171"


def _esc_ticker(tk: Any) -> str:
    """Escapa el ticker e inserta espacio de ancho cero antes de .MC para que Gmail no lo enlace como dominio de Mónaco."""
    return _html.escape(str(tk or "")).replace(".MC", "&#8203;.MC")


def _esc_texto_sin_links_mc(txt: Any) -> str:
    return _html.escape(str(txt or "")).replace(".MC", "&#8203;.MC")


def render_informe_diario_html(informe: dict[str, Any], app_url: str = "https://stock-lab.app") -> str:
    fecha = _html.escape(str(informe.get("fecha") or ""))
    temporada = _html.escape(str(informe.get("temporada_id") or "T1"))
    version = _html.escape(str(informe.get("version_robot") or "v1.0"))
    broker = _html.escape(str(informe.get("broker_profile") or "XTB"))
    dry_run = bool(informe.get("dry_run", False))
    modelo = _html.escape(str(informe.get("modelo_gemini") or "reglas"))

    patrimonio = float(informe.get("patrimonio_total") or 0.0)
    liquidez = float(informe.get("liquidez") or 0.0)
    invertido = float(informe.get("capital_invertido") or 0.0)
    pnl_eur = float(informe.get("pnl_acumulado_eur") or 0.0)
    pnl_pct = float(informe.get("pnl_acumulado_pct") or 0.0)
    ibex_nivel = informe.get("ibex_nivel")
    ibex_var_dia = informe.get("ibex_var_dia")
    ibex_pct_inicio = informe.get("ibex_pct_desde_inicio")
    alfa_pct = informe.get("alfa_vs_ibex_pct")
    amplitud = informe.get("amplitud_bme") or {}

    resumen_gemini = _esc_texto_sin_links_mc(informe.get("resumen_gemini") or "Sin comentario adicional.")
    acciones_hoy = informe.get("acciones_dia") or []
    dividendos_hoy = informe.get("dividendos_cobrados") or []
    media_sesion = bool(informe.get("media_sesion_bme", False))
    posiciones = informe.get("posiciones_abiertas") or []
    watchlist = informe.get("watchlist_sugerida") or []
    anomalias = informe.get("anomalias") or []
    fuentes = informe.get("fuentes_web") or []

    media_sesion_tag = " · <b style='color:#fbbf24;'>Media sesión BME (14:00)</b>" if media_sesion else ""

    badge_mode = (
        '<span style="background:rgba(245,158,11,0.16);color:#fbbf24;border:1px solid rgba(245,158,11,0.35);'
        'padding:3px 9px;border-radius:999px;font-size:11px;font-weight:700;margin-left:8px;">MODO PRUEBA · DRY-RUN</span>'
        if dry_run
        else '<span style="background:rgba(16,185,129,0.14);color:#34d399;border:1px solid rgba(16,185,129,0.35);'
        'padding:3px 9px;border-radius:999px;font-size:11px;font-weight:700;margin-left:8px;">SIMULACIÓN ACTIVA</span>'
    )

    ibex_txt = (
        f"{float(ibex_nivel):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " pts"
        if ibex_nivel
        else "—"
    )
    amp_txt = (
        f"▲ {amplitud.get('suben', 0)} · ● {amplitud.get('planas', 0)} · ▼ {amplitud.get('bajan', 0)} "
        f"({amplitud.get('cotizadas', 0)} BME)"
        if amplitud
        else "—"
    )

    # Bloque de acciones ejecutadas hoy (09:45 + 16:50)
    if acciones_hoy:
        filas_acc = []
        for ac in acciones_hoy:
            tipo = str(ac.get("accion") or "").upper()
            bg_b = "rgba(16,185,129,0.15)" if tipo == "COMPRA" else "rgba(56,189,248,0.15)"
            fg_b = "#34d399" if tipo == "COMPRA" else "#38bdf8"
            tk = _esc_ticker(ac.get("ticker") or "")
            nom = _html.escape(str(ac.get("empresa_nombre") or ac.get("ticker") or ""))
            turno_a = _html.escape(str(ac.get("turno") or ""))
            acc_n = int(round(float(ac.get("acciones") or 0)))
            pr = float(ac.get("precio") or 0.0)
            imp = float(ac.get("importe_bruto") or (acc_n * pr))
            costes = float(ac.get("coste_total_tx") or 0.0)
            tesis = _esc_texto_sin_links_mc(ac.get("tesis_gemini") or ac.get("tesis") or "")
            extra = ""
            if tipo == "COMPRA":
                st_p = ac.get("stop_fijado") or ac.get("stop_loss")
                ob_p = ac.get("objetivo_fijado") or ac.get("objetivo")
                extra = f"Stop: <b>{float(st_p):.3f} €</b> · Objetivo: <b>{float(ob_p):.3f} €</b>" if st_p and ob_p else ""
            else:
                pnl_n = ac.get("pnl_neto_eur")
                pnl_p = ac.get("pnl_neto_pct")
                mot = _html.escape(str(ac.get("motivo_tecnico") or ""))
                c_p = _color_delta(pnl_n)
                extra = f"Motivo: <b>{mot}</b> · Resultado neto: <b style='color:{c_p};'>{_fmt_eur(pnl_n, signed=True)} ({_fmt_pct(pnl_p)})</b>"

            filas_acc.append(
                f'<div style="background:#0f172a;border:1px solid rgba(148,163,184,0.16);border-radius:10px;padding:12px 14px;margin-bottom:8px;">'
                f'<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin-bottom:6px;"><tr>'
                f'<td style="text-align:left;vertical-align:middle;">'
                f'<span style="background:{bg_b};color:{fg_b};padding:2px 8px;border-radius:6px;font-size:11px;font-weight:700;margin-right:8px;">{tipo}</span>'
                f'<strong style="color:#f8fafc;font-size:14px;">{nom} <span style="color:#94a3b8;font-weight:600;font-size:12px;">({tk})</span></strong></td>'
                f'<td style="text-align:right;vertical-align:middle;color:#94a3b8;font-size:11px;white-space:nowrap;">Turno {turno_a}</td>'
                f'</tr></table>'
                f'<div style="color:#cbd5e1;font-size:12px;margin-bottom:4px;">'
                f'{acc_n} acc × {pr:.3f} € = <b>{_fmt_eur(imp)}</b> · Costes (comisión + Tobin): <b>{_fmt_eur(costes)}</b></div>'
                f'<div style="color:#cbd5e1;font-size:12px;margin-bottom:5px;">{extra}</div>'
                f'<div style="color:#94a3b8;font-size:12px;line-height:1.45;"><i>{tesis}</i></div>'
                f'</div>'
            )
        bloque_acciones = "".join(filas_acc)
    else:
        bloque_acciones = (
            '<div style="background:#0f172a;border:1px dashed rgba(148,163,184,0.22);border-radius:10px;'
            'padding:14px;color:#94a3b8;font-size:13px;">'
            'Sin compras ni ventas ejecutadas hoy — el robot ha mantenido disciplina y preservación de capital.'
            '</div>'
        )

    # Bloque de posiciones abiertas
    if posiciones:
        filas_pos = []
        for p in posiciones:
            tk = _esc_ticker(p.get("ticker") or "")
            nom = _html.escape(str(p.get("empresa_nombre") or p.get("ticker") or ""))
            acc_n = int(round(float(p.get("acciones") or 0)))
            p_ent = float(p.get("precio_entrada") or 0.0)
            p_act = float(p.get("precio_actual") or p_ent)
            pnl_n = float(p.get("pnl_neto_eur") or 0.0)
            pnl_p = float(p.get("pnl_neto_pct") or 0.0)
            st_a = float(p.get("stop_actual") or 0.0)
            ob_a = float(p.get("objetivo_actual") or 0.0)
            tr_tag = " 🔒" if p.get("trailing_activo") else ""
            c_p = _color_delta(pnl_n)
            filas_pos.append(
                f'<tr style="border-bottom:1px solid rgba(148,163,184,0.10);">'
                f'<td style="padding:9px 8px;color:#f8fafc;font-weight:700;font-size:12px;">{nom}<br>'
                f'<span style="color:#64748b;font-weight:500;font-size:11px;">{tk} · {acc_n} acc</span></td>'
                f'<td style="padding:9px 8px;color:#cbd5e1;font-size:12px;text-align:right;">{p_ent:.3f} €<br>'
                f'<span style="color:#f8fafc;font-weight:600;">{p_act:.3f} €</span></td>'
                f'<td style="padding:9px 8px;color:{c_p};font-weight:700;font-size:12px;text-align:right;">'
                f'{_fmt_eur(pnl_n, signed=True)}<br>{_fmt_pct(pnl_p)}</td>'
                f'<td style="padding:9px 8px;color:#94a3b8;font-size:11px;text-align:right;">'
                f'Stop: {st_a:.3f} €{tr_tag}<br>Obj: {ob_a:.3f} €</td>'
                f'</tr>'
            )
        bloque_pos = (
            '<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;background:#0f172a;'
            'border:1px solid rgba(148,163,184,0.16);border-radius:10px;overflow:hidden;">'
            '<thead><tr style="background:#162236;color:#94a3b8;font-size:10px;text-transform:uppercase;letter-spacing:0.6px;">'
            '<th style="padding:8px;text-align:left;">Activo</th>'
            '<th style="padding:8px;text-align:right;">Entrada / Hoy</th>'
            '<th style="padding:8px;text-align:right;">P&amp;L Neto</th>'
            '<th style="padding:8px;text-align:right;">Niveles</th>'
            '</tr></thead><tbody>' + "".join(filas_pos) + '</tbody></table>'
        )
    else:
        bloque_pos = (
            '<div style="background:#0f172a;border:1px solid rgba(148,163,184,0.14);border-radius:10px;'
            f'padding:12px 14px;color:#94a3b8;font-size:12px;">100 % en liquidez ({_fmt_eur(liquidez)} disponibles para oportunidades).</div>'
        )

    # Dividendos netos abonados hoy
    bloque_divs = ""
    if dividendos_hoy:
        li_d = "".join(
            f'<li style="margin-bottom:4px;color:#a7f3d0;font-size:12px;"><b>{_html.escape(str(d.get("empresa_nombre") or ""))} ({_esc_ticker(d.get("ticker") or "")}):</b> '
            f'+{_fmt_eur(d.get("importe_neto"))} netos (bruto {_fmt_eur(d.get("importe_bruto"))} − IRPF 19 % {_fmt_eur(d.get("retencion_irpf"))})</li>'
            for d in dividendos_hoy
        )
        bloque_divs = (
            '<div style="margin-top:16px;background:rgba(16,185,129,0.09);border:1px solid rgba(52,211,153,0.28);border-radius:10px;padding:12px 14px;">'
            '<div style="color:#34d399;font-size:12px;font-weight:700;margin-bottom:6px;">Dividendos netos cobrados en liquidez</div>'
            f'<ul style="margin:0;padding-left:18px;">{li_d}</ul></div>'
        )

    # Watchlist del robot
    bloque_wl = ""
    if watchlist:
        items_wl = []
        for w in watchlist[:5]:
            tk_w = _esc_ticker(w.get("ticker") or "")
            po_w = w.get("precio_objetivo")
            mot_w = _esc_texto_sin_links_mc(w.get("motivo") or "")
            po_s = f"{float(po_w):.2f} €" if po_w else "—"
            items_wl.append(
                f'<li style="margin-bottom:4px;color:#cbd5e1;font-size:12px;"><b>{tk_w}</b> · Obj: <span style="color:#38bdf8;">{po_s}</span> — {mot_w}</li>'
            )
        bloque_wl = (
            '<div style="margin-top:18px;">'
            '<div style="color:#94a3b8;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.8px;margin-bottom:8px;">Radar Watchlist del Robot</div>'
            '<ul style="margin:0;padding-left:18px;background:#0f172a;border:1px solid rgba(148,163,184,0.14);border-radius:10px;padding:12px 14px 10px 28px;">'
            + "".join(items_wl)
            + '</ul></div>'
        )

    # Salud de datos de StockLab
    if anomalias:
        li_an = "".join(
            f'<li style="margin-bottom:4px;color:#fcd34d;font-size:12px;"><b>{_html.escape(str(a.get("tipo") or ""))}:</b> {_esc_texto_sin_links_mc(a.get("detalle") or "")}</li>'
            for a in anomalias[:8]
        )
        bloque_salud = (
            '<div style="margin-top:18px;background:rgba(245,158,11,0.08);border:1px solid rgba(245,158,11,0.28);border-radius:10px;padding:12px 14px;">'
            f'<div style="color:#fbbf24;font-size:12px;font-weight:700;margin-bottom:6px;">Auditoría StockLab · {len(anomalias)} aviso(s) detectado(s)</div>'
            f'<ul style="margin:0;padding-left:18px;">{li_an}</ul></div>'
        )
    else:
        bloque_salud = (
            '<div style="margin-top:18px;background:rgba(16,185,129,0.08);border:1px solid rgba(16,185,129,0.24);border-radius:10px;padding:10px 14px;color:#6ee7b7;font-size:12px;">'
            '<b>Auditoría StockLab:</b> 0 anomalías de datos ni descuadres contables detectados hoy.'
            '</div>'
        )

    # Fuentes web consultadas por Gemini
    bloque_fuentes = ""
    if fuentes:
        links = " · ".join(
            f'<a href="{_html.escape(str(f.get("url") or ""))}" style="color:#7dd3fc;text-decoration:none;">{_html.escape(str(f.get("titulo") or "Fuente"))}</a>'
            for f in fuentes[:5]
        )
        bloque_fuentes = (
            f'<div style="margin-top:12px;font-size:11px;color:#64748b;">Fuentes web consultadas por Gemini: {links}</div>'
        )

    terminal_url = app_url if app_url.rstrip("/").endswith("/terminal") else f"{app_url.rstrip('/')}/terminal/"
    hora_tarde_txt = "13:40" if informe.get("media_sesion_bme") else "16:40"

    return f"""<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:20px 12px;background:#080c15;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Inter,sans-serif;color:#e2e8f0;">
  <div style="max-width:650px;margin:0 auto;background:#0d1424;border:1px solid rgba(148,163,184,0.18);border-radius:16px;overflow:hidden;">
    <div style="padding:20px 24px;background:linear-gradient(135deg,#101c33 0%,#0b1220 100%);border-bottom:1px solid rgba(56,189,248,0.22);">
      <div style="font-size:18px;font-weight:800;color:#ffffff;letter-spacing:-0.3px;">
        StockLab · Robot Diario IA {badge_mode}
      </div>
      <div style="font-size:12px;color:#94a3b8;margin-top:5px;">
        Fecha: <b style="color:#cbd5e1;">{fecha}</b>{media_sesion_tag} · Temporada <b>{temporada} ({version})</b> · Bróker: <b>{broker}</b> · Motor: {modelo}
      </div>
    </div>

    <div style="padding:20px 24px;">
      <!-- 4 KPIs Principales -->
      <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:separate;border-spacing:8px 0;margin:0 -8px 16px -8px;">
        <tr>
          <td width="25%" style="background:#111c30;border:1px solid rgba(56,189,248,0.22);border-radius:10px;padding:12px 10px;text-align:center;">
            <div style="font-size:10px;color:#94a3b8;text-transform:uppercase;letter-spacing:0.6px;">Patrimonio</div>
            <div style="font-size:16px;font-weight:800;color:#ffffff;margin-top:4px;">{_fmt_eur(patrimonio)}</div>
            <div style="font-size:10px;color:#64748b;margin-top:2px;">Liq. {_fmt_eur(liquidez)}</div>
          </td>
          <td width="25%" style="background:#111c30;border:1px solid rgba(148,163,184,0.16);border-radius:10px;padding:12px 10px;text-align:center;">
            <div style="font-size:10px;color:#94a3b8;text-transform:uppercase;letter-spacing:0.6px;">P&amp;L Neto</div>
            <div style="font-size:16px;font-weight:800;color:{_color_delta(pnl_eur)};margin-top:4px;">{_fmt_eur(pnl_eur, signed=True)}</div>
            <div style="font-size:10px;color:{_color_delta(pnl_pct)};margin-top:2px;">{_fmt_pct(pnl_pct)}</div>
          </td>
          <td width="25%" style="background:#111c30;border:1px solid rgba(148,163,184,0.16);border-radius:10px;padding:12px 10px;text-align:center;">
            <div style="font-size:10px;color:#94a3b8;text-transform:uppercase;letter-spacing:0.6px;">IBEX 35</div>
            <div style="font-size:14px;font-weight:800;color:#f8fafc;margin-top:5px;">{ibex_txt}</div>
            <div style="font-size:10px;color:{_color_delta(ibex_var_dia)};margin-top:3px;">Hoy {_fmt_pct(ibex_var_dia)}</div>
          </td>
          <td width="25%" style="background:#111c30;border:1px solid rgba(148,163,184,0.16);border-radius:10px;padding:12px 10px;text-align:center;">
            <div style="font-size:10px;color:#94a3b8;text-transform:uppercase;letter-spacing:0.6px;">vs IBEX (Alfa)</div>
            <div style="font-size:16px;font-weight:800;color:{_color_delta(alfa_pct)};margin-top:4px;">{_fmt_pct(alfa_pct)}</div>
            <div style="font-size:10px;color:#64748b;margin-top:2px;">IBEX T1 {_fmt_pct(ibex_pct_inicio)}</div>
          </td>
        </tr>
      </table>

      <div style="font-size:11px;color:#94a3b8;margin-bottom:14px;">
        Amplitud BME: <span style="color:#cbd5e1;font-weight:600;">{amp_txt}</span> · Invertido: <span style="color:#cbd5e1;font-weight:600;">{_fmt_eur(invertido)}</span>
      </div>

      <!-- Lectura ejecutiva del Robot -->
      <div style="background:rgba(56,189,248,0.07);border-left:3px solid #38bdf8;border-radius:8px;padding:12px 14px;margin-bottom:18px;">
        <div style="font-size:11px;font-weight:700;color:#7dd3fc;text-transform:uppercase;letter-spacing:0.7px;margin-bottom:4px;">Lectura y decisión del Robot</div>
        <div style="font-size:13px;color:#e2e8f0;line-height:1.5;">{resumen_gemini}</div>
      </div>

      <!-- Acciones del día -->
      <div style="color:#94a3b8;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.8px;margin-bottom:8px;">Acciones realizadas hoy (09:40 + {hora_tarde_txt})</div>
      {bloque_acciones}

      <!-- Cartera actual -->
      <div style="color:#94a3b8;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.8px;margin:18px 0 8px;">Estado actual de la cartera ({len(posiciones)} {'abierta' if len(posiciones) == 1 else 'abiertas'})</div>
      {bloque_pos}

      {bloque_divs}
      {bloque_wl}
      {bloque_salud}
      {bloque_fuentes}

      <div style="margin-top:22px;text-align:center;">
        <a href="{_html.escape(terminal_url)}" style="display:inline-block;background:linear-gradient(135deg,#0284c7,#2563eb);color:#ffffff;text-decoration:none;font-weight:700;font-size:13px;padding:10px 22px;border-radius:10px;">
          Abrir StockLab Terminal →
        </a>
      </div>
    </div>

    <div style="padding:12px 24px;background:#090e1a;border-top:1px solid rgba(148,163,184,0.10);font-size:11px;color:#64748b;text-align:center;">
      Simulación educativa y auditoría técnica automatizada · Cuenta aislada robot (sin_anuncios=true) · No constituye asesoramiento financiero.
    </div>
  </div>
</body>
</html>"""


def render_informe_diario_texto(informe: dict[str, Any], app_url: str = "https://stock-lab.app") -> str:
    lineas = [
        f"StockLab · Robot Diario IA ({informe.get('temporada_id', 'T1')} {informe.get('version_robot', 'v1.0')})",
        f"Fecha: {informe.get('fecha')} | Bróker: {informe.get('broker_profile', 'XTB')} | Dry-Run: {informe.get('dry_run', False)}",
        "-" * 64,
        f"Patrimonio: {_fmt_eur(informe.get('patrimonio_total'))} (Liquidez: {_fmt_eur(informe.get('liquidez'))} | Invertido: {_fmt_eur(informe.get('capital_invertido'))})",
        f"P&L Neto Acumulado: {_fmt_eur(informe.get('pnl_acumulado_eur'), signed=True)} ({_fmt_pct(informe.get('pnl_acumulado_pct'))})",
        f"IBEX 35: {informe.get('ibex_nivel')} pts (Hoy {_fmt_pct(informe.get('ibex_var_dia'))} | Desde T1 {_fmt_pct(informe.get('ibex_pct_desde_inicio'))}) | Alfa: {_fmt_pct(informe.get('alfa_vs_ibex_pct'))}",
        "",
        "RESUMEN DEL ROBOT:",
        str(informe.get("resumen_gemini") or "Sin resumen."),
        "",
        "ACCIONES DE HOY:",
    ]
    acciones = informe.get("acciones_dia") or []
    if not acciones:
        lineas.append("  - Sin operaciones ejecutadas hoy.")
    else:
        for a in acciones:
            lineas.append(
                f"  - [{a.get('turno')}] {a.get('accion')} {a.get('ticker')} ({int(round(float(a.get('acciones') or 0)))} acc @ {float(a.get('precio') or 0):.3f} €): {a.get('tesis_gemini') or a.get('tesis')}"
            )
    lineas.append("")
    lineas.append(f"POSICIONES ABIERTAS ({len(informe.get('posiciones_abiertas') or [])}):")
    for p in informe.get("posiciones_abiertas") or []:
        lineas.append(
            f"  - {p.get('ticker')}: {int(round(float(p.get('acciones') or 0)))} acc | Ent {float(p.get('precio_entrada') or 0):.3f}€ -> Act {float(p.get('precio_actual') or 0):.3f}€ | Neto {_fmt_eur(p.get('pnl_neto_eur'), signed=True)} ({_fmt_pct(p.get('pnl_neto_pct'))}) | Stop {float(p.get('stop_actual') or 0):.3f}€ | Obj {float(p.get('objetivo_actual') or 0):.3f}€"
        )
    lineas.append("")
    anomalias = informe.get("anomalias") or []
    lineas.append(f"AUDITORÍA STOCKLAB: {len(anomalias)} aviso(s).")
    for an in anomalias[:5]:
        lineas.append(f"  * {an.get('tipo')}: {an.get('detalle')}")
    lineas.append("")
    lineas.append(f"Abrir terminal: {app_url}")
    return "\n".join(lineas)


def enviar_informe_diario(
    to_email: str,
    informe: dict[str, Any],
    app_url: str = "https://stock-lab.app",
) -> tuple[bool, str]:
    """Envía el correo diario reutilizando el transporte SMTP/Resend de enviar_alertas.py."""
    from enviar_alertas import _enviar_correo, _resolver_transporte

    modo, cfg = _resolver_transporte()
    if modo == "none":
        return False, "No hay transporte SMTP ni Resend configurado en este entorno."

    fecha = str(informe.get("fecha") or "")
    n_ops = len(informe.get("acciones_dia") or [])
    tag_dry = "[PRUEBA] " if informe.get("dry_run") else ""
    ops_tag = f"{n_ops} op." if n_ops > 0 else "Sin ops"
    pnl_s = _fmt_pct(informe.get("pnl_acumulado_pct"))
    subject = f"{tag_dry}StockLab Robot IA · Informe {fecha} ({ops_tag} | {pnl_s})"

    html_body = render_informe_diario_html(informe, app_url=app_url)
    text_body = render_informe_diario_texto(informe, app_url=app_url)
    _enviar_correo(modo, cfg, to_email, subject, html_body, text_body)
    return True, f"Enviado vía {modo.upper()} a {to_email} | {subject}"
