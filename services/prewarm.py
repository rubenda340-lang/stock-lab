"""
StockLab — Pre-warming Global del Ecosistema (Paralelo + Segundo Plano)
=======================================================================
Calienta todas las cachés compartidas (@st.cache_data) con arquitectura en 2 niveles:

  - Nivel 1 (crítico para Dashboard y Ranking, en paralelo):
      1. Lote de precios OHLCV 1y (`get_price_batch`, 5 min TTL)
      2. Fundamentales BME en paralelo (`cargar_todos_los_fundamentales_en_paralelo`, 12 h TTL)
      3. Índice IBEX 35 (`get_price_history` 6M + `get_stock_data`, 5 min TTL)
      4. Eventos corporativos (`sincronizar_eventos_db`, 1 sync/día)
      5. Tickers personales del usuario (Watchlist + Cartera, extraídos en el hilo principal)
      6. Agregados en memoria: Pulso del Mercado y Ranking procesado (~0.4 s)
         (`obtener_variaciones_rapidas` solo se invoca como fallback si Pulso falla)

  - Nivel 2 (no bloqueante, hilo daemon único protegido por lock):
      - Área IA (`precargar_ia`: Radar, fundamentales en disco, histórico 3y/6y,
        tablas de tracking y catch-up diario con cooldown 30 min / 18:30 CET).

  - Guarda global de frescura (`esta_ecosistema_caliente`, 4 min):
      - Al pulsar F5 o entrar un segundo usuario mientras las cachés del servidor
        están calientes, evita mostrar la pantalla de espera completa y solo
        sincroniza los tickers propios del usuario actual (~0.1-0.5 s).

Seguridad:
  - No modifica contratos existentes: solo llama a funciones públicas ya cacheadas.
  - Todas las lecturas dependientes de sesión/usuario (Supabase RLS) se ejecutan
    estrictamente en el hilo principal antes de lanzar hilos de trabajo.
  - Cada paso está envuelto en try/except: un fallo parcial NO impide el arranque.
"""

import concurrent.futures
import threading
import time
import streamlit as st


_TIER1_LOCK = threading.Lock()
_LAST_TIER1_TS: float = 0.0
_TIER1_WARM_TTL_S: float = 240.0  # 4 min (dentro del TTL de 5 min de cotizaciones)

_BG_IA_LOCK = threading.Lock()
_BG_IA_RUNNING: bool = False
_LAST_IA_TS: float = 0.0
_IA_WARM_TTL_S: float = 240.0


def esta_ecosistema_caliente() -> bool:
    """True si las cachés globales de Nivel 1 del servidor están frescas (< 4 min)."""
    return _LAST_TIER1_TS > 0.0 and (time.monotonic() - _LAST_TIER1_TS) < _TIER1_WARM_TTL_S


def _extraer_tickers_usuario():
    """
    Lee en el hilo principal (con ScriptRunContext / auth_user activo) los tickers
    de Watchlist y Cartera del usuario actual. Nunca toca hilos secundarios.
    """
    try:
        from services.auth_service import is_guest_mode
        if is_guest_mode():
            return [], [], {}, []
    except Exception:
        pass

    wl_tickers = []
    try:
        from database import obtener_watchlist
        df_wl = obtener_watchlist()
        if df_wl is not None and not df_wl.empty and "ticker" in df_wl.columns:
            wl_tickers = list({
                str(t).strip().upper()
                for t in df_wl["ticker"].dropna().tolist()
                if str(t).strip()
            })
    except Exception:
        wl_tickers = []

    listas_por_tipo = {}
    cart_tickers_set = set()
    real_tickers = []
    try:
        from database.cartera import calcular_posiciones_abiertas_filtradas
        for tipo in ("SIMULADA", "REAL"):
            pos_tipo = calcular_posiciones_abiertas_filtradas(tipo) or []
            t_list = [
                str(p["ticker"]).strip().upper()
                for p in pos_tipo
                if p.get("ticker") and str(p["ticker"]).strip()
            ]
            if t_list:
                listas_por_tipo[tipo] = t_list
                cart_tickers_set.update(t_list)
                if tipo == "REAL":
                    real_tickers = t_list
    except Exception:
        pass

    event_tickers = list(set(wl_tickers + real_tickers))
    return wl_tickers, list(cart_tickers_set), listas_por_tipo, event_tickers


