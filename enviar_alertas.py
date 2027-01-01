"""
enviar_alertas.py — Motor 24/7 de Alertas por Correo Multiusuario de StockLab (Fase 3)

Se ejecuta automáticamente vía GitHub Actions Cron (cada 20 min en horario BME)
o manualmente en modo prueba (`--dry-run`):

  1. Lee todos los usuarios con `email_activo = true` en Supabase (`preferencias_alertas`).
  2. Descarga UNA SOLA VEZ precios actuales y variación diaria de los tickers implicados.
  3. Evalúa por usuario sus reglas personalizadas:
     - Watchlist: precio objetivo alcanzado y proximidad configurable (±X%).
     - Cartera Real / Simulada: ganancia acumulada (>= +X%), caída (<= -Y%) y
       movimiento intradía fuerte (>= ±Z%).
  4. Filtra contra `alertas_enviadas_log` (anti-spam: máx. 1 aviso por usuario/ticker/tipo/día).
  5. Envía un correo HTML limpio vía API de Resend y registra los envíos.

Variables de entorno requeridas (GitHub Actions Secrets o .env):
  - SUPABASE_URL
  - SUPABASE_SERVICE_ROLE_KEY
  - APP_PUBLIC_URL     (ej. "https://stocklab-terminal.streamlit.app")

  Transporte de correo (elige UNO; si hay SMTP configurado tiene prioridad):
  Opción A — SMTP gratuito multiusuario (0 €/mes a CUALQUIER destinatario, sin dominio):
    - SMTP_USER        (ej. "alertas.stocklab@gmail.com" o login SMTP de Brevo)
    - SMTP_PASSWORD    (Contraseña de aplicación de Google de 16 caracteres o clave SMTP de Brevo)
    - SMTP_HOST        (opcional; por defecto "smtp.gmail.com"; en Brevo: "smtp-relay.brevo.com")
    - SMTP_PORT        (opcional; por defecto "465" en Gmail SSL o "587" STARTTLS)
    - SMTP_FROM        (opcional; ej. "StockLab Alertas <alertas.stocklab@gmail.com>")
  Opción B — Resend API (fallback o con dominio propio verificado):
    - RESEND_API_KEY
    - ALERT_FROM_EMAIL (ej. "StockLab Alertas <alertas@tudominio.com>")
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid, parseaddr
import html as _html
import os
import re
import smtplib
import ssl
import sys
from typing import Any
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

load_dotenv()

_MADRID_TZ = ZoneInfo("Europe/Madrid")
_HTTP_TIMEOUT = 15

# Cuotas de protección de reputación y servicio multiusuario (Gmail gratuito = 500/día)
# 6 correos de alerta + 1 resumen de cierre = máx. 7 correos/día por cuenta -> 420/7 = 60 cuentas al 100%
_DEFAULT_MAX_ALERT_EMAILS_USER_DAY = 6
_DEFAULT_MAX_EMAILS_GLOBAL_DAY = 420
_CRITICAL_ALERT_TYPES = {
    "wl_ruptura_alcanzada",
    "wl_caida_alcanzada",
    "cart_real_perdida",
    "cart_simulada_perdida",
    "cart_real_ganancia",
    "cart_simulada_ganancia",
    "cart_real_intradia_dn",
    "cart_simulada_intradia_dn",
}


def _env(clave: str, default: str = "") -> str:
    return (os.getenv(clave) or default).strip()


def _en_horario_bme(ahora: dt.datetime) -> bool:
    """
    True si es lunes-viernes a partir de la apertura BME (09:00 Madrid).
    Se mantiene abierto hasta las 23:59 en días laborables para que, si un cron
    externo (p. ej. GitHub Actions) se retrasa tras el cierre, las alertas del día
    con precio de cierre no se descarten en silencio (alertas_enviadas_log evita duplicados).
    """
    if ahora.weekday() >= 5:
        return False
    return (ahora.hour, ahora.minute) >= (9, 0)


def _sb_admin_headers(service_key: str) -> dict[str, str]:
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
        headers=_sb_admin_headers(service_key),
        params=params,
        timeout=_HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else []


def _sb_insert(base_url: str, service_key: str, table: str, rows: list[dict]) -> None:
    if not rows:
        return
    headers = _sb_admin_headers(service_key)
    headers["Prefer"] = "resolution=ignore-duplicates,return=minimal"
    resp = requests.post(
        f"{base_url}/rest/v1/{table}",
        headers=headers,
        json=rows,
        timeout=_HTTP_TIMEOUT,
    )
    resp.raise_for_status()


def _descargar_precios(tickers: set[str]) -> dict[str, tuple[float, float]]:
    """Descarga (precio_actual, variacion_diaria_pct) en paralelo una única vez."""
    from services.data_provider import get_intraday_variation

    resultados: dict[str, tuple[float, float]] = {}
    if not tickers:
        return resultados

    def _fetch(tk: str):
        try:
            p, v = get_intraday_variation(tk)
            if p is not None and p > 0:
                return tk, float(p), float(v or 0.0)
        except Exception:
            pass
        return tk, None, None

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(_fetch, t) for t in sorted(tickers)]
        for f in concurrent.futures.as_completed(futs):
            tk, p, v = f.result()
            if p is not None:
                resultados[tk] = (p, v)
    return resultados


def _calcular_posiciones_abiertas_usuario(ops: list[dict]) -> list[dict]:
    """Reconstruye posiciones abiertas con coste medio a partir de filas de `public.cartera`."""
    pos_map: dict[str, dict] = {}
    ops_ord = sorted(ops, key=lambda r: (str(r.get("fecha") or ""), int(r.get("id") or 0)))
    for op in ops_ord:
        tipo = str(op.get("tipo") or "").upper()
        tk = str(op.get("ticker") or "").strip().upper()
        if not tk or tipo not in ("COMPRA", "VENTA"):
            continue
        cant = float(op.get("cantidad") or 0.0)
        prec = float(op.get("precio_unitario") or 0.0)
        com = float(op.get("comision") or 0.0)
        p = pos_map.setdefault(tk, {
            "ticker": tk,
            "nombre": str(op.get("empresa_nombre") or tk.replace(".MC", "")),
            "acciones": 0.0,
            "coste": 0.0,
            "comisiones": 0.0,
        })
        if tipo == "COMPRA":
            p["acciones"] += cant
            p["coste"] += cant * prec
            p["comisiones"] += com
        elif tipo == "VENTA" and p["acciones"] > 0:
            acc_prev = p["acciones"]
            coste_u = p["coste"] / acc_prev
            p["acciones"] -= cant
            p["coste"] -= cant * coste_u
            if p["acciones"] <= 0.001:
                p["acciones"] = 0.0
                p["coste"] = 0.0
                p["comisiones"] = 0.0
            else:
                p["comisiones"] *= max(0.0, p["acciones"] / acc_prev)

    abiertas = []
    for p in pos_map.values():
        if p["acciones"] > 0.001 and (p["coste"] + p["comisiones"]) > 0:
            abiertas.append(p)
    return abiertas


def _fmt_precio_alerta(val: float) -> str:
    """Formatea precios con 4 decimales para acciones < 1 € (penny stocks) y 2 para el resto."""
    return f"{val:.4f} €" if 0 < abs(val) < 1.0 else f"{val:.2f} €"


def _evaluar_alertas_usuario(
    pref: dict,
    wl_rows: list[dict],
    cart_rows: list[dict],
    precios: dict[str, tuple[float, float]],
) -> list[dict]:
    """Evalúa todas las reglas configuradas para un usuario y devuelve lista de avisos."""
    avisos: list[dict] = []

    # ── 1. Watchlist ─────────────────────────────────────────────────────
    if pref.get("avisar_wl_alcanzado") or pref.get("avisar_wl_cerca"):
        umbral_cerca = float(pref.get("umbral_wl_cerca_pct") or 3.0)
        for w in wl_rows:
            tk = str(w.get("ticker") or "").strip().upper()
            obj_raw = w.get("precio_objetivo")
            if not tk or obj_raw is None or tk not in precios:
                continue
            obj = float(obj_raw)
            if obj <= 0:
                continue
            precio_act, var_hoy = precios[tk]
            tipo_obj = str(w.get("tipo_objetivo") or "COMPRA_EN_CAIDA").upper()

            if tipo_obj == "COMPRA_EN_RUPTURA":
                if precio_act >= obj and pref.get("avisar_wl_alcanzado"):
                    avisos.append({
                        "ticker": tk,
                        "tipo_alerta": "wl_ruptura_alcanzada",
                        "bloque": "Watchlist",
                        "nivel": "positiva",
                        "titulo": f"{tk} ha superado tu objetivo de ruptura",
                        "detalle": f"Cotiza a {_fmt_precio_alerta(precio_act)} ({var_hoy:+.2f}% hoy), por encima de tu objetivo de {_fmt_precio_alerta(obj)}.",
                    })
                elif pref.get("avisar_wl_cerca"):
                    dist = ((obj - precio_act) / obj) * 100.0
                    if 0 < dist <= umbral_cerca:
                        avisos.append({
                            "ticker": tk,
                            "tipo_alerta": "wl_cerca_ruptura",
                            "bloque": "Watchlist",
                            "nivel": "aviso",
                            "titulo": f"{tk} está a {dist:.1f}% de romper tu objetivo",
                            "detalle": f"Precio actual: {_fmt_precio_alerta(precio_act)} | Objetivo ruptura: {_fmt_precio_alerta(obj)}.",
                        })
            else:
                if precio_act <= obj and pref.get("avisar_wl_alcanzado"):
                    avisos.append({
                        "ticker": tk,
                        "tipo_alerta": "wl_caida_alcanzada",
                        "bloque": "Watchlist",
                        "nivel": "positiva",
                        "titulo": f"{tk} ha alcanzado tu precio objetivo de entrada",
                        "detalle": f"Cotiza a {_fmt_precio_alerta(precio_act)} ({var_hoy:+.2f}% hoy), en o por debajo de tu objetivo de {_fmt_precio_alerta(obj)}.",
                    })
                elif pref.get("avisar_wl_cerca"):
                    dist = ((precio_act - obj) / precio_act) * 100.0
                    if 0 < dist <= umbral_cerca:
                        avisos.append({
                            "ticker": tk,
                            "tipo_alerta": "wl_cerca_caida",
                            "bloque": "Watchlist",
                            "nivel": "aviso",
                            "titulo": f"{tk} se acerca a tu objetivo ({dist:.1f}%)",
                            "detalle": f"Precio actual: {_fmt_precio_alerta(precio_act)} | Objetivo entrada: {_fmt_precio_alerta(obj)}.",
                        })

    # ── 2. Cartera Real / Simulada ───────────────────────────────────────
    modos_activos = []
    if pref.get("avisar_cartera_real"):
        modos_activos.append("REAL")
    if pref.get("avisar_cartera_simulada"):
        modos_activos.append("SIMULADA")

    u_gan = float(pref.get("umbral_ganancia_pct") or 15.0)
    u_per = float(pref.get("umbral_perdida_pct") or -8.0)
    u_intra = float(pref.get("umbral_intradia_pct") or 4.0)

    for modo in modos_activos:
        ops_modo = [o for o in cart_rows if str(o.get("tipo_cartera") or "SIMULADA").upper() == modo]
        posiciones = _calcular_posiciones_abiertas_usuario(ops_modo)
        etq_modo = "Cartera Real" if modo == "REAL" else "Cartera Simulada"

        for pos in posiciones:
            tk = pos["ticker"]
            if tk not in precios:
                continue
            precio_act, var_hoy = precios[tk]
            valor_act = pos["acciones"] * precio_act
            coste_tot = pos["coste"] + pos["comisiones"]
            rent_pct = ((valor_act - coste_tot) / coste_tot) * 100.0

            if rent_pct >= u_gan:
                avisos.append({
                    "ticker": tk,
                    "tipo_alerta": f"cart_{modo.lower()}_ganancia",
                    "bloque": etq_modo,
                    "nivel": "positiva",
                    "titulo": f"{pos['nombre']} ({tk}) acumula +{rent_pct:.1f}%",
                    "detalle": f"Posición de {pos['acciones']:.2f} acc. valorada en {valor_act:,.2f} € (supera tu umbral +{u_gan:.0f}%).",
                })
            elif rent_pct <= u_per:
                avisos.append({
                    "ticker": tk,
                    "tipo_alerta": f"cart_{modo.lower()}_perdida",
                    "bloque": etq_modo,
                    "nivel": "critica",
                    "titulo": f"Alerta de caída en {pos['nombre']} ({tk}): {rent_pct:.1f}%",
                    "detalle": f"Posición de {pos['acciones']:.2f} acc. valorada en {valor_act:,.2f} € (por debajo de tu límite {u_per:.0f}%).",
                })

            if abs(var_hoy) >= u_intra:
                dir_txt = "sube" if var_hoy >= 0 else "cae"
                avisos.append({
                    "ticker": tk,
                    "tipo_alerta": f"cart_{modo.lower()}_intradia_{'up' if var_hoy >= 0 else 'dn'}",
                    "bloque": etq_modo,
                    "nivel": "positiva" if var_hoy >= 0 else "critica",
                    "titulo": f"{pos['nombre']} ({tk}) {dir_txt} {var_hoy:+.2f}% hoy",
                    "detalle": f"Movimiento intradía superior a tu aviso de ±{u_intra:.1f}%. Precio actual: {_fmt_precio_alerta(precio_act)}.",
                })

    return avisos


def _proteger_tickers_html(texto: str) -> str:
    """Escapa HTML y evita que Gmail convierta tickers `.MC` (Mónaco) en enlaces azules subrayados."""
    escapado = _html.escape(texto)
    return re.sub(r"\.MC\b", "&#8203;.MC", escapado)


def _contar_cuotas_hoy(sent_today: list[dict]) -> tuple[dict[str, int], int]:
    """
    Cuenta correos reales enviados hoy agrupando por timestamp `enviado_at` (una inserción por correo).
    Devuelve:
      - user_alert_counts: nº de correos de alerta (excl. resumen_diario) enviados hoy por cada user_id.
      - global_emails_today: nº total de correos enviados hoy entre todos los usuarios (alertas + resumen).
    """
    user_alert_batches: dict[str, set[str]] = {}
    global_batches: set[tuple[str, str]] = set()
    for idx, row in enumerate(sent_today):
        uid = str(row.get("user_id") or "")
        if not uid:
            continue
        ts = str(row.get("enviado_at") or f"row-{idx}")
        global_batches.add((uid, ts))
        if str(row.get("tipo_alerta") or "") not in ("resumen_diario", "test_manual"):
            user_alert_batches.setdefault(uid, set()).add(ts)
    user_counts = {u: len(b) for u, b in user_alert_batches.items()}
    return user_counts, len(global_batches)


def _es_alerta_prioritaria(aviso: dict) -> bool:
    """True para alertas críticas u objetivos alcanzados (reservadas para el último cupo diario)."""
    return (
        str(aviso.get("tipo_alerta") or "") in _CRITICAL_ALERT_TYPES
        or str(aviso.get("nivel") or "") == "critica"
    )


def _render_email_html(nombre: str, avisos: list[dict], app_url: str, es_resumen: bool = False) -> str:
    color_map = {"positiva": "#3fb984", "critica": "#e06c65", "aviso": "#d8a348"}
    bloques_html = []
    for a in avisos:
        col = color_map.get(a.get("nivel"), "#d8a348")
        bloques_html.append(
            f'<div style="background:#141418;border:1px solid #26262d;border-top:2px solid {col};'
            f'border-radius:6px;padding:14px 16px;margin-bottom:10px;">'
            f'<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;'
            f'color:{col};margin-bottom:4px;">{_html.escape(a["bloque"])}</div>'
            f'<div style="font-size:15px;font-weight:700;color:#f4f3ee;margin-bottom:4px;">'
            f'{_proteger_tickers_html(a["titulo"])}</div>'
            f'<div style="font-size:13px;color:#d4d4d8;line-height:1.5;">'
            f'{_proteger_tickers_html(a["detalle"])}</div>'
            f'</div>'
        )
    n_av = len(avisos)
    subtitulo = (
        "aquí tienes el resumen diario del estado de tus inversiones al cierre de mercado."
        if es_resumen
        else (
            "hemos detectado 1 aviso importante en tu terminal privado."
            if n_av == 1
            else f"hemos detectado {n_av} avisos importantes en tu terminal privado."
        )
    )
    return f"""<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:24px;background:#09090b;font-family:-apple-system,BlinkMacSystemFont,'IBM Plex Sans','Segoe UI',Arial,sans-serif;color:#e4e3dd;">
  <div style="max-width:600px;margin:0 auto;background:#0f0f12;border:1px solid #222227;border-top:2px solid #d8a348;border-radius:8px;padding:28px;">
    <div style="font-size:22px;font-weight:700;color:#f4f3ee;letter-spacing:-0.03em;">StockLab</div>
    <div style="font-size:11px;color:#d8a348;letter-spacing:0.14em;text-transform:uppercase;margin-bottom:18px;">
      TERMINAL DE INVERSIÓN · ALERTAS
    </div>
    <p style="font-size:14px;color:#d4d4d8;margin:0 0 18px 0;">
      Hola {_html.escape(nombre or 'inversor')}, {subtitulo}
    </p>
    {''.join(bloques_html)}
    <div style="margin-top:22px;text-align:center;">
      <a href="{_html.escape(app_url)}" style="display:inline-block;background:#f4f3ee;color:#09090b;
         font-weight:700;font-size:14px;text-decoration:none;padding:11px 24px;border-radius:5px;">
        Abrir mi StockLab →
      </a>
    </div>
    <p style="margin-top:24px;padding-top:14px;border-top:1px solid #222227;font-size:11px;color:#71717a;line-height:1.5;">
      Puedes modificar o desactivar estos avisos en cualquier momento desde <b>Cuenta → Alertas Automáticas</b> dentro de StockLab.<br>
      Aviso informativo: este correo no constituye asesoramiento financiero ni recomendación de inversión.
    </p>
  </div>
