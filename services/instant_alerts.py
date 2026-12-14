"""
services/instant_alerts.py — Alertas Instantáneas por Correo con Protección de Cuotas (3B)
===========================================================================================
Evalúa y envía avisos al instante (2-3 s, en hilo en segundo plano no bloqueante)
cuando un usuario autenticado:
  - Añade o actualiza un precio objetivo en Watchlist
  - Registra una operación en Cartera (Real o Simulada)
  - Activa o guarda sus preferencias en Mi Cuenta y Alertas
  - Pulsa «Enviar correo de prueba» (máx. 1/día por cuenta)

Seguridad y cuotas (100 % compartidas con `enviar_alertas.py` vía `alertas_enviadas_log`):
  - Máx. 6 correos de alerta al día por cuenta (último cupo reservado a críticas/alcanzadas)
  - Máx. 1 correo de prueba manual al día por cuenta (`tipo_alerta = "test_manual"`)
  - Máx. 420 correos globales al día entre todas las cuentas (protege Gmail 500/día)
  - Anti-duplicado estricto: si una alerta salta al instante, el cron programado NO la repite
  - Lock por usuario: impide envíos duplicados ante clics rápidos concurrentes
  - Nunca envía correos a dominios sintéticos de QA (`@stocklab.test`, `@example.com`)
  - Degradación limpia: si SMTP o SUPABASE_SERVICE_ROLE_KEY no están configurados, no falla ni bloquea.
"""

from __future__ import annotations

import datetime as dt
import os
import threading
from typing import Any
from zoneinfo import ZoneInfo

_MADRID_TZ = ZoneInfo("Europe/Madrid")
_USER_LOCKS_GUARD = threading.Lock()
_USER_LOCKS: dict[str, threading.Lock] = {}
_BLOCKED_TEST_DOMAINS = ("@stocklab.test", "@example.com", "@example.invalid", "@localhost")


def _get_user_lock(uid: str) -> threading.Lock:
    with _USER_LOCKS_GUARD:
        lock = _USER_LOCKS.get(uid)
        if lock is None:
            lock = threading.Lock()
            _USER_LOCKS[uid] = lock
        return lock


def _es_email_sintetico(email: str) -> bool:
    e = (email or "").strip().lower()
    return not e or "@" not in e or any(e.endswith(dom) for dom in _BLOCKED_TEST_DOMAINS)


def _resolver_entorno_alertas():
    """Devuelve (sb_url, sb_key, app_url, modo_mail, mail_cfg) desde enviar_alertas."""
    import enviar_alertas as ea

    sb_url = ea._env("SUPABASE_URL").rstrip("/")
    sb_key = ea._env("SUPABASE_SERVICE_ROLE_KEY")
    app_url = ea._env("APP_PUBLIC_URL", "https://stock-lab.app")
    modo_mail, mail_cfg = ea._resolver_transporte()
    return ea, sb_url, sb_key, app_url, modo_mail, mail_cfg


def alertas_instantaneas_disponibles() -> bool:
    """True si el servidor tiene transporte SMTP/Resend y credenciales admin de Supabase."""
    try:
        _, sb_url, sb_key, _, modo_mail, _ = _resolver_entorno_alertas()
        return bool(sb_url and sb_key and modo_mail != "none")
    except Exception:
        return False


def _leer_cuotas_limites(ea) -> tuple[int, int]:
    try:
        max_user = max(1, int(ea._env("MAX_ALERT_EMAILS_USER_DAY", str(ea._DEFAULT_MAX_ALERT_EMAILS_USER_DAY))))
    except ValueError:
        max_user = ea._DEFAULT_MAX_ALERT_EMAILS_USER_DAY
    try:
        max_global = max(1, int(ea._env("MAX_EMAILS_GLOBAL_DAY", str(ea._DEFAULT_MAX_EMAILS_GLOBAL_DAY))))
    except ValueError:
        max_global = ea._DEFAULT_MAX_EMAILS_GLOBAL_DAY
    return max_user, max_global


