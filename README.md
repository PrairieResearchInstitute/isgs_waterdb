# IDOT Wetlands Data — Web App

SvelteKit app for managing wetlands data collection. Uses PostgreSQL via Drizzle ORM.

## Quick start (Docker)

```bash
docker compose up --build
```

This builds both images, starts PostgreSQL, runs the seed job (schema push, lookup tables and programs, then every Access site not loaded yet: IDOT's from `data/db_IDOT/`, and IDNR's from `data/db_IDNR/` if that folder exists), then starts the web app at http://localhost:3000.

PostgreSQL is exposed on the host at `localhost:5432` so you can connect with any client:

```
postgresql://idot:idot@localhost:5432/idot
```

If port 5432 is already in use, override it:

```bash
POSTGRES_HOST_PORT=5499 docker compose up --build
```

To re-seed without rebuilding (seed is idempotent):

```bash
docker compose run --rm seed
```

## Loading data from the Access database

Each program (IDOT, IDNR, ...) has its own legacy Access database, exported as NDJSON files:

| Program | Access database | Exports in |
|---|---|---|
| IDOT | `Wetlands_IDOT_BE.accdb` | `data/db_IDOT/` |
| IDNR | `data/db_IDNR/BackEnd/Wetlands_IDNR_BE.accdb` | `data/db_IDNR/` |

Loading is split in two:

- `npm run db:seed` loads the lookup tables (`LUT_*`, `LUTC_Initials`) from `data/` itself, plus
  the programs. The lookup tables are shared by every program, so they stay at the top level;
  each program's exports go in its own `data/db_<program>/` folder.
- `npm run db:ingest` loads sites (Access Projects) with their visits, stations and station
  visits from one program's exports, one site at a time. Each row keeps its Access ID in
  `legacy_id` and the program in `legacy_program_id`; Postgres assigns the primary keys, so
  ingested sites live alongside rows created in the app.

Refresh a program's exports whenever its Access database changes (needs mdbtools' `mdb-json` on
`PATH`). From the repository root:

```bash
python3 scripts/export_access.py                                                      # IDOT, into data/db_IDOT
python3 scripts/export_access.py --db data/db_IDNR/BackEnd/Wetlands_IDNR_BE.accdb --out-dir data/db_IDNR   # IDNR
```

