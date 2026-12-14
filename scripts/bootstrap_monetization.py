"""
scripts/bootstrap_monetization.py — Bootstrap rápido de archivos raíz (ads.txt, robots.txt, sitemap.xml)
y meta tag de verificación de Google AdSense al arrancar el contenedor de Cloud Run.

Ejecución (~15 ms antes de `streamlit run`):
  1. Copia `static/robots.txt` y `static/sitemap.xml` al directorio estático raíz de
     Streamlit (Starlette los sirve directamente en `/robots.txt` y `/sitemap.xml`).
  2. Si la variable `ADSENSE_CLIENT_ID` (ej. `ca-pub-1234567890123456`) está definida:
       - Genera `/ads.txt` (en raíz y en `static/ads.txt`) con el formato oficial IAB:
         `google.com, pub-1234567890123456, DIRECT, f08c47fec0942fa0`
       - Inyecta `<meta name="google-adsense-account" content="ca-pub-...">` en el
         `<head>` de Streamlit `index.html`, `static/inicio.html` y `static/guia-bolsa-espanola.html`.
         (El meta tag verifica propiedad sin cargar scripts de anuncios ni generar tráfico
         en cuentas `sin_anuncios = True`.)
       - Si además `ADSENSE_VERIFY_SCRIPT=true`, añade el snippet oficial de revisión
         únicamente en las páginas editoriales estáticas (`inicio.html` y
         `guia-bolsa-espanola.html`), nunca en la app autenticada.
  3. Nunca lanza excepción fatal: cualquier fallo de permisos se registra y la app arranca igual.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

_DEFAULT_ADSENSE_CLIENT_ID = "ca-pub-8214309501209879"
_CLIENT_ID_RE = re.compile(r"^ca-pub-(\d{10,20})$")
_META_MARKER_RE = re.compile(
    r'\s*<meta\s+name="google-adsense-account"\s+content="[^"]*"\s*/?>',
    re.IGNORECASE,
)
_SCRIPT_MARKER_RE = re.compile(
    r'\s*<!-- sl-adsense-verify-start -->.*?<!-- sl-adsense-verify-end -->',
    re.DOTALL,
)


def _inject_head_tags(html_path: Path, client_id: str, include_script: bool = False) -> None:
    if not html_path.exists():
        return
    try:
        raw = html_path.read_text(encoding="utf-8")
        cleaned = _META_MARKER_RE.sub("", raw)
        cleaned = _SCRIPT_MARKER_RE.sub("", cleaned)

        injection = f'\n  <meta name="google-adsense-account" content="{client_id}" />'
        if include_script:
            injection += (
                "\n  <!-- sl-adsense-verify-start -->\n"
                f'  <script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={client_id}" '
                'crossorigin="anonymous"></script>\n'
                "  <!-- sl-adsense-verify-end -->"
            )

        if "</head>" in cleaned:
            updated = cleaned.replace("</head>", f"{injection}\n</head>", 1)
            if updated != raw:
                html_path.write_text(updated, encoding="utf-8")
    except Exception as exc:
        print(f"[BOOTSTRAP MONETIZATION WARN] No se pudo actualizar {html_path}: {exc}")


def main() -> int:
    app_root = Path(__file__).resolve().parent.parent
    app_static = app_root / "static"

    try:
        import streamlit
        st_static = Path(streamlit.__file__).resolve().parent / "static"
    except Exception as exc:
        print(f"[BOOTSTRAP MONETIZATION WARN] Streamlit static dir no localizado: {exc}")
        return 0

    # 1. Copiar robots.txt y sitemap.xml al root estático de Streamlit (/, /robots.txt, /sitemap.xml)
    for fname in ("robots.txt", "sitemap.xml", "ads.txt"):
        src = app_static / fname
        if src.exists() and st_static.is_dir():
            try:
                shutil.copyfile(src, st_static / fname)
            except Exception as exc:
                print(f"[BOOTSTRAP MONETIZATION WARN] No se pudo copiar {fname}: {exc}")

    # 2. Generar ads.txt oficial e inyectar meta tag (usa ADSENSE_CLIENT_ID o el ID público oficial)
    client_id = (os.getenv("ADSENSE_CLIENT_ID") or _DEFAULT_ADSENSE_CLIENT_ID).strip()
    m = _CLIENT_ID_RE.match(client_id)
    if m:
        pub_num = m.group(1)
        ads_txt_content = f"google.com, pub-{pub_num}, DIRECT, f08c47fec0942fa0\n"
        for target in (st_static / "ads.txt", app_static / "ads.txt"):
            try:
                target.write_text(ads_txt_content, encoding="utf-8")
            except Exception as exc:
                print(f"[BOOTSTRAP MONETIZATION WARN] No se pudo escribir {target}: {exc}")

        verify_script = (os.getenv("ADSENSE_VERIFY_SCRIPT") or "").strip().lower() in (
            "1", "true", "yes", "on"
        )
        # En la app principal (index.html) SOLO el <meta> de verificación (0 JS para cuentas sin_anuncios)
        _inject_head_tags(st_static / "index.html", client_id, include_script=False)
        # En páginas editoriales estáticas públicas, meta + script opcional si está en revisión
        for static_page in ("inicio.html", "guia-bolsa-espanola.html"):
            _inject_head_tags(app_static / static_page, client_id, include_script=verify_script)
        print(f"[BOOTSTRAP MONETIZATION OK] AdSense configurado (pub-{pub_num}, verify_script={verify_script})")
    else:
        print("[BOOTSTRAP MONETIZATION OK] robots.txt/sitemap.xml listos (ADSENSE_CLIENT_ID pendiente)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