def enviar_correo_prueba_usuario(user: dict[str, Any], email_destino: str = "") -> tuple[bool, str]:
    """
    Envía un correo de prueba inmediato al usuario autenticado (síncrono, ~2 s).
    Protegido estrictamente por:
      - Máximo 1 correo de prueba al día por cuenta (persistido en `alertas_enviadas_log`)
      - Techo global diario (420/día) compartido con el motor programado
    """
    if not user or not user.get("id"):
        return False, "Debes iniciar sesión para enviar un correo de prueba."

    uid = str(user["id"])
    nombre = str(user.get("name") or "").strip()
    destino = (email_destino or user.get("email") or "").strip().lower()
    if _es_email_sintetico(destino):
        return False, "Introduce una dirección de correo válida para recibir la prueba."

    ea, sb_url, sb_key, app_url, modo_mail, mail_cfg = _resolver_entorno_alertas()
    if modo_mail == "none" or not sb_url or not sb_key:
        return (
            False,
            "El envío instantáneo desde la web aún no está activado en el servidor "
            "(faltan SMTP_USER, SMTP_PASSWORD o SUPABASE_SERVICE_ROLE_KEY en Cloud Run).",
        )

    hoy_iso = dt.datetime.now(_MADRID_TZ).date().isoformat()
    _, max_global_day = _leer_cuotas_limites(ea)

    lock = _get_user_lock(uid)
    if not lock.acquire(timeout=8):
        return False, "Ya hay un envío en curso para tu cuenta. Inténtalo en unos segundos."

    try:
        sent_today = ea._sb_get(
            sb_url,
            sb_key,
            "alertas_enviadas_log",
            {"fecha_dia": f"eq.{hoy_iso}", "select": "user_id,ticker,tipo_alerta,enviado_at"},
        )
        enviados_set = {
            (str(r.get("user_id")), str(r.get("ticker") or "").upper(), str(r.get("tipo_alerta") or ""))
            for r in sent_today
        }
        _, global_sent_today = ea._contar_cuotas_hoy(sent_today)

        if (uid, "TEST", "test_manual") in enviados_set:
            return (
                False,
                "Ya has enviado el correo de prueba de hoy (límite: 1 al día por cuenta para proteger la cuota).",
            )

        if global_sent_today >= max_global_day:
            return (
                False,
                "Se ha alcanzado el techo diario global de envíos del servidor. Se reactivará mañana a las 00:00.",
            )

        wl_u = ea._sb_get(sb_url, sb_key, "watchlist", {"user_id": f"eq.{uid}", "select": "ticker"})
        cart_u = ea._sb_get(sb_url, sb_key, "cartera", {"user_id": f"eq.{uid}", "select": "*"})
        n_pos = len(ea._calcular_posiciones_abiertas_usuario(cart_u))

        avisos_test = [{
            "ticker": "TEST",
            "tipo_alerta": "test_manual",
            "bloque": "Prueba de Conexión · Sistema Activo",
            "nivel": "positiva",
            "titulo": "Alertas automáticas de StockLab conectadas correctamente",
            "detalle": (
                f"Confirmación enviada a {destino}. Actualmente vigilamos {len(wl_u)} valor(es) "
                f"en tu Watchlist y {n_pos} posición(es) abierta(s) en Cartera. "
                "Cuando una regla se cumpla, recibirás un aviso aquí (máx. 6 alertas/día por cuenta)."
            ),
        }]
        subject = f"StockLab · Confirmación de alertas activas ({hoy_iso})"
        html_body = ea._render_email_html(nombre, avisos_test, app_url, es_resumen=False)
        text_body = ea._render_email_text(nombre, avisos_test, app_url, es_resumen=False)

        ea._enviar_correo(modo_mail, mail_cfg, destino, subject, html_body, text_body)
        ea._sb_insert(
            sb_url,
            sb_key,
            "alertas_enviadas_log",
            [{
                "user_id": uid,
                "ticker": "TEST",
                "tipo_alerta": "test_manual",
                "fecha_dia": hoy_iso,
                "detalle": subject[:240],
            }],
        )
        return True, f"Correo de prueba enviado a {destino}. Revisa tu bandeja de entrada (o Spam)."
    except Exception as exc:
        return False, f"No se pudo enviar el correo de prueba: {exc}"
    finally:
        lock.release()


