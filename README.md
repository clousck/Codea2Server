# Codea2Server

Servidor de datos de **CODEA 2**, el escape room educativo en VR de Yachay Tech. Hace dos cosas:

1. **Recibe** el JSON de cada sesión que sube el visor (`POST /upload`).
2. **Muestra** esas sesiones en un panel web con las métricas del estudio (dos comunes y tres
   por escenario), calculadas solas a partir de cada JSON y tabuladas para descargar.

Todo corre en Docker; el equipo no necesita nada más instalado. Hay dos instalaciones:

- **La Raspberry Pi**, detrás del túnel de Cloudflare: **<https://codea2.penginexr.com>**
  (ver [Actualizar la Raspberry Pi](#actualizar-la-raspberry-pi)).
- **El servidor de Yachay**, con IP pública propia y sin Cloudflare: ver
  [Instalar en el servidor de Yachay](#instalar-en-el-servidor-de-yachay-ip-pública-sin-cloudflare).

## Instalar en el servidor de Yachay (IP pública, sin Cloudflare)

Una sola máquina hace todo: el servidor de Yachay tiene la IP pública, corre Docker, guarda los
datos y publica el panel y la subida de los visores.

```text
  Visores / navegador        internet        Servidor de Yachay (IP pública)
  https://DOMINIO/upload  ───────────────▶   puerto 443 (HTTPS) ─▶ contenedor json-uploader :26332
                                                                    datos en uploads/
```

El servidor es **Ubuntu**. Solo hace falta **Docker** (y Git para descargar y actualizar el
código): Python, el servidor y, si se quiere, el HTTPS van dentro de contenedores. Todos los
comandos son para una terminal del servidor (por SSH) con un usuario que pueda usar `sudo`.

### 0. Preguntas para TI de Yachay (antes de empezar)

Con las respuestas se elige la opción del [paso 5](#5-publicarlo-en-internet). Se pueden copiar
tal cual en un correo:

**El servidor**

1. ¿Qué versión de Ubuntu tiene (`lsb_release -a`)? ¿Tendremos acceso por **SSH con `sudo`**
   o lo instalan ustedes?
2. ¿Se puede instalar **Docker** con el plugin `docker compose`? ¿Ya lo tiene?
3. ¿El servidor ya publica **otras webs**? Si es así, ¿con qué servidor web (nginx, Apache,
   Caddy…) y quién lo administra? Entonces los puertos 80 y 443 ya están ocupados y lo
   nuestro se añade como un sitio más.
4. ¿Cuánto disco libre hay y se hacen **copias de seguridad** del servidor? (Los datos de CODEA 2
   ocupan poco: unos MB por cientos de sesiones.)

**La red**

5. ¿Cuál es la **IP pública** y es fija? ¿Está **directamente** en el servidor o delante hay un
   firewall de la universidad que reenvía puertos? Si lo hay, ¿qué puertos abren hacia el
   servidor? Lo ideal, **443 y 80** (TCP).
6. ¿Nos pueden dar un **dominio o subdominio** (por ejemplo `codea2.yachaytech.edu.ec`) con un
   registro DNS `A` hacia la IP pública? Sin dominio no hay certificado HTTPS normal.
7. Si ya tienen servidor web: ¿ponen ellos el **certificado HTTPS** del dominio (o usan Let's
   Encrypt)?

**Los visores (Meta Quest)**

8. ¿Desde qué red suben los visores? Si es la **wifi de la universidad**, ¿desde dentro se
   puede abrir el dominio o la IP pública? (Algunas redes no dejan entrar a la IP pública desde
   dentro; entonces el DNS interno tiene que resolver el dominio a la IP interna del servidor.)
9. ¿Esa wifi tiene portal cautivo, inspección HTTPS o bloqueo de puertos que afecte a los visores?

**El mantenimiento**

10. ¿A quién avisamos si el servidor se reinicia, cambia de configuración o deja de verse desde
    fuera?

### 1. Instalar Docker

Primero, ver si ya está: si `docker compose version` responde, saltar al paso 2. Si no, desde el
repositorio oficial de Docker (<https://docs.docker.com/engine/install/ubuntu/>):

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
  https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

sudo systemctl enable --now docker      # arranca con el servidor
sudo usermod -aG docker $USER           # usar docker sin sudo: cerrar la sesión SSH y volver a entrar
docker compose version                  # Docker Compose version v2.x
```

Si el servidor ya tenía el `docker.io` de Ubuntu pero sin `docker compose`, basta con
`sudo apt-get install -y docker-compose-v2` en vez de lo anterior.

Docker arranca solo con el servidor y el contenedor (`restart: unless-stopped`) también: tras
un reinicio no hay que hacer nada.

### 2. Descargar el código

```bash
sudo mkdir -p /opt/codea2 && sudo chown $USER /opt/codea2
cd /opt/codea2
git clone https://github.com/clousck/Codea2Server.git
cd Codea2Server
```

Si el repositorio es privado, Git pedirá usuario y un *token* de GitHub (no la contraseña) de
una cuenta con acceso.

### 3. Configurar

```bash
cp .env.example .env
nano .env                   # guardar: Ctrl+O, Enter; salir: Ctrl+X
```

Lo mínimo:

```ini
UPLOAD_API_KEY=LA-CLAVE-DEL-APK          # la que lleva el APK (JSONUploader.cs); si se cambia, recompilar el APK
DASHBOARD_PASSWORD=una-contraseña-larga    # la del panel; sin ella, el panel se abre con la clave del APK
```

Y lo que diga la opción elegida en el paso 5 (`CODEA2_DOMINIO`, `CODEA2_BIND`, `TRUSTED_PROXY`).
Las demás variables están en [Configuración](#configuración).

### 4. Arrancar y comprobar en el propio servidor

En la carpeta del repositorio:

```bash
docker compose up -d --build
docker ps                                       # json-uploader: Up … (healthy) al cabo de un minuto
curl http://localhost:26332/health              # {"status":"alive"}
```

Registros: `docker logs -f json-uploader`.

### 5. Publicarlo en internet

Elegir **una** opción según lo que haya respondido TI.

#### Opción A — El servidor ya tiene nginx o Apache en el 80/443

Lo más probable si el servidor «sirve para todo». CODEA 2 se añade como un sitio más, que
reenvía a `http://127.0.0.1:26332`. En el `.env`:

```ini
CODEA2_BIND=127.0.0.1      # el 26332 solo se ve desde el propio servidor: se entra por el servidor web
```

`docker compose up -d` para aplicarlo.

**Con nginx**, en `/etc/nginx/sites-available/codea2` (`sudo nano …`):

```nginx
server {
    listen 80;
    server_name codea2.yachaytech.edu.ec;
    client_max_body_size 20m;
    proxy_read_timeout 120s;
    location / {
        proxy_pass http://127.0.0.1:26332;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/codea2 /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
# HTTPS: si la universidad no da certificado, Let's Encrypt (lo renueva solo)
sudo apt-get install -y certbot python3-certbot-nginx
sudo certbot --nginx -d codea2.yachaytech.edu.ec      # añade el 443 y redirige el 80 al 443
```

Si TI pone su propio certificado, el bloque pasa a `listen 443 ssl;` con sus `ssl_certificate`
y `ssl_certificate_key`.

**Con Apache**, en `/etc/apache2/sites-available/codea2.conf`:

```apache
<VirtualHost *:80>
    ServerName codea2.yachaytech.edu.ec
    ProxyPreserveHost On
    ProxyTimeout 120
    LimitRequestBody 20971520
    RequestHeader set X-Forwarded-Proto expr=%{REQUEST_SCHEME}
    ProxyPass        / http://127.0.0.1:26332/
    ProxyPassReverse / http://127.0.0.1:26332/
</VirtualHost>
```

```bash
sudo a2enmod proxy proxy_http headers
sudo a2ensite codea2 && sudo apache2ctl configtest && sudo systemctl reload apache2
sudo apt-get install -y certbot python3-certbot-apache
sudo certbot --apache -d codea2.yachaytech.edu.ec
```

#### Opción B — Los puertos 80 y 443 están libres: HTTPS con Caddy en Docker

Si en el servidor no hay otro servidor web (`sudo ss -ltnp | grep -E ':(80|443) '` no muestra
nada), Caddy (otro contenedor, `docker-compose.https.yml`)
atiende el 80 y el 443 y saca y renueva solo el certificado de Let's Encrypt. Hace falta el
dominio apuntando a la IP pública. En el `.env`:

```ini
CODEA2_DOMINIO=codea2.yachaytech.edu.ec    # el que haya dado TI
CODEA2_BIND=127.0.0.1                      # el 26332 deja de verse desde fuera: se entra por Caddy
```

Arrancar con los dos archivos:

```bash
docker compose -f docker-compose.yml -f docker-compose.https.yml up -d --build
docker logs -f codea2-caddy        # "certificate obtained successfully"
```

A partir de aquí, **todos** los `docker compose` de este servidor llevan los dos `-f`. Si en los
registros de Caddy sale un error de *challenge*, el 80 o el 443 no llega desde internet (firewall
del servidor o de la universidad) o el DNS aún no apunta a la IP.

#### Opción C — Solo IP pública, sin dominio (HTTP, último recurso)

Los visores suben directamente a `http://IP-PÚBLICA:26332/upload`. Funciona, pero **sin
cifrar**: la contraseña del panel y los datos de los niños viajan en claro. Solo para salir del
paso mientras llega el dominio.

- En el `.env`: `TRUSTED_PROXY=no` (sin proxy delante, las cabeceras `X-Forwarded-*` las
  escribiría el cliente) y `CODEA2_BIND` vacío. `docker compose up -d` para aplicarlo.
- Abrir el 26332 en el firewall de la universidad, si lo hay.
- En Unity hay que permitir HTTP sin cifrar (ver el [paso 7](#7-el-apk)).

#### Firewall del servidor

| Opción | Puertos de entrada |
|---|---|
| A y B | 80 y 443 (TCP). El 26332 no: con `CODEA2_BIND=127.0.0.1` ya no se ve desde fuera |
| C | 26332 (TCP) |

```bash
sudo ufw status                     # si dice "inactive", no hace falta nada más
sudo ufw allow 80,443/tcp           # opción C: sudo ufw allow 26332/tcp
```

> **Antes de activar `ufw`** (si estaba inactivo), `sudo ufw allow OpenSSH`: si no, se corta la
> conexión SSH y se pierde el acceso al servidor.
>
> **Los puertos que publica Docker se saltan `ufw`**: un `ufw deny 26332` no lo cierra. Para que
> el 26332 no se vea desde fuera está `CODEA2_BIND=127.0.0.1`.

### Comprobar con /health, tramo a tramo

`/health` responde `{"status":"alive"}` sin contraseña y sin tocar los datos. Probarlo desde
cada punto del camino dice **dónde** se corta si algo falla. Ir en orden y no pasar al siguiente
hasta que el anterior responda. Desde un PC con Windows, `curl.exe` en vez de `curl`.

| # | Desde | Comando | Si falla, el problema está en… |
|---|---|---|---|
| 1 | El servidor | `curl http://localhost:26332/health` | Docker: `docker ps`, `docker logs json-uploader` |
| 2 | El servidor, por su nombre público | A y B: `curl --resolve DOMINIO:443:127.0.0.1 https://DOMINIO/health` | El sitio de nginx/Apache (A: `sudo tail /var/log/nginx/error.log`) o Caddy (B: `docker logs codea2-caddy`) |
| 3 | Internet (un móvil con datos, sin wifi) | A y B: `https://DOMINIO/health` · C: `http://IP-PÚBLICA:26332/health` | El DNS, el firewall del servidor o el de la universidad |
| 4 | La wifi de los visores | Lo mismo que el 3, en el navegador del Quest | La wifi: no deja salir, o no deja entrar a la IP pública desde dentro (pregunta 8) |

Después, **la clave del visor**, sin guardar nada (`URL` es la del tramo 3, sin `/health`):

```bash
curl -i -X POST URL/upload                                    # 401: falta la clave (bien)
curl -i -X POST URL/upload -H "X-API-Key: CLAVE-DEL-APK"      # 400 {"error":"no file field"}: la clave es correcta
```

Un 401 en la segunda significa que `UPLOAD_API_KEY` del `.env` no es la del APK. Luego, **una
subida de verdad** con una sesión de ejemplo del repositorio, desde su carpeta (aparece en el
panel con PIN `0101`; después, excluirla en *Sesiones*):

```bash
curl -X POST URL/upload -H "X-API-Key: CLAVE-DEL-APK" -F "file=@JSON Samples/0101_5_00000.json"
# {"saved_as":"0101_5_00000.json","status":"ok"}
```

Por último, el panel: abrir `URL` en el navegador y entrar con `DASHBOARD_PASSWORD`.

### 6. Traer los datos de la Raspberry Pi

El repositorio trae solo unos JSON de prueba. Para que el servidor nuevo tenga todas las
sesiones **y las listas de personas, comentarios y exclusiones**:

1. En el panel de la Pi: *Archivos → Descargar todos* (`/exportar/originales.zip`). El ZIP
   lleva los JSON y `.codea2-panel.json`.
2. Pasarlo al servidor (desde el PC: `scp codea2_json_originales.zip usuario@servidor:/opt/codea2/`)
   y descomprimirlo **dentro** de `uploads`, reemplazando lo que haya:
   `sudo apt-get install -y unzip && unzip -o /opt/codea2/codea2_json_originales.zip -d /opt/codea2/Codea2Server/uploads`
3. `docker compose restart` (con los dos `-f` si es la opción B) y comprobar en *Sesiones*.

Si las dos instalaciones reciben subidas a la vez durante un tiempo, se puede repetir: los JSON
con el mismo nombre son la misma sesión. Pero el estado del panel (`.codea2-panel.json`) es un solo
archivo: **editar listas y comentarios en un único servidor** o se pisarán al copiar.

### 7. El APK

En el proyecto de Unity, el `JSONUploader` de las escenas **Juego** y **Setup**: la URL pasa a
`https://DOMINIO/upload` (o `http://IP-PÚBLICA:26332/upload` en la opción C) y la clave sigue
siendo `UPLOAD_API_KEY`. Recompilar e instalar en los visores.

- **Opción C (HTTP):** *Project Settings → Player → Android → Other Settings → Allow downloads
  over HTTP* → **Always allowed**. Sin eso, Android rechaza la subida antes de salir del visor.
- Los visores con el APK anterior siguen subiendo a la Pi mientras esta siga encendida.
- Lo que un visor ya subió a la Pi queda apuntado como subido y **no** se vuelve a mandar al
  servidor nuevo: esas sesiones llegan con el ZIP del [paso 6](#6-traer-los-datos-de-la-raspberry-pi).

### 8. Actualizar y copias de seguridad

```bash
cd /opt/codea2/Codea2Server
git pull
docker compose up -d --build
# opción B: docker compose -f docker-compose.yml -f docker-compose.https.yml up -d --build
```

Copia de seguridad: *Archivos → Descargar todos* desde el panel, o copiar la carpeta `uploads`
entera (incluidos los archivos que empiezan por punto). Si TI hace copias del servidor, que
incluyan esa carpeta.

## Actualizar la Raspberry Pi

```bash
cd ~/Git/Codea2Server        # la carpeta de este repositorio en la Pi
git pull
docker compose up -d --build
```

Eso es todo. El contenedor se sigue llamando `json-uploader` y los datos siguen en `./uploads`.

```bash
curl http://localhost:26332/health     # {"status":"alive"}
docker logs -f json-uploader           # cada petición, cada subida y los errores
```

### Solo la primera vez: de `csv.penginexr.com:8090` a `codea2.penginexr.com:26332`

El puerto del host cambió de 8090 a **26332** (CODEA en un teclado de teléfono: C=2 O=6 D=3 E=3
A=2), así que el túnel hay que apuntarlo al puerto nuevo. Sin este paso Cloudflare da 502.

1. **Cloudflare** → Zero Trust → Networks → Tunnels → el túnel de la Pi → *Public Hostname*:
   - Añadir `codea2.penginexr.com` → servicio `HTTP` → `raspberrypi:26332`.
   - Mientras quede algún visor con el APK anterior, dejar `csv.penginexr.com` y cambiarle el
     servicio a `raspberrypi:26332`. Si no, esos visores no pueden subir (el JSON no se pierde:
     se queda en el visor y se puede subir a mano desde el panel).
2. **Unity** → `JSONUploader`: la URL pasa a `https://codea2.penginexr.com/upload`. Recompilar el APK.
3. Comprobar desde fuera: `curl https://codea2.penginexr.com/health`.

## Configuración

Sin tocar nada funciona con los valores de `docker-compose.yml`. Para cambiarlos, copia
`.env.example` a `.env` (no se sube al repositorio) y vuelve a lanzar `docker compose up -d`.

| Variable | Por defecto | Para qué |
|---|---|---|
| `UPLOAD_API_KEY` | la del compose | Clave con la que sube el visor (`X-API-Key`). La misma que lleva `JSONUploader.cs` |
| `DASHBOARD_PASSWORD` | la clave de subida | Contraseña del panel |
| `DASHBOARD_PUBLIC` | vacío | `1` deja ver y descargar sin contraseña. Editar sigue pidiéndola |
| `DASHBOARD_TZ` | `America/Guayaquil` | Zona horaria en la que se muestran las horas |
| `ANALYZE_OLD_FORMAT` | vacío | `1` mete en el análisis las sesiones anteriores al formato 1 (sin `formatVersion`) |
| `TRUSTED_PROXY` | `*` | De quién se aceptan las cabeceras `X-Forwarded-*`. `no` cuando el 26332 se publica directo a internet, sin proxy delante |
| `CODEA2_BIND` | vacío | `127.0.0.1` deja el 26332 solo para la propia máquina (cuando delante va Caddy) |
| `CODEA2_DOMINIO` | — | Solo con `docker-compose.https.yml`: el dominio para el que Caddy saca el certificado |

**La contraseña del panel es, por defecto, la clave de subida.** Esa clave viaja dentro del
APK, así que conviene poner una `DASHBOARD_PASSWORD` propia: con ella, la clave del visor solo
sirve para subir y no para leer.

## El panel

| Página | Qué hay |
|---|---|
| **Métricas** | La página principal. Por escenario: MC1–MC3, sus métricas (E1A–E4C, E2D–E2F, E3Q, E3D) y el indicador vinculado a los pilares, con numerador, denominador, completos y parciales por separado, el desglose por módulo o receptáculo y la tabla sesión por sesión. Una dificultad y una versión cada vez |
| **Sesiones** | Una fila por partida, ordenable y con buscador, con participante, supervisor y comentario. Desde aquí se excluye una sesión del análisis |
| **Detalle de una sesión** | Participante, supervisor y comentario; avisos de integridad; por escenario, sus métricas, los contadores de la aplicación y los eventos en el orden en que se cuentan; JSON original |
| **Datos** | Las tablas, con vista previa, diccionario de columnas y descarga |
| **Archivos** | Lo que hay en `uploads/` y su estado. Subida a mano de los JSON sacados del visor por cable |
| **Personas** | Supervisores y la lista de estudiantes: el PIN es el código del estudiante. Alta de varios a la vez, lista para imprimir y PIN de sesiones que no están en la lista. Solo con la sesión iniciada, también con el panel público |

Los filtros de arriba (fechas, dificultad, versión, PIN) valen para todo lo que hay debajo **y para las
descargas**. En PIN se pueden poner varios, comodines y descartes: `0101 02* -0000`.

### Las métricas

Son las de «Métricas de desempeño por escenario de CODEA2. Fórmulas, variables y ejemplos de
cálculo» (01/12/2026), para el JSON del formato 1. **Todas se calculan solas** con cada sesión que
llega: no hay que rellenar nada. Las reglas están en `codea2/metrics.py`.

| Código | Métrica | Fórmula |
|---|---|---|
| MC1 | Finalización del escenario | PG = 100 × C / S |
| MC2 | Tiempo registrado | `totalSeconds`; Tmin = t / 60 |
| MC3 | Cobertura de la actividad (E2 y E4) | Pcob = 100 × Mobs / Mreq, con `modulesRequired` / `socketsRequired` |
| E1A · E1B · E1C | Ejecuciones y primera resolución (N, K) · exactitud y fallos (PA, PF) · `errorCollisionBot` y `errorInvalidUse` | PA = 100 × A / N; PF = 100 × F / N |
| E2A · E2B · E2C | Selecciones efectivas (Nsel) · exactitud y error · primer acierto por módulo | P1 = 100 × A1 / M |
| E2D · E2E · E2F | Probar resueltos · módulos resueltos en su primer Probar · módulos requeridos resueltos | Ppr = 100 × Apr / Npr; Ppr1 = 100 × Apr1 / Mpr; Pmod = 100 × Rmod / Mreq |
| E3A · E3B · E3C | Ejecuciones y primera resolución · cambios del plan (C) · `errorCollisionBot` y `errorInvalidCommand` | C = suma de d por par |
| E3Q · E3D | Calidad de la primera ejecución editable (`solutionPercent`) · fases requeridas completadas | Q = q1; Pfase = 100 × Rfase / Hreq |
| E4A · E4B · E4C | Colocaciones evaluables · exactitud y error · primer acierto por receptáculo | P1 = 100 × A1 / M |

**Pilares (sección 9).** Cada escenario tiene un indicador, que es el de una métrica ya definida:
IPA1 = PA de E1B (pensamiento algorítmico), ITD2 = PA de E2B (toma de decisiones), IPA3 = Q de E3Q
(pensamiento algorítmico) e IC4 = PA de E4B (toma de decisiones y reconocimiento de patrones, un único
indicador compartido). La descomposición es **NM** en los cuatro: las partes requeridas las da el
juego. Los pilares sin indicador en un escenario también son NM. Se leen por escenario: no se suman
ni se promedian entre escenarios.

Reglas de la sección 3, aplicadas solas:

- La unidad es una sesión en un escenario y una dificultad. *Métricas* no mezcla dificultades ni
  versiones de la aplicación: si hay varias, entra por la que más sesiones tiene y deja elegir.
- Solo `true`/`false` y `1`/`0` son resultados interpretables. Un texto o un nulo no se convierten.
- Una copia con el mismo `seq` y el mismo contenido cuenta una vez (`duplicado_tecnico`). El mismo
  `seq` con otro contenido es un conflicto (`conflicto_seq`) y deja NC las métricas de esa lista.
- Se ordena por `timestamp`. Si el orden por `seq` cambiaría una primera respuesta (K, E2C, E2E,
  E3Q, E4C), ese indicador queda NC. Un resultado que falta antes de la primera respuesta no se
  salta: K es NC, y un módulo o receptáculo cuya primera acción no tiene resultado queda sin
  puntuación inicial.
- En el formato 1, un `selected` ausente o inválido no es una selección efectiva.
- Cada fracción guarda numerador y denominador. Sin denominador, **NC**; una lista o un contador
  ausentes no son cero. **NA** es una parte prefijada (E3Q en dificultad básica). **NM**, lo que el
  JSON no mide.
- Los escenarios **completos** y los **parciales** se informan por separado. MC1 cuenta 1 si se
  completó y 0 si terminó válidamente sin completar (`timedOut`, `abandoned`); `appClosed` es una
  interrupción técnica y se informa aparte, como los no iniciados.
- MC2 es `totalSeconds` tal cual. Los avisos del cronómetro (`evento_antes`, `tiempo_incoherente`,
  `duracion_mayor`…) acompañan al tiempo, pero no lo quitan ni lo corrigen.
- `solutionPercent` ya va de 0 a 100: no se multiplica ni se reconstruye. Llega sin redondear
  (`66.6666641`) y se redondea al final.
- **Valores especiales del visor: sin dato, nunca cero.** No son fallos:

  | Valor | Cuándo sale | Qué hace el dashboard |
  |---|---|---|
  | `solutionPercent: -1` (E1, E3) | el nivel no tiene la solución cargada | NC (E3Q); vacío en las descargas |
  | `remaining: -1`, `moved: -1` (E3) | ejecución sin ficha de tipo (`itemType: ""`) | se ignoran; vacíos en las descargas |
  | `endReason: ""` (raíz o escenario) | la sesión se guardó sin cerrarse | MC1 «sin cierre confirmado» y aviso `sin_motivo_cierre` |
  | `pauses[].endUtc: ""` | se guardó con una pausa abierta | aviso `pausa_abierta`; no se comprueba el cronómetro |
  | `errorCollisionBot: 0` (E3) | siempre | es un 0 real: el brazo no puede chocar |
- F se contrasta con el contador de la aplicación (`failedAttempts`, `wrongSelections`,
  `wrongPlacements`; en E2D, `failedAttempts` del escenario 2) y se conservan las dos cifras.
- Para un grupo, cada porcentaje se da de dos maneras: el promedio de los porcentajes de cada sesión
  y el global con todos los eventos sumados.
- **Los perfiles observados por el docente (E1P–E4P) no están en el panel.** Se unen con estas
  métricas por `participant` y `file`.

### Estudiantes, supervisores y comentario

El **PIN de 4 cifras que se teclea en el visor es el código del estudiante**, el mismo en todas
sus sesiones. La identidad no está en las cifras sino en la **lista de estudiantes** de la página
*Personas* (código, nombre, supervisor), que es la referencia:

- **Supervisores:** código de dos cifras y nombre. Un supervisor con estudiantes no se puede
  quitar; antes hay que pasarlos a otro.
- **Alta de estudiantes:** se elige el supervisor y se pegan los nombres, uno por línea. Cada uno
  recibe el siguiente código libre del bloque del supervisor (07 → 0701, 0702…), siempre detrás
  del más alto ya dado. Para respetar una lista ya numerada se pone el código delante
  (`0701 Ana Pérez`). Si una línea falla (código ocupado, bloque lleno) no se añade ninguna.
- **Los códigos no se reutilizan.** Un estudiante que se va se marca como *retirado*: deja de salir
  en la lista impresa, pero su código no se le da a nadie más.
- **El supervisor de un estudiante es el de la lista**, no el de sus cifras: si cambia de
  supervisor se cambia ahí y conserva su código. Un PIN que no está en la lista toma como
  supervisor sus dos primeras cifras.
- **Corregir el PIN:** si en el visor se tecleó mal, se escribe el correcto en la página de la
  sesión. El JSON no se toca: `pin` sigue siendo el del visor, `participant` es el corregido y
  `pinCorrected` vale 1. El filtro por PIN encuentra la sesión por los dos.
- **Comentario:** texto libre por sesión, anotado en su página. Sale en las tablas `sesiones` y
  `analisis` (columna `note`).
- **Lista para imprimir** (una hoja por supervisor) y descarga en CSV, sacadas de la misma lista.
- **Los nombres de los estudiantes son datos de menores:** solo se ven en el panel con la sesión
  iniciada (también con el panel público). Las tablas de datos llevan el código.
- Las listas, los comentarios y las exclusiones se guardan en `uploads/.codea2-panel.json`:
  entran en la copia de seguridad (*Archivos → Descargar todos*) y en una migración.

**Excluir no borra.** Una sesión excluida (una prueba interna, un duplicado) sigue en
`uploads/`, pero deja de contar en las métricas y en las descargas.

## Las tablas

Llevan `file`, `pin`, `deviceId`, `sessionId` y `difficulty`. `file` es la clave que las une.

| Tabla | Una fila por… |
|---|---|
| `analisis` | sesión y escenario, con participante, supervisor, comentario, estado (completo o parcial), todas las métricas con numerador, denominador, porcentaje y estado NA/NM/NC, y los contadores de la aplicación. **La tabla para el estudio** (sección 11) |
| `pilares` | sesión, escenario y pilar: IPA1, ITD2, IPA3 o IC4 con su valor, o NA, NM o NC (sección 9) |
| `resumen` | dificultad, versión, escenario e indicador, con completos y parciales por separado: finalización, medianas y rangos, porcentajes de grupo de las dos maneras y consistencia de contadores |
| `sesiones` | sesión: participante, supervisor, comentario, fechas y exclusión |
| `eventos` | ejecución, selección o colocación, en el orden en que se cuenta, con su resultado, si entra en N y las copias o conflictos de `seq` |
| `unidades` | sesión y módulo (escenario 2) o receptáculo (escenario 4): N, F, PF y primer acierto |
| `avisos` | aviso de integridad (sección 8) |
| `diccionario` | métrica y columna de cada tabla, con lo que mide |

- Los nombres de columna son los del JSON cuando el dato sale tal cual (`failedAttempts`,
  `wrongSelections`…).
- Las banderas van como 0/1; lo que no aplica a una fila queda **vacío**, nunca a cero.
- Los tiempos van en segundos, redondeados a milésimas.
- `pin` es texto. Para Excel, descargar el **.xlsx**: al abrir un CSV, Excel convierte `0101` en `101`.
- **La recolección válida empieza con el formato 1** (`formatVersion: 1` en la raíz; el contrato
  está en el prompt del 17/11/2026; la sesión real de referencia es `JSON Samples/0009_7_615DD.json` y la
  muestra sintética para los casos límite, `json-uploader/tests/fixtures/0101_7_F1F1F.json`).
  Los JSON anteriores se ven en el panel, pero no entran en el análisis salvo con
  `ANALYZE_OLD_FORMAT=1`. Lo que un formato no trae queda vacío.

Para descargar desde un script, autenticación básica con la contraseña del panel:

```python
import io, requests, pandas as pd
r = requests.get("https://codea2.penginexr.com/exportar/analisis.csv", auth=("codea", "CONTRASEÑA"))
analisis = pd.read_csv(io.BytesIO(r.content), dtype={"pin": str, "participant": str})
```

Rutas: `/exportar/<tabla>.csv|json|xlsx`, `/exportar/todo.xlsx`, `/exportar/todo-csv.zip` y
`/exportar/originales.zip` (los archivos de `uploads/` tal cual, como copia de seguridad).
Admiten los filtros en la URL: `?desde=2026-10-01&hasta=2026-10-31&dif=1&pin=01*`.

## Avisos de integridad

Son las verificaciones técnicas de la sección 8 del documento de métricas. Esta telemetría no
falla reventando: falla saliendo a cero. El panel marca lo que huele a dato mal capturado, sesión
por sesión. Son avisos, no errores: nada se corrige por suposición.

| Aviso | Qué significa |
|---|---|
| `json_cortado` | Al JSON le faltaba el final y se recuperó lo que había |
| `nombre_distinto` | El archivo no se llama `{pin}_{sessionId}_{deviceId}.json` (o `{pin}_{sessionId}.json` en el formato anterior) |
| `duplicada` | Otro archivo trae la misma sesión: cuenta doble mientras no se excluya una |
| `pin_repetido` | Mismo PIN, contador y visor que otro archivo, pero otra hora de inicio |
| `pin_desconocido` | El código no está en la lista de estudiantes: ¿PIN mal tecleado en el visor? Se corrige en la página de la sesión. Solo salta cuando ya hay lista |
| `sin_cierre` | La run no se cerró (`endedUtc` vacío) |
| `formato` | `formatVersion` distinto de 1: puede haber campos que este servidor no lea |
| `sin_motivo_cierre` | Formato 1: la sesión o un escenario sin `endReason` válido |
| `evento_antes` | Un evento anterior al inicio del reto (`challengeStartedUtc` o, sin él, el de la sala): `totalSeconds` se queda corto |
| `pausa` | El reto estuvo en pausa (`pausedSeconds` o, sin él, el reloj supera a `totalSeconds` en más de 2 s). Solo informa: el tiempo sigue valiendo para MC2 |
| `tiempo_incoherente` | Formato 1: `totalSeconds` no cuadra con `endedUtc − challengeStartedUtc − pausedSeconds`. Acompaña a MC2; no lo quita |
| `tiempo_distinto` | `totalSeconds` supera al reloj en más de 2 s: el cronómetro contó tiempo que no pasó. Acompaña a MC2; no lo quita |
| `duracion_mayor` | Un evento con `durationSeconds` mayor que el `totalSeconds` de su escenario. Acompaña a MC2; no lo quita |
| `evento_despues` | Un evento posterior al fin de su escenario. Acompaña a MC2; no lo quita |
| `duplicado_tecnico` | Formato 1: una copia con el mismo `seq` y el mismo contenido, que cuenta una vez. Sin `seq`: dos eventos idénticos con menos de 0,5 s, que siguen contando |
| `conflicto_seq` | Formato 1: el mismo `seq` con otro contenido. Las métricas de esa lista quedan NC |
| `orden_distinto` | Formato 1: la hora retrocede al seguir el orden de `seq`. Si cambia una primera respuesta, ese indicador queda NC |
| `pausa_abierta` | Formato 1: una pausa con `endUtc` vacío, la sesión se guardó con el visor en pausa. Acompaña a MC2; no se comprueba el cronómetro |
| `sin_motivo_fallo` | Formato 1: una ejecución del escenario 1 con `solved = 0` sin `failReason` |
| `visor_parado` | El reloj de la sesión supera en más de un minuto a su `totalSeconds` |
| `sin_tipo` | Ejecución del escenario 3 sin `itemType`: sus pares quedan fuera de E3B |
| `agotado_y_completado` | Un escenario figura a la vez como completado y con el tiempo agotado |
| `contador` | `failedAttempts` (E1), `wrongSelections` (E2) o `wrongPlacements` (E4) no coincide con lo contado en la lista. Se conservan los dos valores. En E3 no se compara |
| `agarres` | Se soltó más de lo que se agarró: agarres atribuidos a otro escenario |
| `no_iniciado`, `sin_completar`, `eventos_sin_inicio`, `sin_eventos`, `sin_resuelto`, `resuelto_sin_completar`, `sin_registro`, `sin_inicio` | Un escenario cuyo estado no cuadra con sus eventos o con los escenarios siguientes |

## La subida

El contrato con el visor no cambió:

```
POST /upload        cabecera X-API-Key, multipart con el campo "file"
  200 {"status": "ok", "saved_as": "0101_5_A1B2C.json"}
  400 {"error": "..."}      401 sin clave o con una clave mala
GET  /health        200 {"status": "alive"}
```

Se guarda con el nombre que manda el visor, `{pin}_{sessionId}_{deviceId}.json`. Dos
protecciones, para no perder datos nunca:

- **Otra sesión con el mismo nombre no se pisa.** El `deviceId` ya distingue a los visores, pero
  si aun así lo guardado es otra sesión (otro `startedUtc`), la nueva se guarda con sufijo
  (`0101_5_A1B2C-2.json`) y el panel avisa.
- **Resubir la misma sesión conserva la versión anterior** en `uploads/.versiones/`. El visor
  resube solo, con el mismo nombre, una sesión que subió a medias y luego siguió: lo que queda
  visible es siempre lo último.

Dentro de `uploads/` el panel solo escribe eso y `.codea2-panel.json` (exclusiones, comentarios,
PIN corregidos y listas de personas).

> **No quitar del repositorio los JSON de `uploads/` que ya están versionados.** Un
> `git rm --cached` haría que el siguiente `git pull` los borrase de la Pi. Los que lleguen
> después no hace falta añadirlos: la copia de seguridad se descarga desde el panel
> (*Archivos → Descargar todos*).

## Si algo falla

- **502 en Cloudflare con el servidor vivo:** el túnel no apunta a `raspberrypi:26332`, o falta
  la línea `ports` del compose. Si `raspberrypi` no se resuelve desde el contenedor de
  `cloudflared`, se arregla en *su* compose con `extra_hosts: ["raspberrypi:host-gateway"]`.
- **401 al subir:** `UPLOAD_API_KEY` no coincide con la del APK.
- **El panel no acepta la contraseña:** sin `DASHBOARD_PASSWORD`, es la clave de subida. Tras
  8 intentos fallidos hay que esperar 10 minutos.
- **Un error 500:** el motivo está en `docker logs -f json-uploader`.
- **`permission denied` al usar `docker`:** falta cerrar sesión y volver a entrar tras el
  `usermod -aG docker`, o usar `sudo docker …`.
- **Funciona en `localhost` pero no desde fuera:** seguir la tabla de
  [Comprobar con /health](#comprobar-con-health-tramo-a-tramo); el primer tramo que falla dice
  dónde está el problema.
- **502 o 504 de nginx/Apache (opción A):** el servidor web no llega a `127.0.0.1:26332`: el
  contenedor está parado (`docker ps`) o el sitio apunta a otro puerto.
- **413 al subir a mano desde el panel (opción A):** falta `client_max_body_size 20m` (nginx) o
  `LimitRequestBody` (Apache) en el sitio.
- **Opción B: el navegador avisa de certificado no válido:** Caddy aún no lo ha conseguido;
  `docker logs codea2-caddy` dice por qué (casi siempre, el 80 o el 443 no llegan desde fuera).
- **Volver a la versión anterior** (solo subida, puerto 8090):
  `git checkout b7042da && docker compose up -d --build`, y para regresar, `git checkout main`.

## Desarrollo

```bash
cd json-uploader
python -m venv .venv && . .venv/bin/activate      # en Windows: .venv\Scripts\activate
pip install -r requirements.txt

UPLOAD_DIR=../uploads DASHBOARD_PASSWORD=dev python server.py      # http://localhost:8080
python -m unittest discover tests
```

```
docker-compose.yml        el servicio, el puerto y las variables
docker-compose.https.yml  Caddy con HTTPS, para el servidor de Yachay (opción B)
caddy/Caddyfile           su configuración
json-uploader/
  server.py               rutas: subida, acceso, páginas y descargas
  codea2/store.py         carpeta de subidas: lectura tolerante, guardado, estado del panel
  codea2/model.py         una sesión normalizada y los filtros
  codea2/checks.py        avisos de integridad
  codea2/metrics.py       las métricas del documento: una función por métrica y el resumen de grupo
  codea2/people.py        participante y supervisor a partir del PIN y las listas; el comentario
  codea2/tables.py        las tablas de descarga
  codea2/exports.py       CSV, JSON, Excel y ZIP
  templates/, static/     el panel (sin dependencias externas ni CDN)
  tests/                  pruebas
JSON Samples/             sesiones de ejemplo con el formato actual; las usan las pruebas
                          (las del formato anterior y las de los niveles nuevos, en json-uploader/tests/fixtures/)
uploads/                  los JSON subidos (volumen del contenedor). Los siete versionados son los
                          registros del documento de métricas: las pruebas comprueban sus ejemplos
```
