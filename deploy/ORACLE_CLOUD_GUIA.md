# Guía rápida · Despliegue 24/7 de StockLab en Oracle Cloud *Always Free* (0 €/mes)

Esta guía te permite mover StockLab desde Streamlit Community Cloud a un servidor propio encendido **24/7 sin hibernación**, con **HTTPS automático** y sin la barra `< Manage app`.

---

## Paso 1 · Crear tu cuenta gratuita en Oracle Cloud (~10 min)
1. Entra en: **https://www.oracle.com/es/cloud/free/** y pulsa **Empiece gratis**.
2. **Región principal (*Home Region*):** elige **`Spain Central (Madrid)`** *(o **`Germany Central (Frankfurt)`**, al lado de tu Supabase)*. No se puede cambiar después.
3. **Verificación de tarjeta:** usa una tarjeta bancaria física normal (débito o crédito; evita tarjetas virtuales desechables). Oracle realiza una retención temporal de ~1 € que devuelve al momento.
4. Quédate en el plan **Always Free** (no hace falta activar pagos; nunca te cobrarán nada).

---

## Paso 2 · Crear la máquina virtual gratis (~3 min)
En la consola de Oracle Cloud → **Compute → Instances → Create instance**:
- **Name:** `stocklab-prod`
- **Image:** **Ubuntu 24.04** (Canonical Ubuntu)
- **Shape:** pulsa *Change shape* → **Ampere (`VM.Standard.A1.Flex`, Always Free)** → elige **2 OCPUs** y **12 GB RAM** *(si Madrid/Frankfurt no tiene stock ARM en ese instante, puedes reintentar en otro momento o usar temporalmente `VM.Standard.E2.1.Micro`, aunque Ampere es mucho mejor para StockLab)*.
- **SSH keys:** pulsa **Save private key** (guarda el archivo `.key` en tu PC para conectarte).
- Pulsa **Create** y anota la **Public IP address** cuando pase a estado `Running`.

---

## Paso 3 · Abrir puertos 80 y 443 en Oracle Cloud (~2 min)
1. Dentro de tu instancia `stocklab-prod`, haz clic en el enlace **Subnet** → **Default Security List**.
2. En **Ingress Rules**, pulsa **Add Ingress Rules** y añade estas 2 reglas:
   - **HTTP:** Source CIDR `0.0.0.0/0` · Protocol `TCP` · Destination Port Range `80`
   - **HTTPS:** Source CIDR `0.0.0.0/0` · Protocol `TCP` · Destination Port Range `443`

---

## Paso 4 · Elegir tu dirección HTTPS gratuita (o dominio propio)
- **Opción 0 € total (DuckDNS):** entra en https://www.duckdns.org/ (inicia sesión con Google), crea un subdominio gratis (ej. `stocklab-bme.duckdns.org`) y pon tu **Public IP** de Oracle.
- **Opción dominio propio (~10 €/año):** crea un registro DNS `A` en tu registrador apuntando `stocklab.es` (o `app.stocklab.es`) a tu **Public IP** de Oracle. *(Esto además habilita Google AdSense e `Ir a StockLab` en Google Login).*

---

## Paso 5 · Instalar y arrancar StockLab en 1 comando (~5 min)
Conéctate por SSH desde PowerShell en Windows:
```powershell
ssh -i "C:\ruta\a\tu-clave.key" ubuntu@TU_IP_PUBLICA
```

Y pega este comando único en el servidor:
```bash
curl -fsSL https://raw.githubusercontent.com/rubenda340-lang/stock-lab/main/deploy/setup_oracle.sh | sudo bash
```

Después rellena tus claves en `/opt/stock-lab/.env`:
```bash
nano /opt/stock-lab/.env
```
Asegúrate de incluir:
```env
STOCKLAB_DOMAIN=tu-dominio.duckdns.org
APP_PUBLIC_URL=https://tu-dominio.duckdns.org
SUPABASE_URL=...
SUPABASE_ANON_KEY=...
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
STOCKLAB_GEMINI_API_KEY=...
STOCKLAB_FMP_API_KEY=...
STOCKLAB_FINNHUB_API_KEY=...
```

Arranca StockLab 24/7 con certificado HTTPS automático:
```bash
cd /opt/stock-lab && sudo docker compose up -d --build
```

---

## Paso 6 · Actualizar URLs de Login y Escáner (~3 min)
1. **Google Cloud Console (OAuth Client `StockLab Web`):** añade `https://tu-dominio...` en *Orígenes autorizados de JavaScript* y en *URIs de redireccionamiento autorizados*.
2. **Supabase → Authentication → URL Configuration:** actualiza *Site URL* y añade `https://tu-dominio...` en *Redirect URLs*.
3. **GitHub → Settings → Secrets → Actions:** actualiza `APP_PUBLIC_URL` a `https://tu-dominio...` para que los correos de alertas y el escáner de salud apunten a tu nuevo servidor 24/7.

---

## Cómo actualizar StockLab en el futuro (1 comando)
Cada vez que subas cambios a `main`, entra por SSH y ejecuta:
```bash
sudo /opt/stock-lab/deploy/actualizar.sh
```