def evaluar_alertas_instantaneas_usuario(
    user_snapshot: dict[str, Any],
    solo_tickers: list[str] | None = None,
    precios_hint: dict[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """
    Evalúa las reglas de alertas del usuario y envía correo al instante si hay avisos nuevos
    no enviados hoy, respetando estrictamente cuotas por usuario (6/día), reserva del último cupo
    y techo global (420/día). Se invoca habitualmente en hilo daemon.
    """
    uid = str((user_snapshot or {}).get("id") or "").strip()
    if not uid:
        return {"status": "skip_no_user", "sent": 0}

    email_user = str((user_snapshot or {}).get("email") or "").strip().lower()
    nombre = str((user_snapshot or {}).get("name") or "").strip()
    if _es_email_sintetico(email_user):
        return {"status": "skip_synthetic", "sent": 0}

    ea, sb_url, sb_key, app_url, modo_mail, mail_cfg = _resolver_entorno_alertas()
    if modo_mail == "none" or not sb_url or not sb_key:
        return {"status": "skip_unconfigured", "sent": 0}

    hoy_iso = dt.datetime.now(_MADRID_TZ).date().isoformat()
    max_user_day, max_global_day = _leer_cuotas_limites(ea)
    filtro_tks = {str(t).strip().upper() for t in (solo_tickers or []) if str(t).strip()}

    lock = _get_user_lock(uid)
    with lock:
        try:
            prefs_rows = ea._sb_get(
                sb_url,
                sb_key,
                "preferencias_alertas",
                {"user_id": f"eq.{uid}", "limit": 1},
            )
            if not prefs_rows:
                return {"status": "skip_no_prefs", "sent": 0}
            pref = prefs_rows[0]
            if not pref.get("email_activo"):
                return {"status": "skip_disabled", "sent": 0}

            to_email = (pref.get("email_destino") or email_user).strip().lower()
            if _es_email_sintetico(to_email):
                return {"status": "skip_invalid_email", "sent": 0}

            sent_today = ea._sb_get(
                sb_url,
                sb_key,
                "alertas_enviadas_log",
                {"fecha_dia": f"eq.{hoy_iso}", "select": "user_id,ticker,tipo_alerta,enviado_at"},
            )
            enviados_set = {
                (str(r.get("user_id")), str(r.get("ticker") or "").upper(), str(r.get("tipo_alerta") or ""))
                for r in sent_today
            }
            user_alert_counts, global_sent_today = ea._contar_cuotas_hoy(sent_today)

            if global_sent_today >= max_global_day:
                return {"status": "quota_global", "sent": 0}

            usados_u = user_alert_counts.get(uid, 0)
            if usados_u >= max_user_day:
                return {"status": "quota_user", "sent": 0}

            wl_u = ea._sb_get(sb_url, sb_key, "watchlist", {"user_id": f"eq.{uid}", "select": "*"})
            cart_u = ea._sb_get(sb_url, sb_key, "cartera", {"user_id": f"eq.{uid}", "select": "*"})

            if filtro_tks:
                wl_eval = [w for w in wl_u if str(w.get("ticker") or "").strip().upper() in filtro_tks]
                cart_eval = [c for c in cart_u if str(c.get("ticker") or "").strip().upper() in filtro_tks]
            else:
                wl_eval = wl_u
                cart_eval = cart_u

            tickers_req: set[str] = set()
            for w in wl_eval:
                if w.get("ticker"):
                    tickers_req.add(str(w["ticker"]).strip().upper())
            for c in cart_eval:
                if c.get("ticker"):
                    tickers_req.add(str(c["ticker"]).strip().upper())

            if not tickers_req:
                return {"status": "no_tickers", "sent": 0}

            precios: dict[str, tuple[float, float]] = {}
            if precios_hint:
                for tk, pv in precios_hint.items():
                    tk_u = str(tk).strip().upper()
                    if tk_u in tickers_req and pv and pv[0] and float(pv[0]) > 0:
                        precios[tk_u] = (float(pv[0]), float(pv[1] or 0.0))

            faltantes = tickers_req - set(precios.keys())
            if faltantes:
                precios.update(ea._descargar_precios(faltantes))

            avisos_all = ea._evaluar_alertas_usuario(pref, wl_eval, cart_eval, precios)
            avisos_nuevos = [
                a for a in avisos_all
                if (uid, str(a["ticker"]).upper(), str(a["tipo_alerta"])) not in enviados_set
            ]
            if not avisos_nuevos:
                return {"status": "no_new_alerts", "sent": 0}

            # Reserva del último correo diario del usuario (el 6.º de 6) para alertas críticas/alcanzadas
            if usados_u == max_user_day - 1 and not any(ea._es_alerta_prioritaria(a) for a in avisos_nuevos):
                return {"status": "quota_last_slot_reserved", "sent": 0}

            subject = (
                f"StockLab · {avisos_nuevos[0]['titulo']}"
                if len(avisos_nuevos) == 1
                else f"StockLab · {len(avisos_nuevos)} alertas en tu cartera/watchlist"
            )
            html_body = ea._render_email_html(nombre, avisos_nuevos, app_url, es_resumen=False)
            text_body = ea._render_email_text(nombre, avisos_nuevos, app_url, es_resumen=False)
            log_rows = [
                {
                    "user_id": uid,
                    "ticker": str(a["ticker"]).upper(),
                    "tipo_alerta": str(a["tipo_alerta"]),
                    "fecha_dia": hoy_iso,
                    "detalle": str(a["titulo"])[:240],
                }
                for a in avisos_nuevos
            ]

            ea._enviar_correo(modo_mail, mail_cfg, to_email, subject, html_body, text_body)
            ea._sb_insert(sb_url, sb_key, "alertas_enviadas_log", log_rows)
            print(f"[INSTANT ALERT SENT] ({modo_mail.upper()}) {to_email} | {subject}")
            return {"status": "sent", "sent": 1, "count_avisos": len(avisos_nuevos)}
        except Exception as exc:
            print(f"[INSTANT ALERT ERROR] uid={uid[:8]}: {exc}")
            return {"status": "error", "sent": 0, "error": str(exc)}


def disparar_evaluacion_instantanea_usuario(
    user: dict[str, Any] | None,
    solo_tickers: list[str] | None = None,
    precios_hint: dict[str, tuple[float, float]] | None = None,
) -> bool:
    """
    Lanza `evaluar_alertas_instantaneas_usuario` en un hilo daemon sin bloquear la UI (0 ms).
    Requiere pasar el dict `user` ya leído en el hilo principal (nunca lee st.session_state).
    """
    if not user or not user.get("id"):
        return False
    email_u = str(user.get("email") or "").strip().lower()
    if _es_email_sintetico(email_u):
        return False
    if not alertas_instantaneas_disponibles():
        return False

    snapshot = {
        "id": str(user["id"]),
        "email": email_u,
        "name": str(user.get("name") or "").strip(),
    }
    tks = list(solo_tickers) if solo_tickers else None
    hints = dict(precios_hint) if precios_hint else None

    threading.Thread(
        target=evaluar_alertas_instantaneas_usuario,
        args=(snapshot, tks, hints),
        name=f"stocklab-instant-alert-{snapshot['id'][:8]}",
        daemon=True,
    ).start()
    return True
