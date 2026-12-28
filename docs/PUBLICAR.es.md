# Publicar en TikTok e Instagram (opcional)

RoundReel **no necesita ninguna API** para funcionar ni para publicar desde la PC con **Abrir TikTok Studio (PC)**. Esta guía es solo para quien quiera publicación directa automática o subir a Instagram Reels por Graph API.

Los tokens se guardan solo en tu PC, en `data\secrets\` (o `%LOCALAPPDATA%\RoundReel\data\secrets` si usás el `.exe`).

La forma más fácil de configurar todo es dentro de RoundReel: hacé clic en el **ícono de llave** arriba a la derecha (**Cuentas e IA**) y usá las secciones de TikTok, Instagram e IA. Los comandos de abajo hacen lo mismo desde la línea de comandos.

---

## TikTok

### Opción A: TikTok Studio en PC (recomendada, sin API)

1. Iniciá sesión en [tiktok.com](https://www.tiktok.com) en tu navegador.
2. En RoundReel seleccioná el clip → **Subir a TikTok** → **Abrir TikTok Studio (PC)**.
3. RoundReel copia el título, abre TikTok Studio y te muestra el MP4 en el Explorador: arrastralo, pegá el título con `Ctrl+V` y publicá.

### Opción B: Content Posting API (avanzada)

1. Creá una app en [developers.tiktok.com](https://developers.tiktok.com) con **Login Kit** y **Content Posting API**.
2. Configurá un Redirect URI (por ejemplo `https://example.com/callback`) y pedí los scopes `user.info.basic`, `video.upload` y `video.publish`.
3. Autorizá tu cuenta:

```powershell
python -m clipper auth tiktok --client-key TU_CLIENT_KEY --client-secret TU_CLIENT_SECRET --redirect-uri https://example.com/callback
```

- Sin auditoría de TikTok, usa `mode = "inbox"` en `config.toml` → `[tiktok]` (el clip llega a tu bandeja de TikTok para confirmar en el celular), o dejá `mode = "direct"` con `fallback_to_inbox = true`.
- Con auditoría aprobada, `mode = "direct"` publica directo en tu perfil.

---

## Instagram (Graph API, avanzada)

Requisitos:

1. Cuenta de Instagram profesional (Creador o Negocio) vinculada a una Página de Facebook.
2. Una app de Meta en [developers.facebook.com](https://developers.facebook.com) con el producto de Instagram API y permisos `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`.
3. Un token de usuario generado en Graph API Explorer con esos permisos.

Luego:

```powershell
python -m clipper auth instagram --app-id TU_APP_ID --app-secret TU_APP_SECRET --token TU_TOKEN
```

El token se canjea por uno de larga duración (la app lo renueva sola mientras la uses). Después el botón **Subir a Instagram** publica el clip vertical como Reel.

> Nota: para usuarios que solo tienen el `.exe` (sin Python), la forma simple de subir a Instagram es exportar/renderizar el clip y subirlo manualmente desde la app de Instagram o el navegador. La conexión por API es para usuarios técnicos.

---

## YouTube Shorts (YouTube Data API v3)

1. Entrá a [Google Cloud Console](https://console.cloud.google.com/) → creá/elegí un proyecto.
2. **APIs y servicios → Biblioteca** → habilitá **YouTube Data API v3**.
3. **APIs y servicios → Pantalla de consentimiento de OAuth**: configurala (Externo está bien); agregá tu cuenta de Google como **Usuario de prueba** mientras la app esté en modo Prueba.
4. **Credenciales → Crear credenciales → ID de cliente de OAuth → Aplicación web**. En **URIs de redireccionamiento autorizados** agregá exactamente:
   `http://localhost:8765/oauth/youtube/callback`
   (o el redirect URI que muestre RoundReel si cambiaste el puerto del dashboard).
5. En RoundReel abrí **Cuentas e IA → YouTube Shorts (opcional)**, cargá Client ID, Client Secret, dejá el mismo Redirect URI, elegí la privacidad por defecto (Público / Oculto / Privado) y tocá **Conectar YouTube**.
6. Iniciá sesión con la cuenta de Google dueña de tu canal de YouTube y aceptá los permisos. El navegador redirige a `http://localhost:8765/oauth/youtube/callback`; si RoundReel está abierto te muestra una página recordándote copiar la URL completa de la barra de direcciones. Pegá esa URL completa en el modal y tocá **Terminar conexión**.
7. Seleccioná un clip → **YouTube Shorts** → escribí el título/descripción → **Publicar en YouTube Shorts**.

Notas:
- Usá formato **Vertical 9:16** para Shorts. RoundReel usa la primera línea como título del video (máx. 100 caracteres), deja el texto completo como descripción y agrega `#Shorts` automáticamente.
- Cada subida consume ~1600 unidades de cuota; la cuota por defecto de Google Cloud es 10.000/día (~6 subidas/día).
- Los proyectos nuevos/sin verificar de Google Cloud pueden tener subidas restringidas por YouTube (por ejemplo, forzadas a privado) hasta que el proyecto/API pase la auditoría/verificación de YouTube. Revisá la cuota/auditoría de YouTube Data API en Google Cloud.
- La privacidad se puede cambiar en el modal o con `youtube.privacy_status` en `config.toml`.
