# Plantilla de web con Django de OEES

Esta plantilla sirve para crear una web que guarda datos: formularios, registros, contenido que cambia o usuarios que inician sesión. Tiene servidor (Django) y base de datos. Sirve para webs públicas y para webs solo para empleados de OEES: en ese caso, la web pide iniciar sesión en cada página.

Si tu web solo tiene páginas, textos, imágenes y partes interactivas sin guardar datos, usa la plantilla estática (`oees-template-static`). Es más sencilla. Claude te dice cuál necesitas.

Si tu web es solo para empleados de OEES y no guarda datos, no necesitas esta plantilla. Claude la prepara para Alexandria, la plataforma interna de OEES, y la publicas tú.

## Cómo trabajar

1. Abre Claude en modo Cowork. La skill `oees-web-infra` tiene que estar activada.
2. Explica qué web quieres. Claude te dice qué plantilla descargar.
3. Descarga esta plantilla: en GitHub, pulsa **Code** y después **Download ZIP**.
4. Crea una carpeta para tus webs, por ejemplo `Webs` en Documentos. Descomprime el zip dentro.
5. Da a Claude acceso a la carpeta `Webs`. Claude construye la web ahí y te cuenta cómo queda.
6. Para seguir otro día, abre Cowork con la misma carpeta.
7. Cuando la web esté lista, pide a Claude el zip para tecnología. Envíalo al equipo de tecnología. Tecnología la revisa, prepara la base de datos y la publica.
8. Después de publicarla, tecnología te devuelve un zip nuevo. Dáselo a Claude antes del siguiente cambio.

Si trabajas en un chat y no en Cowork, sube el zip al chat. Para seguir otro día, sube el último zip que te dio Claude.

## Tres reglas

- No pongas contraseñas, claves ni tokens en ningún archivo.
- No uses datos reales de clientes, ni siquiera para probar. Usa datos inventados.
- No hagas el zip a mano. Pide a Claude que lo genere: así no incluye archivos que no deben salir de tu equipo.

## Para el equipo de tecnología

- [`HANDOFF.md`](HANDOFF.md): qué contiene la web, qué datos guarda y qué hay que revisar.
- [`docs/deploy-runbook.md`](docs/deploy-runbook.md): cómo importar el zip, preparar la base de datos y publicar.
- [`docs/troubleshooting.md`](docs/troubleshooting.md): qué hacer si falla un despliegue.
- Las reglas del kit: `.claude/skills/django-drf/SKILL.md` y `.claude/skills/htmx-alpine/SKILL.md`.

### Comprobaciones en tu equipo

Las comprobaciones necesitan uv, Postgres 18, gettext y GNU make 3.82 o posterior. Usa `gmake check-fast` mientras trabajas y `gmake check` antes de entregar. En Linux, usa `make` en lugar de `gmake`.

Si ya tienes un Postgres 18 con otro rol u otra base de datos, indícalos en `DATABASE_URL`:

```bash
DATABASE_URL=postgres://<rol>@localhost:5432/<base de datos> gmake check
```

#### En un Mac

El `make` de macOS es GNU make 3.81. Esa versión ignora `.SHELLFLAGS`, así que un comando que falla dentro de una receta puede dar la comprobación por buena. Por eso el `Makefile` se para con ella.

1. Instala las herramientas con Homebrew. Homebrew instala GNU make con el nombre `gmake`.

   ```bash
   brew install uv postgresql@18 gettext make
   ```

2. Arranca Postgres 18 y crea la base de datos `app`:

   ```bash
   brew services start postgresql@18
   export PATH="$(brew --prefix postgresql@18)/bin:$PATH"
   createdb app
   ```

3. Lanza las comprobaciones con `gmake`. El Postgres de Homebrew no tiene el rol `postgres`, así que usa tu usuario de macOS:

   ```bash
   gmake install
   DATABASE_URL="postgres://$(whoami)@localhost:5432/app" gmake check
   ```

#### En Linux

En Ubuntu, `make` ya es GNU make 4.

1. Instala make y gettext: `sudo apt-get install make gettext`.
2. Instala uv, como explica su documentación (docs.astral.sh/uv).
3. Instala Postgres 18. Ubuntu 24.04 trae Postgres 16, así que usa el repositorio apt de PGDG, como explica postgresql.org.
4. Da al rol `postgres` la contraseña de prueba de la plantilla y crea la base de datos `app`. El `Makefile` usa esta URL si no indicas otra: `postgres://postgres:postgres@localhost:5432/app`.

   ```bash
   sudo -u postgres psql -c "ALTER USER postgres PASSWORD 'postgres'"
   sudo -u postgres createdb app
   ```

5. Lanza las comprobaciones:

   ```bash
   make install
   make check
   ```

#### Con Docker

Con Docker no necesitas instalar Postgres. El `Makefile` encuentra la base de datos de `compose.yml` sin `DATABASE_URL`:

```bash
[ -f .env ] || cp .env.example .env
docker compose up -d db
gmake check
```

También puedes lanzar las comprobaciones dentro del contenedor, que trae GNU make 4: `docker compose run --rm app make check`.
