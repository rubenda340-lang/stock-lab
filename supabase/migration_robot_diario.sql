-- =============================================================================
-- StockLab — Migración Fase 4: Robot Híbrido Diario de Simulación y Auditoría
-- =============================================================================
-- Ejecutar UNA VEZ en: Supabase Dashboard -> SQL Editor -> New Query -> Run
--
-- Crea las 4 tablas de «Caja Negra» del Robot (RLS estricto activado):
--   1. public.robot_temporadas       — Control de cada lanzada/temporada (T1, T2...)
--   2. public.robot_posiciones_plan  — Estado vivo de stops, objetivos y trailing
--   3. public.robot_operaciones_log  — Historial inmutable con indicadores y tesis Gemini
--   4. public.robot_diario           — Fotografía de cada pasada (09:45 y 16:50)
--
-- Seguridad RLS:
--   - Usuarios anónimos y normales: 0 acceso (bloqueado por RLS).
--   - Robot (GitHub Actions con service_role): lectura/escritura completa.
--   - Propietario admin (profiles.plan = 'admin'): lectura permitida.
-- =============================================================================

-- ── 1. Temporadas / Lanzadas del Robot (cada 2–3 meses) ─────────────────────
CREATE TABLE IF NOT EXISTS public.robot_temporadas (
    id                 TEXT PRIMARY KEY,                  -- Ej. 'T1'
    version_robot      TEXT NOT NULL DEFAULT 'v1.0',
    nombre             TEXT NOT NULL,
    estado             TEXT NOT NULL DEFAULT 'ACTIVA'
                       CHECK (estado IN ('PREPARACION', 'ACTIVA', 'CERRADA')),
    robot_user_id      UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    tipo_cartera       TEXT NOT NULL DEFAULT 'SIMULADA' CHECK (tipo_cartera IN ('SIMULADA', 'REAL')),
    broker_profile     TEXT NOT NULL DEFAULT 'XTB',
    capital_inicial    DOUBLE PRECISION NOT NULL DEFAULT 2000.0 CHECK (capital_inicial > 0),
    ibex_inicial       DOUBLE PRECISION,
    fecha_inicio       DATE NOT NULL DEFAULT CURRENT_DATE,
    fecha_fin          DATE,
    config_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    conclusiones_cierre TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.robot_temporadas ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "robot_temporadas_admin_read" ON public.robot_temporadas;
CREATE POLICY "robot_temporadas_admin_read" ON public.robot_temporadas
    FOR SELECT USING (
        EXISTS (
            SELECT 1 FROM public.profiles p
            WHERE p.id = auth.uid() AND p.plan = 'admin'
        )
    );

-- ── 2. Plan activo de posiciones abiertas (Stops, Objetivos, Trailing) ──────
CREATE TABLE IF NOT EXISTS public.robot_posiciones_plan (
    id                        BIGSERIAL PRIMARY KEY,
    temporada_id              TEXT NOT NULL REFERENCES public.robot_temporadas(id) ON DELETE CASCADE,
    robot_user_id             UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    ticker                    TEXT NOT NULL,
    empresa_nombre            TEXT NOT NULL,
    sector                    TEXT,
    fecha_entrada             DATE NOT NULL,
    precio_entrada            DOUBLE PRECISION NOT NULL CHECK (precio_entrada > 0),
    acciones                  DOUBLE PRECISION NOT NULL CHECK (acciones > 0),
    coste_total_con_comision  DOUBLE PRECISION NOT NULL CHECK (coste_total_con_comision > 0),
    comision_entrada          DOUBLE PRECISION NOT NULL DEFAULT 0,
    tasa_tobin_entrada        DOUBLE PRECISION NOT NULL DEFAULT 0,
    stop_inicial              DOUBLE PRECISION NOT NULL CHECK (stop_inicial > 0),
    stop_actual               DOUBLE PRECISION NOT NULL CHECK (stop_actual > 0),
    objetivo_actual           DOUBLE PRECISION NOT NULL CHECK (objetivo_actual > 0),
    max_precio_visto          DOUBLE PRECISION NOT NULL CHECK (max_precio_visto > 0),
    trailing_activo           BOOLEAN NOT NULL DEFAULT FALSE,
    confianza_entrada         DOUBLE PRECISION,
    tesis_entrada             TEXT,
    indicadores_entrada_json  JSONB NOT NULL DEFAULT '{}'::jsonb,
    estado                    TEXT NOT NULL DEFAULT 'ABIERTA' CHECK (estado IN ('ABIERTA', 'CERRADA')),
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_robot_plan_abiertas
    ON public.robot_posiciones_plan (temporada_id, estado, ticker);

ALTER TABLE public.robot_posiciones_plan ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "robot_posiciones_plan_admin_read" ON public.robot_posiciones_plan;
CREATE POLICY "robot_posiciones_plan_admin_read" ON public.robot_posiciones_plan
    FOR SELECT USING (
        EXISTS (
            SELECT 1 FROM public.profiles p
            WHERE p.id = auth.uid() AND p.plan = 'admin'
        )
    );

-- ── 3. Log inmutable de operaciones («Caja Negra» para re-entrenamiento) ────
CREATE TABLE IF NOT EXISTS public.robot_operaciones_log (
    id                        BIGSERIAL PRIMARY KEY,
    temporada_id              TEXT NOT NULL REFERENCES public.robot_temporadas(id) ON DELETE CASCADE,
    robot_user_id             UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    fecha                     DATE NOT NULL,
    turno                     TEXT NOT NULL CHECK (turno IN ('MANANA', 'TARDE', 'MANUAL')),
    ticker                    TEXT NOT NULL,
    empresa_nombre            TEXT NOT NULL,
    sector                    TEXT,
    accion                    TEXT NOT NULL CHECK (accion IN ('COMPRA', 'VENTA')),
    acciones                  DOUBLE PRECISION NOT NULL CHECK (acciones > 0),
    precio                    DOUBLE PRECISION NOT NULL CHECK (precio > 0),
    importe_bruto             DOUBLE PRECISION NOT NULL DEFAULT 0,
    comision_broker           DOUBLE PRECISION NOT NULL DEFAULT 0,
    tasa_tobin                DOUBLE PRECISION NOT NULL DEFAULT 0,
    coste_total_tx            DOUBLE PRECISION NOT NULL DEFAULT 0,
    stop_fijado               DOUBLE PRECISION,
    objetivo_fijado           DOUBLE PRECISION,
    pnl_bruto_eur             DOUBLE PRECISION,
    pnl_neto_eur              DOUBLE PRECISION,
    pnl_neto_pct              DOUBLE PRECISION,
    dias_mantenida            INTEGER,
    motivo_tecnico            TEXT,
    tesis_gemini              TEXT,
    fuentes_web_json          JSONB NOT NULL DEFAULT '[]'::jsonb,
    indicadores_entrada_json  JSONB NOT NULL DEFAULT '{}'::jsonb,
    indicadores_salida_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    ibex_nivel                DOUBLE PRECISION,
    ibex_pct_periodo          DOUBLE PRECISION,
    dry_run                   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_robot_ops_temp_fecha
    ON public.robot_operaciones_log (temporada_id, fecha DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_robot_ops_ticker_accion
    ON public.robot_operaciones_log (robot_user_id, ticker, accion, fecha DESC);

ALTER TABLE public.robot_operaciones_log ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "robot_ops_log_admin_read" ON public.robot_operaciones_log;
CREATE POLICY "robot_ops_log_admin_read" ON public.robot_operaciones_log
    FOR SELECT USING (
        EXISTS (
            SELECT 1 FROM public.profiles p
            WHERE p.id = auth.uid() AND p.plan = 'admin'
        )
    );

-- ── 4. Diario de ejecuciones (09:45 y 16:50 L–V + Benchmark IBEX 35) ────────
CREATE TABLE IF NOT EXISTS public.robot_diario (
    id                        BIGSERIAL PRIMARY KEY,
    temporada_id              TEXT NOT NULL REFERENCES public.robot_temporadas(id) ON DELETE CASCADE,
    robot_user_id             UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    fecha                     DATE NOT NULL,
    turno                     TEXT NOT NULL CHECK (turno IN ('MANANA', 'TARDE', 'MANUAL')),
    patrimonio_total          DOUBLE PRECISION NOT NULL DEFAULT 0,
    liquidez                  DOUBLE PRECISION NOT NULL DEFAULT 0,
    capital_invertido         DOUBLE PRECISION NOT NULL DEFAULT 0,
    num_posiciones            INTEGER NOT NULL DEFAULT 0,
    pnl_acumulado_eur         DOUBLE PRECISION NOT NULL DEFAULT 0,
    pnl_acumulado_pct         DOUBLE PRECISION NOT NULL DEFAULT 0,
    ibex_nivel                DOUBLE PRECISION,
    ibex_pct_desde_inicio     DOUBLE PRECISION,
    alfa_vs_ibex_pct          DOUBLE PRECISION,
    amplitud_bme_json         JSONB NOT NULL DEFAULT '{}'::jsonb,
    acciones_realizadas_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    candidatas_evaluadas_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    resumen_gemini            TEXT,
    anomalias_stocklab_json   JSONB NOT NULL DEFAULT '[]'::jsonb,
    modelo_gemini             TEXT,
    correo_enviado            BOOLEAN NOT NULL DEFAULT FALSE,
    dry_run                   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (temporada_id, fecha, turno, dry_run)
);

CREATE INDEX IF NOT EXISTS idx_robot_diario_temp_fecha
    ON public.robot_diario (temporada_id, fecha DESC, created_at DESC);

ALTER TABLE public.robot_diario ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "robot_diario_admin_read" ON public.robot_diario;
CREATE POLICY "robot_diario_admin_read" ON public.robot_diario
    FOR SELECT USING (
        EXISTS (
            SELECT 1 FROM public.profiles p
            WHERE p.id = auth.uid() AND p.plan = 'admin'
        )
    );

-- Verificación rápida tras ejecutar:
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public' AND table_name LIKE 'robot_%'
ORDER BY table_name;
