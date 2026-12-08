GPTAK ATAK Plugin Update Server
================================

Sets ATAK Package Management to pull plugins from this TAK Server:

  https://takserver.gptakserver.net:8443/update

After import (or auto-push from TAK Server on enroll/connect):
  1. Fully quit ATAK and open it again so UV-PRO is not loaded.
     That plugin rewrites this address back to https://atakmaps.com/plugins/product.infz
     at startup and again about 8 and 45 seconds later. The connect profile
     turns that plugin off and clears its update-server certificate.
  2. Connect to the TAK Server once more so this profile is applied again.
  3. Open ATAK → hamburger → Plugins (or Settings → Tool Preferences → Package Management).
  4. Confirm Update Server is enabled and the URL is the one above.
  5. Tap Sync to list plugins hosted on GPTAK.

Plugins are served over the TAK Server HTTPS port (8443) using the client
certificate already issued during enrollment. No extra truststore is required.
