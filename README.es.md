# RoundReel

**Tus mejores jugadas de Counter-Strike 2, convertidas en clips verticales listos para publicar.**

RoundReel graba automáticamente tus partidas de CS2 (Competitive, Premier, FACEIT y Wingman 2v2), detecta tus kills por Game State Integration, recorta los highlights, los renderiza en 9:16 o 16:9 (1080p, 720p o 480p) y te ayuda a subirlos a TikTok, Instagram y YouTube Shorts.

> **No se ejecuta solo.** RoundReel no arranca con Windows ni se engancha al iniciar CS2. Se abre cuando vos lo abrís y graba mientras esté abierto.

*Read this in [English](README.md).*

---

## Descargar y usar (Windows)

1. Descargá **`RoundReel.exe`** desde [Releases](https://github.com/PabloBerrettoni/RoundReel/releases).
2. Requisitos:
   - Windows 10/11 de 64 bits.
   - **Counter-Strike 2** (Steam).
   - **No hace falta instalar OBS Studio**: en el primer inicio RoundReel descarga su propio **OBS portable** (~230 MB, requiere internet una sola vez) en su propia carpeta y lo ejecuta con configuración aislada. Tu OBS personal (si lo tenés) no se toca ni hace falta. Si querés usar el OBS instalado, poné `[obs] managed = false` en `config.toml`.
   - No necesitás Python, ffmpeg ni instalar nada más: el `.exe` ya incluye todo.
3. **Primera vez:** hacé doble clic en `RoundReel.exe`.
   - Muestra el progreso de descarga/instalación del OBS portable (normalmente menos de un minuto) y lo descarga solo. Esperá a que diga "OBS portable listo".
   - Detecta CS2 e instala la config de Game State Integration en su carpeta `cfg` (`gamestate_integration_roundreel.cfg`).
   - Si Windows SmartScreen avisa que el `.exe` no tiene firma, elegí **Más información → Ejecutar de todas formas** (el código es abierto, podés compilarlo vos mismo).
4. Abrí CS2 y jugá una partida de **Competitive**, **Premier**, **FACEIT** o **Wingman (2v2)**. Mientras RoundReel esté abierto, graba solo: inicia OBS con su perfil dedicado y lo cierra al terminar la partida. Los servidores comunitarios, mapas workshop, Deathmatch, Casual, Arms Race, Gun Game, etc. se pueden activar con dos interruptores en Configuración.
5. Los clips aparecen en la ventana **al terminar cada ronda** mientras seguís jugando (la ronda final se agrega cuando termina la partida). Seleccioná uno (o varios: **Shift+clic** para un rango, **Ctrl+clic** para alternar) y:
   - **Reproducir** o doble clic: elegí audio (juego / micrófono / mezcla / + música) y formato (Vertical 9:16 o PC 16:9).
   - **Eliminar**: apretá **Supr** para borrar los clips seleccionados, hacé clic derecho sobre un clip para eliminarlo, o usá el botón Eliminar (siempre pide confirmación).
   - **✂️ Acortar a highlights**: deja solo los segundos alrededor de cada kill, con el audio continuo entre cortes.
   - **Subir a TikTok**: abrí **TikTok Studio (PC)** para publicar desde la PC sin configurar APIs (copia el título y te muestra el archivo para arrastrarlo), o conectá la API si querés publicación directa.
   - **Subir a Instagram**: publicación directa vía API (opcional, ver [`docs/PUBLICAR.md`](docs/PUBLICAR.md)), o **Abrir Instagram (PC)** para copiar el título, abrir Instagram en el navegador y mostrar el clip en el Explorador para subirlo manualmente (funciona sin API y si Meta bloquea la cuenta de desarrollador).
   - **YouTube Shorts**: subida directa vía YouTube Data API v3 (opcional, ver [`docs/PUBLICAR.es.md`](docs/PUBLICAR.es.md)). Los clips verticales 9:16 son los ideales.
   - El engranaje ⚙️ configura el **idioma**, el **micrófono** que se usa para tu voz en los clips (por defecto, el micrófono predeterminado de Windows; si OBS está abierto, cerrá OBS y reabrí RoundReel para aplicar el cambio), la **captura de video** (Game Capture / Captura de ventana / Captura de pantalla), la **resolución de los clips** (1080p / 720p / 480p), los modos de grabación (**Servidores comunitarios**, **Mapas workshop, Deathmatch, etc.**), **Renderizar clips mientras CS2 está abierto** (desactivado por defecto para cuidar los FPS), el botón **Abrir carpeta de clips** y el límite de espacio de la carpeta de clips (se borran los más viejos automáticamente).

### Idioma

El idioma por defecto es **inglés**. Podés cambiar a español o **portugués (Brasil)** en **Configuración (⚙️) → Idioma** o con `language = "es"` / `"pt"` en `[app]` dentro de `config.toml`. Cambia toda la interfaz, los mensajes de estado, la bandeja/notificaciones, los estados de las plataformas y el generador de títulos (local e IA). En Configuración también está el botón **📁 Abrir carpeta de clips**.

### Cuentas e IA (opcional)

No necesitás ninguna clave ni credencial para usar RoundReel ni para publicar con **Abrir TikTok Studio (PC)**. Si querés publicación automática por API o títulos con IA, hacé clic en el **ícono de llave** arriba a la derecha (**Cuentas e IA**):

- **Títulos con IA**: URL base, modelo y API key de cualquier endpoint compatible con OpenAI Chat Completions. Si lo dejás vacío, usa el generador local de títulos (en inglés o español según el idioma de la app). La clave queda solo en esta PC y no se vuelve a mostrar después de guardarla.
- **API de TikTok (opcional)**: Client Key, Client Secret, Redirect URI (tiene que coincidir con tu app en developers.tiktok.com) y modo (publicación directa con app auditada, o borradores a la bandeja). Clic en **Conectar TikTok** → iniciá sesión en el navegador → pegá la URL completa de redirección → **Terminar conexión**.
- **Instagram Graph API (opcional)**: Meta App ID, App Secret, token de usuario de Graph API Explorer y Page ID opcional → **Conectar Instagram**. Requiere cuenta de Instagram Creador/Negocio vinculada a una Página de Facebook y tu propia app de Meta. Guía paso a paso en [`docs/PUBLICAR.es.md`](docs/PUBLICAR.es.md).
- **YouTube Shorts (opcional)**: Google OAuth Client ID, Client Secret, Authorized redirect URI (debe coincidir con Google Cloud; por defecto `http://localhost:8765/oauth/youtube/callback`) y privacidad por defecto (Público / Oculto / Privado) → **Conectar YouTube**. Requiere un proyecto de Google Cloud con YouTube Data API v3 habilitada y un OAuth 2.0 Client ID (Web application). Guía en [`docs/PUBLICAR.es.md`](docs/PUBLICAR.es.md).

Al abrir la app se consulta GitHub Releases una vez (con caché): si hay una versión nueva aparece un botón verde **⬇ Actualización disponible: vX.Y.Z** arriba; al tocarlo se abre la página de la release. No descarga ni instala nada automáticamente.

Los secretos se guardan solo en tu PC (`data\secrets\` en modo portable o `%LOCALAPPDATA%\RoundReel\data\secrets` por defecto), nunca en el repositorio ni dentro del `.exe`. La API local solo informa si hay una credencial configurada, nunca devuelve el secreto.

### Dónde guarda las cosas

El `.exe` es portable (un solo archivo). Por defecto:

| Qué | Ubicación |
| --- | --- |
| Configuración, logs, biblioteca, tokens | `%LOCALAPPDATA%\RoundReel\data` |
| Configuración opcional | `%LOCALAPPDATA%\RoundReel\config.toml` |
| OBS portable administrado (se descarga solo) | `%LOCALAPPDATA%\RoundReel\obs-portable` |
| Grabaciones de partidas | `Videos\RoundReel\sessions` |
| Clips renderizados + miniaturas | `Videos\RoundReel\clips` |

**Modo portable real (USB / carpeta propia):** poné `config.toml` o una carpeta `data` (o un archivo vacío `portable.flag`) al lado de `RoundReel.exe`. En ese caso todo se guarda en la carpeta del `.exe`. Podés copiar `config.example.toml` como `config.toml` para cambiar la carpeta de videos o cualquier opción.

### Bandeja del sistema

- La **X** de la ventana esconde RoundReel en la bandeja del sistema (al lado del reloj) y sigue grabando.
- Clic en el ícono naranja = volver a abrir la ventana.
- Clic derecho → *Abrir RoundReel*, *Abrir carpeta de clips*, *Salir (dejar de grabar)*.
- Al reabrir el acceso directo con la app ya abierta, solo vuelve a mostrar la ventana.

### Si algo no arranca

- **Falla la descarga de OBS portable**: RoundReel reintenta en el próximo inicio y, si hay un OBS instalado, lo usa como respaldo. Revisá internet (GitHub) y espacio libre (~600 MB extraídos). Para usar un OBS instalado en modo legacy: `[obs] managed = false` y opcionalmente `exe = "..."` en `config.toml`.
- **“OBS está abierto y falta configurar el perfil RoundReel”**: solo aplica en modo legacy (`managed = false`) o si el OBS administrado quedó abierto con la config incompleta; cerrá OBS por completo y reabrí RoundReel una vez.
- **No graba / no aparecen datos del juego**: reiniciá CS2 después de la primera ejecución de RoundReel (CS2 lee la config GSI al arrancar). RoundReel verifica cada 10 segundos (y al instante cuando arranca CS2) que `gamestate_integration_roundreel.cfg` apunte a su puerto/token y lo repara automáticamente si falta o si otra herramienta lo cambió. Si CS2 está abierto y no llegan datos del juego durante 12 segundos, RoundReel muestra un cartel rojo + notificación de Windows para reiniciar CS2; nunca falla en silencio. Verificá que `gamestate_integration_roundreel.cfg` esté en `...\Counter-Strike Global Offensive\game\csgo\cfg\`. RoundReel busca en las bibliotecas de Steam (registro, `libraryfolders.vdf`, `appmanifest_730.acf`, discos fijos y el proceso `cs2.exe` en ejecución); si tu CS2 está en otra ruta, poné `[capture] cs2_dir = "..."` en `config.toml` (un `cs2_dir` explícito es autoritativo y nunca cae a otra instalación; los perfiles aislados con `ROUNDREEL_HOME` solo tocan CS2 si `cs2_dir` está definido explícitamente).
- **Los clips salen negros**: falló la Game Capture de OBS (común en pantalla completa exclusiva, CS2 como administrador o algunos drivers). Abrí **Configuración (⚙️) → Captura de video**, elegí **Captura de ventana** o **Captura de pantalla**, cerrá OBS y reabrí RoundReel. Además RoundReel detecta una grabación totalmente negra y cambia automáticamente a Captura de pantalla para la próxima partida.
- **OBS se cierra/reinicia después de cada ronda**: corregido en v0.3.0 — CS2 a veces manda payloads GSI sin estadísticas del jugador y RoundReel terminaba la sesión. Ahora la sesión sigue viva; si tenés una versión anterior, actualizá desde el aviso de actualización o la página de releases.
- **No se puede escribir la config GSI**: si tu carpeta de Steam está en `Program Files`, puede requerir permisos de administrador una sola vez; ejecutá RoundReel como administrador la primera vez o copiá el `.cfg` manualmente (el log indica la ruta exacta).
- **No toma el micrófono**: corregido en v0.4.0 — la mezcla por defecto "Juego + Micrófono" descartaba el micrófono por un bug del filtro de ducking; ahora se mezclan las dos pistas de verdad. Revisá también Configuración (⚙️) → **Micrófono para los clips** → elegí tu dispositivo → Guardar (si OBS está abierto, cerralo y reabrí RoundReel). Y verificá el botón físico de mute del headset y el nivel de entrada en Windows.
- **No reproduce o no renderiza un clip**: si CS2 está abierto, RoundReel pausa el render para no bajarte los FPS; cerralo, esperá a que termine la partida o activá **Configuración (⚙️) → Renderizar clips mientras CS2 está abierto**.
- **Log completo**: `%LOCALAPPDATA%\RoundReel\data\logs\clipper.log`.

---

## Qué hace

- Autocontenido: RoundReel descarga y administra su propio OBS portable con config/escenas/WebSocket aislados (sin que el usuario instale ni configure OBS). Los OBS personales instalados se ignoran por defecto.
- Grabación automática en partidas válidas (Competitive / Premier / FACEIT / Wingman 2v2 en mapas reales); interruptores opcionales en Configuración para servidores comunitarios y para mapas workshop, Deathmatch, Casual, Arms Race, Gun Game, etc.
- Detecta kills con GSI (incluye headshots, armas, rondas, humo, flashes, vida) y arma un clip por ronda con todas las kills.
- Audio del juego y del micrófono por separado, mezcla real con ducking automático y opción de música.
- Selección múltiple de clips (Shift+clic, Ctrl+clic) y borrado con Supr o clic derecho (con confirmación).
- Renderizado bajo demanda con GPU (AMD AMF / NVIDIA NVENC / Intel QSV) y fallback a CPU (`libx264`), resolución seleccionable 1080p / 720p / 480p en vertical u horizontal, `+faststart`; opción de renderizar en partida mientras CS2 está abierto.
- Títulos con contexto real del clip: generador local en español rioplatense estilo clickbaiter + opción de IA (OpenCode Go u otro endpoint compatible con OpenAI).
- Recorte a highlights por kill con audio continuo entre segmentos.
- Cuota de almacenamiento configurable y retención de grabaciones.
- Publicación: TikTok Studio en PC sin API; APIs oficiales de TikTok/Instagram opcionales.

## Desarrollo desde el código

Requiere Python 3.11+ en Windows.

```powershell
pip install -r requirements.txt
# ffmpeg.exe y ffprobe.exe van en .\bin (no se versionan por tamaño)
python -m clipper app        # abre la app
python -m clipper doctor     # diagnóstico
python -m unittest discover -s tests
```

Para generar el `.exe` portable:

```powershell
pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
# resultado: dist\RoundReel.exe
```

## Publicar en TikTok / Instagram (opcional)

La app funciona sin configurar ninguna API: **Abrir TikTok Studio (PC)** copia el título, abre TikTok Studio en el navegador y te muestra el clip en el Explorador para arrastrarlo.

La publicación directa por API (y la subida a Instagram) es opcional y requiere credenciales propias de desarrollador. Guía paso a paso en [`docs/PUBLICAR.md`](docs/PUBLICAR.md).

## Licencia

MIT — ver [`LICENSE`](LICENSE). RoundReel no está afiliado a Valve, OBS Studio, TikTok ni Meta. Counter-Strike es una marca de Valve Corporation. El `.exe` incluye FFmpeg/ffprobe, distribuidos bajo su propia licencia (ver [ffmpeg.org/legal.html](https://ffmpeg.org/legal.html)).