def _calentar_tickers_usuario_paralelo(wl_tickers, cart_tickers, listas_por_tipo):
    """Calienta market_data.get_stock_data y batch de cartera para listas ya extraídas."""
    todos = list({t for t in (list(wl_tickers or []) + list(cart_tickers or [])) if t})
    if todos:
        try:
            import market_data

            def _fetch_one(ticker):
                try:
                    time.sleep(0.02)
                    market_data.get_stock_data(ticker)
                except Exception:
                    pass

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(todos))) as executor:
                list(executor.map(_fetch_one, todos))
        except Exception:
            pass

    if listas_por_tipo:
        try:
            from database.cartera import obtener_precios_actuales_batch
            for t_list in listas_por_tipo.values():
                if t_list:
                    obtener_precios_actuales_batch(t_list)
        except Exception:
            pass


def _lanzar_prewarm_ia_background():
    """
    Lanza la precarga del área IA en un único hilo daemon en segundo plano.
    No bloquea la entrada al Dashboard y evita duplicar ejecuciones concurrentes.
    """
    global _BG_IA_RUNNING, _LAST_IA_TS

    now = time.monotonic()
    with _BG_IA_LOCK:
        if _BG_IA_RUNNING:
            return
        if _LAST_IA_TS > 0.0 and (now - _LAST_IA_TS) < _IA_WARM_TTL_S:
            return
        _BG_IA_RUNNING = True

    def _worker_ia():
        global _BG_IA_RUNNING, _LAST_IA_TS
        try:
            from views.ia import precargar_ia
            precargar_ia(incluir_llm_uso=False)
            with _BG_IA_LOCK:
                _LAST_IA_TS = time.monotonic()
        except Exception as e:
            print(f"[PREWARM IA BG ERROR] {e}")
        finally:
            with _BG_IA_LOCK:
                _BG_IA_RUNNING = False

    threading.Thread(
        target=_worker_ia,
        name="stocklab-prewarm-ia",
        daemon=True,
    ).start()


def precargar_datos_usuario_actual():
    """
    Ruta ultrarrápida cuando el ecosistema global ya está caliente (< 4 min):
    solo sincroniza los tickers personales del usuario actual (si tiene alguno
    fuera de caché) y asegura que la precarga en segundo plano de IA esté activa.
    """
    try:
        wl_tickers, cart_tickers, listas_por_tipo, _ = _extraer_tickers_usuario()
        if wl_tickers or cart_tickers:
            _calentar_tickers_usuario_paralelo(wl_tickers, cart_tickers, listas_por_tipo)
    except Exception:
        pass
    _lanzar_prewarm_ia_background()