</body>
</html>"""


def _render_email_text(nombre: str, avisos: list[dict], app_url: str, es_resumen: bool = False) -> str:
    """Versión en texto plano (mejora entregabilidad anti-spam en Gmail/Outlook/iCloud)."""
    n_av = len(avisos)
    encabezado = (
        "aquí tienes el resumen diario del estado de tus inversiones al cierre de mercado."
        if es_resumen
        else (
            "hemos detectado 1 aviso importante en tu terminal privado."
            if n_av == 1
            else f"hemos detectado {n_av} avisos importantes en tu terminal privado."
        )
    )
    lineas = [
        "StockLab — TERMINAL DE INVERSIÓN · ALERTAS",
        "",
        f"Hola {nombre or 'inversor'}, {encabezado}",
        "",
    ]
    for a in avisos:
        lineas.append(f"[{a.get('bloque', 'Aviso')}] {a.get('titulo', '')}")
        if a.get("detalle"):
            lineas.append(f"  {a['detalle']}")
        lineas.append("")
    lineas.extend([
        f"Abrir mi StockLab: {app_url}",
        "",
        "Puedes modificar o desactivar estos avisos desde Cuenta -> Alertas Automáticas.",
        "Aviso informativo: este correo no constituye asesoramiento financiero ni recomendación de inversión.",
    ])
    return "\n".join(lineas)


def _resolver_transporte() -> tuple[str, dict[str, Any]]:
    """
    Resuelve el proveedor de envío activo:
      1) SMTP (Gmail App Password, Brevo SMTP o cualquier servidor SMTP) si SMTP_USER y SMTP_PASSWORD existen.
      2) Resend API si RESEND_API_KEY existe.
    """
    smtp_user_raw = _env("SMTP_USER")
    smtp_pass_raw = _env("SMTP_PASSWORD")
    if smtp_user_raw and smtp_pass_raw:
        # Limpia posibles formatos "Nombre <correo@gmail.com>" y espacios accidentales en SMTP_USER
        _, parsed_user = parseaddr(smtp_user_raw)
        smtp_user = (parsed_user or smtp_user_raw).strip()

        smtp_host = _env("SMTP_HOST", "smtp.gmail.com")
        is_gmail = "gmail.com" in smtp_host.lower()
        port_default = "587" if is_gmail else "587"
        try:
            smtp_port = int(_env("SMTP_PORT", port_default))
        except ValueError:
            smtp_port = int(port_default)

        # En Google App Passwords elimina cualquier espacio Unicode (\u00a0, tab, salto de línea, etc.)
        smtp_pass = "".join(smtp_pass_raw.split()) if is_gmail else smtp_pass_raw.strip()

        # Remitente: evita heredar `onboarding@resend.dev` al pasar a SMTP
        smtp_from = _env("SMTP_FROM")
        if not smtp_from:
            alert_from = _env("ALERT_FROM_EMAIL")
            if alert_from and "onboarding@resend.dev" not in alert_from.lower():
                smtp_from = alert_from
            else:
                smtp_from = formataddr(("StockLab Alertas", smtp_user))

        return "smtp", {
            "host": smtp_host,
            "port": smtp_port,
            "user": smtp_user,
            "password": smtp_pass,
            "from_email": smtp_from,
            "is_gmail": is_gmail,
        }

    resend_key = _env("RESEND_API_KEY")
    if resend_key:
        return "resend", {
            "api_key": resend_key,
            "from_email": _env("ALERT_FROM_EMAIL", "StockLab Alertas <onboarding@resend.dev>"),
        }

    return "none", {}


def _enviar_smtp(
    cfg: dict[str, Any],
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> None:
    """Envía un correo multipart (texto + HTML) vía SMTP SSL (465) o STARTTLS (587)."""
    from_raw = str(cfg["from_email"])
    disp_name, addr = parseaddr(from_raw)
    if not addr:
        addr = str(cfg["user"])
        disp_name = disp_name or "StockLab Alertas"
    from_header = formataddr((disp_name or "StockLab Alertas", addr))

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_header
    msg["To"] = to_email
    msg["Date"] = formatdate(localtime=True)
    dom = addr.split("@", 1)[1] if "@" in addr else "stocklab.local"
    msg["Message-ID"] = make_msgid(domain=dom)

    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    host = str(cfg["host"])
    port = int(cfg["port"])
    user = str(cfg["user"])
    password = str(cfg["password"])
    context = ssl.create_default_context()

    def _try_port(p: int) -> None:
        if p == 465:
            with smtplib.SMTP_SSL(host, p, timeout=_HTTP_TIMEOUT, context=context) as server:
                server.ehlo()
                server.login(user, password)
                server.sendmail(addr, [to_email], msg.as_string())
        else:
            with smtplib.SMTP(host, p, timeout=_HTTP_TIMEOUT) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(user, password)
                server.sendmail(addr, [to_email], msg.as_string())

    try:
        _try_port(port)
    except (smtplib.SMTPServerDisconnected, OSError) as exc:
        # En runners cloud (GitHub Actions/Azure), si un puerto (587 o 465) cierra la sesión, reintentar el alternativo
        alt_port = 465 if port == 587 else (587 if port == 465 else None)
        if alt_port and cfg.get("is_gmail"):
            print(f"[WARN] SMTP {host}:{port} desconectado ({exc}); reintentando por puerto {alt_port}...")
            _try_port(alt_port)
        else:
            raise


def _enviar_resend(cfg: dict[str, Any], to_email: str, subject: str, html_body: str, text_body: str) -> None:
    resp = requests.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"},
        json={
            "from": cfg["from_email"],
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        },
        timeout=_HTTP_TIMEOUT,
    )
    if not resp.ok:
        raise RuntimeError(f"Resend HTTP {resp.status_code}: {resp.text[:300]}")


def _enviar_correo(
    modo: str,
    cfg: dict[str, Any],
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> None:
    if modo == "smtp":
        _enviar_smtp(cfg, to_email, subject, html_body, text_body)
    elif modo == "resend":
        _enviar_resend(cfg, to_email, subject, html_body, text_body)
    else:
        raise RuntimeError("No hay transporte de correo configurado (SMTP_USER/SMTP_PASSWORD ni RESEND_API_KEY).")


def main() -> int:
    parser = argparse.ArgumentParser(description="Motor 24/7 de alertas por correo de StockLab.")
    parser.add_argument("--dry-run", action="store_true", help="Evalúa y muestra avisos sin enviar correos ni escribir log")
    parser.add_argument("--force", action="store_true", help="Ignora la ventana de horario BME (útil para pruebas)")
    parser.add_argument("--resumen-diario", action="store_true", help="Envía resumen diario al cierre BME")
    parser.add_argument("--test-email", action="store_true", help="Envía un correo de prueba de conectividad sin escribir en el log anti-spam")
    parser.add_argument("--to-email", default="", help="Destinatario concreto opcional para usar con --test-email")
    args = parser.parse_args()

    ahora_mad = dt.datetime.now(_MADRID_TZ)
    hoy_iso = ahora_mad.date().isoformat()

    if not args.force and not args.resumen_diario and not args.test_email and not _en_horario_bme(ahora_mad):
        print(f"[SKIP] Fuera de horario BME ({ahora_mad.strftime('%Y-%m-%d %H:%M %Z')}).")
        return 0

    sb_url = _env("SUPABASE_URL").rstrip("/")
    sb_key = _env("SUPABASE_SERVICE_ROLE_KEY")
    app_url = _env("APP_PUBLIC_URL", "https://stock-lab.app").rstrip("/")
    if not app_url.endswith("/terminal"):
        app_url = f"{app_url}/terminal/"
    modo_mail, mail_cfg = _resolver_transporte()

    if modo_mail == "smtp":
        p_len = len(str(mail_cfg.get("password") or ""))
        u_ok = "@" in str(mail_cfg.get("user") or "")
        print(
            f"[INFO] Transporte de correo: SMTP ({mail_cfg['host']}:{mail_cfg['port']}) "
            f"| Remitente: {mail_cfg['from_email']} | user_email_ok={u_ok} | pass_len={p_len}"
        )
    elif modo_mail == "resend":
        print(f"[INFO] Transporte de correo: Resend API | Remitente: {mail_cfg['from_email']}")
    else:
        print("[WARN] Sin transporte de correo configurado (define SMTP_USER+SMTP_PASSWORD o RESEND_API_KEY).")

    # Prueba directa a un destinatario concreto (útil para verificar envío multiusuario a cualquier correo)
    target_direct = (args.to_email or "").strip()
    if args.test_email and target_direct:
        if "@" not in target_direct:
            print(f"[ERROR] Dirección de prueba inválida: {target_direct}")
            return 1
        avisos_test = [{
            "ticker": "TEST",
            "tipo_alerta": "test",
            "bloque": "Prueba Multiusuario · Sistema Activo",
            "nivel": "positiva",
            "titulo": "Alertas automáticas de StockLab conectadas correctamente",
            "detalle": (
                f"Envío verificado mediante {modo_mail.upper()} hacia cualquier destinatario. "
                "El motor 24/7 de StockLab está listo para todos los usuarios."
            ),
        }]
        subject = f"StockLab · Confirmación de alertas multiusuario ({hoy_iso})"
        html_body = _render_email_html("inversor", avisos_test, app_url, es_resumen=False)
        text_body = _render_email_text("inversor", avisos_test, app_url, es_resumen=False)
        if args.dry_run:
            print(f"[DRY-RUN] -> {target_direct} | {subject}")
            return 0
        if modo_mail == "none":
            print("[ERROR] Falta configurar SMTP_USER/SMTP_PASSWORD o RESEND_API_KEY.")
            return 1
        _enviar_correo(modo_mail, mail_cfg, target_direct, subject, html_body, text_body)
        print(f"[SENT] {target_direct} | {subject}")
        return 0

    if not sb_url or not sb_key:
        print("[SKIP] Faltan SUPABASE_URL y/o SUPABASE_SERVICE_ROLE_KEY.")
        return 0

    prefs = _sb_get(sb_url, sb_key, "preferencias_alertas", {"email_activo": "eq.true"})
    if not prefs:
        print("[OK] Sin usuarios con alertas por correo activadas.")
        return 0

    profiles = {
        p["id"]: p
        for p in _sb_get(sb_url, sb_key, "profiles", {"select": "id,email,full_name"})
    }
    all_wl = _sb_get(sb_url, sb_key, "watchlist", {"select": "*"})
    all_cart = _sb_get(sb_url, sb_key, "cartera", {"select": "*"})
    sent_today = _sb_get(
        sb_url, sb_key, "alertas_enviadas_log",
        {"fecha_dia": f"eq.{hoy_iso}", "select": "user_id,ticker,tipo_alerta,enviado_at"},
    )
    enviados_set = {
        (r["user_id"], str(r["ticker"]).upper(), str(r["tipo_alerta"]))
        for r in sent_today
    }
    user_alert_counts, global_sent_today = _contar_cuotas_hoy(sent_today)

    try:
        max_user_day = max(1, int(_env("MAX_ALERT_EMAILS_USER_DAY", str(_DEFAULT_MAX_ALERT_EMAILS_USER_DAY))))
    except ValueError:
        max_user_day = _DEFAULT_MAX_ALERT_EMAILS_USER_DAY
    try:
        max_global_day = max(1, int(_env("MAX_EMAILS_GLOBAL_DAY", str(_DEFAULT_MAX_EMAILS_GLOBAL_DAY))))
    except ValueError:
        max_global_day = _DEFAULT_MAX_EMAILS_GLOBAL_DAY

    # Unir todos los tickers necesarios y descargar precios 1 única vez
    tickers_unicos: set[str] = set()
    for w in all_wl:
        if w.get("ticker"):
            tickers_unicos.add(str(w["ticker"]).strip().upper())
    for c in all_cart:
        if c.get("ticker"):
            tickers_unicos.add(str(c["ticker"]).strip().upper())

    precios = _descargar_precios(tickers_unicos)
    print(
        f"[INFO] Precios descargados: {len(precios)}/{len(tickers_unicos)} tickers | "
        f"Usuarios activos: {len(prefs)} | Cuota global hoy: {global_sent_today}/{max_global_day} "
        f"(máx. {max_user_day} alertas + 1 resumen/usuario)"
    )

    correos_enviados = 0
    for pref in prefs:
        if not args.test_email and global_sent_today >= max_global_day:
            print(f"[QUOTA] Techo global diario alcanzado ({global_sent_today}/{max_global_day}); deteniendo envíos hasta mañana.")
            break

        uid = pref["user_id"]
        prof = profiles.get(uid, {})
        to_email = (pref.get("email_destino") or prof.get("email") or "").strip()
        if not to_email or "@" not in to_email:
            continue

        wl_u = [w for w in all_wl if w.get("user_id") == uid]
        cart_u = [c for c in all_cart if c.get("user_id") == uid]

        if args.test_email:
            avisos_test = [{
                "ticker": "TEST",
                "tipo_alerta": "test",
                "bloque": "Prueba de Conexión · Sistema Activo",
                "nivel": "positiva",
                "titulo": "Alertas automáticas de StockLab conectadas correctamente",
                "detalle": (
                    f"Tu motor 24/7 está operativo en la nube. "
                    f"Actualmente vigilando {len(wl_u)} valor(es) en Watchlist y {len(_calcular_posiciones_abiertas_usuario(cart_u))} posición(es) abierta(s) en cartera."
                ),
            }]
            subject = f"StockLab · Confirmación de alertas activas ({hoy_iso})"
            html_body = _render_email_html(prof.get("full_name", ""), avisos_test, app_url, es_resumen=False)
            text_body = _render_email_text(prof.get("full_name", ""), avisos_test, app_url, es_resumen=False)
            log_rows = []
        elif args.resumen_diario:
            if not pref.get("resumen_diario"):
                continue
            if (uid, "RESUMEN", "resumen_diario") in enviados_set:
                continue
            avisos_raw = _evaluar_alertas_usuario(pref, wl_u, cart_u, precios)
            if not avisos_raw:
                avisos_raw = [{
                    "ticker": "RESUMEN",
                    "tipo_alerta": "resumen_diario",
                    "bloque": "Resumen de Cierre",
                    "nivel": "aviso",
                    "titulo": "Todas tus posiciones y watchlist bajo control",
                    "detalle": f"Hoy no se ha disparado ningún umbral. Activos en Watchlist: {len(wl_u)}.",
                }]
            subject = f"StockLab · Resumen de cierre ({hoy_iso})"
            html_body = _render_email_html(prof.get("full_name", ""), avisos_raw, app_url, es_resumen=True)
            text_body = _render_email_text(prof.get("full_name", ""), avisos_raw, app_url, es_resumen=True)
            log_rows = [{"user_id": uid, "ticker": "RESUMEN", "tipo_alerta": "resumen_diario", "fecha_dia": hoy_iso, "detalle": subject}]
        else:
            usados_u = user_alert_counts.get(uid, 0)
            if usados_u >= max_user_day:
                print(f"[QUOTA] {to_email} alcanzó el máximo diario de alertas ({usados_u}/{max_user_day}).")
                continue

            avisos_all = _evaluar_alertas_usuario(pref, wl_u, cart_u, precios)
            avisos_nuevos = [
                a for a in avisos_all
                if (uid, a["ticker"].upper(), a["tipo_alerta"]) not in enviados_set
            ]
            if not avisos_nuevos:
                continue

            # Reserva del último correo diario del usuario (el 6.º de 6) para alertas críticas u objetivos alcanzados
            if usados_u == max_user_day - 1 and not any(_es_alerta_prioritaria(a) for a in avisos_nuevos):
                print(
                    f"[QUOTA] {to_email} reserva su último cupo diario ({usados_u + 1}/{max_user_day}) "
                    "para alertas críticas u objetivos alcanzados."
                )
                continue

            subject = (
                f"StockLab · {avisos_nuevos[0]['titulo']}"
                if len(avisos_nuevos) == 1
                else f"StockLab · {len(avisos_nuevos)} alertas en tu cartera/watchlist"
            )
            html_body = _render_email_html(prof.get("full_name", ""), avisos_nuevos, app_url, es_resumen=False)
            text_body = _render_email_text(prof.get("full_name", ""), avisos_nuevos, app_url, es_resumen=False)
            log_rows = [
                {
                    "user_id": uid,
                    "ticker": a["ticker"].upper(),
                    "tipo_alerta": a["tipo_alerta"],
                    "fecha_dia": hoy_iso,
                    "detalle": a["titulo"][:240],
                }
                for a in avisos_nuevos
            ]

        if args.dry_run:
            print(f"[DRY-RUN] -> {to_email} | {subject} ({len(log_rows)} aviso(s))")
            continue

        if modo_mail == "none":
            print(f"[WARN] Falta transporte de correo (SMTP_USER/SMTP_PASSWORD o RESEND_API_KEY); omitiendo envío a {to_email}.")
            continue

        try:
            _enviar_correo(modo_mail, mail_cfg, to_email, subject, html_body, text_body)
            _sb_insert(sb_url, sb_key, "alertas_enviadas_log", log_rows)
            correos_enviados += 1
            global_sent_today += 1
            if not args.resumen_diario and not args.test_email:
                user_alert_counts[uid] = user_alert_counts.get(uid, 0) + 1
            print(f"[SENT] ({modo_mail.upper()}) {to_email} | {subject}")
        except Exception as e:
            print(f"[ERROR] Envío fallido a {to_email}: {e}")

    print(f"[OK] Proceso completado. Correos enviados: {correos_enviados}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
