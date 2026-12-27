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