def precargar_ecosistema_completo():
    """
    Orquesta la precarga global optimizada del ecosistema StockLab:
      - Nivel 1 en paralelo (precios, fundamentales, IBEX 35, eventos y tickers del usuario).
      - Agregados en memoria de Dashboard (Pulso) y Ranking.
      - Nivel 2 (IA) en segundo plano sin bloquear el arranque del Dashboard.
    """
    global _LAST_TIER1_TS

    # ── PASO 0 (hilo principal): leer tickers del catálogo y del usuario actual ──
    try:
        from database.connection import query_all
        empresas_rows = query_all(
            "SELECT ticker, mercado FROM empresas WHERE activa = 1 ORDER BY nombre"
        )
        tickers_bme = [emp["ticker"].strip().upper() for emp in empresas_rows] if empresas_rows else []
        mercados = list({emp["mercado"] for emp in empresas_rows if emp.get("mercado")})
    except Exception:
        tickers_bme = []
        mercados = ["BME"]

    if not tickers_bme:
        return  # Sin empresas, no hay nada que precargar

    wl_tickers, cart_tickers, listas_por_tipo, event_tickers = _extraer_tickers_usuario()

    # ── NIVEL 1 (protegido por lock para evitar descargas duplicadas en arranque frío concurrente) ──
    ya_caliente_al_entrar = False
    with _TIER1_LOCK:
        if esta_ecosistema_caliente():
            ya_caliente_al_entrar = True
        else:
            def _tarea_precios():
                try:
                    from services.data_provider import get_price_batch
                    get_price_batch(tuple(tickers_bme))
                except Exception:
                    pass

            def _tarea_fundamentales():
                try:
                    from views.ranking import cargar_todos_los_fundamentales_en_paralelo
                    cargar_todos_los_fundamentales_en_paralelo(tickers_bme)
                except Exception:
                    pass

            def _tarea_ibex():
                try:
                    import market_data
                    market_data.get_price_history("^IBEX", period="6mo", interval="1d")
                    market_data.get_stock_data("^IBEX")
                except Exception:
                    pass

            def _tarea_eventos():
                try:
                    from services.event_sync import sincronizar_eventos_db
                    sincronizar_eventos_db(extra_tickers=event_tickers)
                except Exception:
                    pass

            def _tarea_usuario():
                _calentar_tickers_usuario_paralelo(wl_tickers, cart_tickers, listas_por_tipo)

            # Lanzar las 5 tareas independientes en paralelo
            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
                futuros = [
                    executor.submit(_tarea_precios),
                    executor.submit(_tarea_fundamentales),
                    executor.submit(_tarea_ibex),
                    executor.submit(_tarea_eventos),
                    executor.submit(_tarea_usuario),
                ]
                for fut in concurrent.futures.as_completed(futuros):
                    try:
                        fut.result()
                    except Exception:
                        pass

            # Agregados en memoria (~0.4 s total: precios y fundamentales ya están cacheados)
            for m in (mercados or ["BME"]):
                pulso = []
                try:
                    from views.dashboard import obtener_datos_pulso_mercado
                    pulso = obtener_datos_pulso_mercado(m) or []
                except Exception:
                    pulso = []

                # Solo invocar variaciones rápidas como fallback si Pulso del Mercado vino vacío
                if not pulso:
                    try:
                        from views.dashboard import obtener_variaciones_rapidas
                        obtener_variaciones_rapidas(m)
                    except Exception:
                        pass

            try:
                from views.ranking import obtener_empresas_ranking_procesadas
                obtener_empresas_ranking_procesadas()
            except Exception:
                pass

            _LAST_TIER1_TS = time.monotonic()

    # Si otro usuario completó Nivel 1 mientras esperábamos el lock, calentar solo nuestros tickers
    if ya_caliente_al_entrar and (wl_tickers or cart_tickers):
        _calentar_tickers_usuario_paralelo(wl_tickers, cart_tickers, listas_por_tipo)

    # ── NIVEL 2 (no bloqueante): precarga silenciosa del área IA en segundo plano ──
    _lanzar_prewarm_ia_background()


def _precalentar_watchlist():
    """Pre-calienta la caché de market_data.get_stock_data para los tickers de la Watchlist."""
    try:
        from database import obtener_watchlist
        df_wl = obtener_watchlist()
        if df_wl is None or df_wl.empty:
            return
        tickers_wl = df_wl["ticker"].dropna().unique().tolist()
        _calentar_tickers_usuario_paralelo(tickers_wl, [], {})
    except Exception:
        pass


def _precalentar_cartera():
    """Pre-calienta la caché de market_data.get_stock_data para los tickers en cartera abierta."""
    try:
        _, cart_tickers, listas_por_tipo, _ = _extraer_tickers_usuario()
        _calentar_tickers_usuario_paralelo([], cart_tickers, listas_por_tipo)
    except Exception:
        pass


def _precalentar_ia():
    """Pre-calienta el área de Inteligencia Artificial (Radar Predictivo, Tracking, Asistente e Historial)."""
    try:
        from views.ia import precargar_ia
        precargar_ia()
    except Exception as e:
        print(f"[PREWARM IA ERROR] {e}")