Then, from `web/` with `DATABASE_URL` set. `--program` is required and names the program the
exports came from; `--data-dir` defaults to `../data/db_IDOT` (IDOT's exports):

```bash
npm run db:ingest -- --program IDOT --isgs 91                    # add ISGS site 91 if not loaded yet
npm run db:ingest -- --program IDOT --site 112 --replace         # delete Project 112 and load it again
npm run db:ingest -- --program IDOT --isgs 91 --clear            # delete it only
npm run db:ingest -- --program IDOT --all --dry-run              # report what would be loaded

npm run db:ingest -- --program IDNR --data-dir ../data/db_IDNR --all                   # every IDNR site
npm run db:ingest -- --program IDNR --data-dir ../data/db_IDNR --name "Iroquois County" --replace
```

- `--program` takes a program's short name (see Maintenance → Programs), ignoring case. Loaded
  sites are added to that program, and only that program's sites are skipped, replaced or
  cleared. Each Access database numbers its projects from 1, so IDNR project 1 and IDOT project
  1 are different sites; always pair `--program` with the matching `--data-dir`.
- `--site` takes an Access `Projects.ID`, `--isgs` an `ISGS_Num`, and `--name` an `ISGS_Name`
  (ignoring case and extra spaces). `--isgs` and `--name` select every project that matches;
  some ISGS numbers and names cover more than one project. All three repeat and combine; `--all`
  selects every project.
- `--append` (default) skips sites already ingested, so reruns are safe.
- `--replace` / `--clear` delete the site and **everything attached to it in the app** (visits,
  station visits, PTD data, samples, sonde data). They list the row counts and ask first;
  `--yes` skips the question.
- Run `npm run db:seed` first: ingest reads the programs and station types from the database.
  The exports folder only needs `Projects`, `Visits`, `Stations`, `Elevation_Reads`, `SO_Read`,
  `ST_Read`, `DL_Read` and `Imports`.

Stations are versioned by their elevation reads (SO/MPE/MPO/WL/LSE). A station visit is created
for every (visit, station) pair recorded in the elevation reads, `DL_Read`, `Imports` or
`ST_Read`. Logger data (`GW_Logger`, `SW_Logger`, `BAR_Logger`) is not ingested; upload the raw
files through the app instead.

## Object storage (RustFS)

The stack includes [RustFS](https://rustfs.com), an S3-compatible object storage server. It is exposed on the host so you can access it from development code or tools.

| Endpoint | Default | Description |
|---|---|---|
| S3 API | `http://localhost:9000` | Use this in code (AWS SDK, boto3, etc.) |
| Web console | `http://localhost:9001` | Browser-based bucket manager |

Default credentials (change via env vars before running):

| Env var | Default | Purpose |
|---|---|---|
| `RUSTFS_ACCESS_KEY` | `rustfsadmin` | S3 access key / username |
| `RUSTFS_SECRET_KEY` | `rustfsadmin` | S3 secret key / password |
| `RUSTFS_HOST_PORT` | `9000` | Host port for the S3 API |
| `RUSTFS_CONSOLE_PORT` | `9001` | Host port for the web console |
| `RUSTFS_ALLOW_INSECURE_DEFAULT_CREDENTIALS` | `true` | Required when using default credentials on a non-loopback listener |

To connect from host code, configure your S3 client with:

```
endpoint:   http://localhost:9000
access_key: rustfsadmin
secret_key: rustfsadmin
region:     us-east-1   # any value — RustFS ignores it
```

Add credentials to `web/.env` so the app picks them up without extra flags:

```
RUSTFS_ENDPOINT=http://localhost:9000
RUSTFS_ACCESS_KEY=rustfsadmin
RUSTFS_SECRET_KEY=rustfsadmin
```

If port 9000 or 9001 is already in use, override:

```bash
RUSTFS_HOST_PORT=9090 RUSTFS_CONSOLE_PORT=9091 docker compose up
```

To start only the storage service during development:

```bash
docker compose up rustfs -d
```

## Local development against the Docker database

Start just the database, then run the SvelteKit dev server on the host:

```bash
docker compose up postgres -d

cd web
DATABASE_URL=postgresql://idot:idot@localhost:5432/idot npm run dev   # http://localhost:5173
```

Add the URL to `web/.env` (gitignored) to avoid typing it every time:

```
DATABASE_URL=postgresql://idot:idot@localhost:5432/idot
```

Then the standard dev commands work without any prefix:

```bash
npm run dev          # http://localhost:5173
npm run db:studio    # Drizzle Studio connected to the Docker postgres
npm run db:push      # Apply schema changes after editing schema.ts
```

## Project structure

```
docker-compose.yml            # postgres + seed + web + rustfs services
data/                         # NDJSON exports of the Access database
scripts/export_access.py      # Writes those exports (mdb-json)
web/
  src/
    app.html                  # HTML shell
    app.css                   # Tailwind v4 import
    lib/server/
      db.ts                   # Drizzle + postgres-js singleton (reads DATABASE_URL)
      schema.ts               # Database schema (edit this to add tables/columns)
    routes/
      +layout.svelte          # App shell with header
      +page.server.ts         # Loads projects from DB
      +page.svelte            # Projects table UI
  scripts/
    seed.ts                   # Loads lookup tables from data/
    ingest.ts                 # Loads sites, visits, stations, station visits from data/
  drizzle.config.ts           # Points to DATABASE_URL
```

## Pre-commit hooks

Pre-commit hooks run automatically on every `git commit` via [husky](https://typicode.github.io/husky/) and [lint-staged](https://github.com/lint-staged/lint-staged).

**What runs on each commit:**
- **Prettier** — auto-formats staged `.ts`, `.js`, `.svelte`, `.css`, `.json`, and `.md` files in place
- **ESLint** — auto-fixes staged `.ts`, `.js`, and `.svelte` files; fails the commit if non-fixable errors remain
- **svelte-check** — full TypeScript type check across all files; fails the commit on type errors

Hooks are initialized automatically when you run `npm install` (via the `prepare` script). To skip hooks in an emergency: `git commit --no-verify`.

To run the checks manually without committing:

```bash
npm run lint     # prettier + eslint check
npm run check    # svelte-check (TypeScript)
npm run format   # auto-format everything
```

## Updating the schema

1. Edit `web/src/lib/server/schema.ts`
2. Run `npm run db:push` to apply changes to the database
3. Use `npm run db:studio` to inspect the database

## AI development with Claude Code

This project uses the [Svelte Claude plugin](https://svelte.dev/docs/ai/claude-plugin) for accurate Svelte 5 code generation. The plugin connects Claude Code to a remote MCP server with up-to-date Svelte documentation, a specialized Svelte file editor agent, and auto-fix tooling.

### Setup (one time)

In Claude Code, run:

```
/plugin marketplace add sveltejs/ai-tools
/plugin install svelte
```

### How it works

Once installed, Claude Code has access to three MCP tools:

- **`list-sections`** — lists all available Svelte 5 / SvelteKit documentation sections
- **`get-documentation`** — fetches full documentation for specific sections
- **`svelte-autofixer`** — analyzes Svelte components and returns issues/suggestions

### Tips

- When creating or editing `.svelte`, `.svelte.ts`, or `.svelte.js` files, Claude will automatically use the plugin to validate code before returning it.
- For Svelte-specific tasks, the plugin routes work through a dedicated agent (`svelte:svelte-file-editor`) that keeps Svelte concerns out of the main context window, reducing token usage.
- If you see the autofixer report issues, Claude will keep iterating until it returns clean.
