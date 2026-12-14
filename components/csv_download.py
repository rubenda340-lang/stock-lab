"""
components/csv_download.py — Botón de descarga CSV en cliente vía Blob (sin /media/ 404).

Evita los errores HTTP 404 del almacenamiento temporal `/media/*.csv` de Streamlit
en Google Cloud Run, evita bloqueos de Chrome a enlaces `data:` y no provoca reruns.
"""

from __future__ import annotations

import base64
import html as _html
import json as _json
import uuid
import streamlit as st


def render_csv_download_button(
    label: str,
    data: bytes | str,
    file_name: str,
    disabled: bool = False,
) -> None:
    """Renderiza un botón Obsidian-Neon de descarga directa CSV (UTF-8 con BOM)."""
    lbl_esc = _html.escape(str(label))
    btn_id = f"sl_csv_btn_{uuid.uuid4().hex[:10]}"

    icon_svg = (
        '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="7 10 12 15 17 10"/>'
        '<line x1="12" y1="15" x2="12" y2="3"/></svg>'
    )

    css = """
    <style>
        .sl-csv-dl-btn {
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            gap: 7px !important;
            width: 100% !important;
            min-height: 38px !important;
            padding: 0 14px !important;
            box-sizing: border-box !important;
            border-radius: 10px !important;
            background: linear-gradient(180deg, rgba(22, 31, 49, 0.92) 0%, rgba(13, 19, 32, 0.96) 100%) !important;
            border: 1px solid rgba(148, 163, 184, 0.22) !important;
            color: #e2e8f0 !important;
            text-decoration: none !important;
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif !important;
            font-size: 0.82rem !important;
            font-weight: 600 !important;
            letter-spacing: -0.01em !important;
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.24), inset 0 1px 0 rgba(255, 255, 255, 0.06) !important;
            transition: border-color 180ms ease, background 180ms ease, color 180ms ease, box-shadow 180ms ease, transform 160ms ease !important;
            cursor: pointer !important;
            white-space: nowrap !important;
        }
        .sl-csv-dl-btn:hover:not(:disabled) {
            border-color: rgba(56, 189, 248, 0.52) !important;
            background: linear-gradient(180deg, rgba(26, 41, 66, 0.96) 0%, rgba(14, 24, 41, 0.98) 100%) !important;
            color: #7dd3fc !important;
            box-shadow: 0 6px 18px -6px rgba(56, 189, 248, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.10) !important;
            transform: translateY(-1px) !important;
        }
        .sl-csv-dl-btn:disabled {
            opacity: 0.45 !important;
            cursor: not-allowed !important;
        }
    </style>
    """

    if disabled:
        st.html(
            f"{css}<button type='button' class='sl-csv-dl-btn' disabled>{icon_svg}<span>{lbl_esc}</span></button>"
        )
        return

    raw_bytes = data.encode("utf-8-sig") if isinstance(data, str) else bytes(data)
    b64_js = _json.dumps(base64.b64encode(raw_bytes).decode("ascii"))
    fname_js = _json.dumps(str(file_name))

    st.html(
        f"""
        {css}
        <button type="button" id="{btn_id}" class="sl-csv-dl-btn">
            {icon_svg}<span>{lbl_esc}</span>
        </button>
        <script>
        (function() {{
            var btn = document.getElementById("{btn_id}");
            if (!btn || btn.dataset.slBound) return;
            btn.dataset.slBound = "1";
            btn.addEventListener("click", function() {{
                var b64 = {b64_js};
                var bin = atob(b64);
                var arr = new Uint8Array(bin.length);
                for (var i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
                var blob = new Blob([arr], {{ type: "text/csv;charset=utf-8;" }});
                var url = URL.createObjectURL(blob);
                var a = document.createElement("a");
                a.href = url;
                a.download = {fname_js};
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                setTimeout(function() {{ URL.revokeObjectURL(url); }}, 1500);
            }});
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )
