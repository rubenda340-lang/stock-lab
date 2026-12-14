-- =============================================================================
-- StockLab — Migración Fase 2 (Monetización + Modo sin_anuncios)
-- =============================================================================
-- Ejecutar UNA VEZ en: Supabase Dashboard -> SQL Editor -> New Query -> Run
--
-- Qué hace:
--   1. Añade `sin_anuncios BOOLEAN NOT NULL DEFAULT FALSE` a `public.profiles`.
--   2. Protege `sin_anuncios` y `plan` con un trigger BEFORE UPDATE para que
--      ningún usuario final pueda auto-concederse `sin_anuncios = TRUE` ni
--      subirse a `plan = 'admin'` vía API pública (solo SQL Editor / service_role).
--   3. Marca inmediatamente `rubenda340@gmail.com` como `plan = 'admin'` y
--      `sin_anuncios = TRUE`.
-- =============================================================================

ALTER TABLE public.profiles
    ADD COLUMN IF NOT EXISTS sin_anuncios BOOLEAN NOT NULL DEFAULT FALSE;

-- Protección contra auto-escalado de privilegios en `public.profiles`
CREATE OR REPLACE FUNCTION public.protect_profile_admin_fields()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    -- Solo aplica a llamadas autenticadas de usuarios finales (auth.uid() IS NOT NULL).
    -- SQL Editor y service_role tienen auth.uid() IS NULL y pueden editar libremente.
    IF auth.uid() IS NOT NULL THEN
        NEW.plan := OLD.plan;
        NEW.sin_anuncios := OLD.sin_anuncios;
    END IF;
    NEW.updated_at := NOW();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_protect_profile_admin_fields ON public.profiles;
CREATE TRIGGER trg_protect_profile_admin_fields
    BEFORE UPDATE ON public.profiles
    FOR EACH ROW EXECUTE FUNCTION public.protect_profile_admin_fields();

-- Marcar cuenta del propietario sin anuncios (regla de seguridad y uso personal)
UPDATE public.profiles
SET sin_anuncios = TRUE,
    plan = 'admin'
WHERE LOWER(email) = 'rubenda340@gmail.com';

-- =============================================================================
-- PLANTILLA PARA EXIMIR FAMILIARES, AMIGOS O EL FUTURO ROBOT DIARIO IA:
-- (Descomenta y sustituye los correos cuando quieras)
-- =============================================================================
-- UPDATE public.profiles
-- SET sin_anuncios = TRUE
-- WHERE LOWER(email) IN (
--     'familiar1@gmail.com',
--     'robot.stocklab@gmail.com'
-- );

-- Verificación rápida tras ejecutar:
SELECT email, plan, sin_anuncios FROM public.profiles ORDER BY created_at;
