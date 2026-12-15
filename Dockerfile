FROM node:22-alpine AS builder

WORKDIR /app

COPY web/package.json web/package-lock.json* ./web/
WORKDIR /app/web
RUN npm ci

COPY web ./

RUN npm run build

RUN npm prune --production


FROM node:22-alpine AS seeder

WORKDIR /app

COPY web/package.json web/package-lock.json* ./
RUN npm ci && apk add --no-cache postgresql-client

COPY web/ ./
# Seed files are read from /data, which is never baked into the image (data/ is
# gitignored). Mount it at runtime: docker-compose does so via the seed service;
# standalone, pass -v "$PWD/data:/data:ro".
# Create a second database for execlusive use by dagster. db:seed loads the lookup
# tables (shared by every program, in /data) and programs; db:ingest --all appends any
# Access site not loaded yet, so reruns are safe. Each program's exports are in
# /data/db_<program>: IDOT's are required, IDNR's are loaded when present.
CMD ["sh", "-c", "(psql \"$DATABASE_URL\" -c 'CREATE DATABASE dagster' 2>&1 || true) && npm run db:push && npm run db:seed && npm run db:ingest -- --program IDOT --data-dir /data/db_IDOT --all && if [ -d /data/db_IDNR ]; then npm run db:ingest -- --program IDNR --data-dir /data/db_IDNR --all; fi"]


FROM node:22-alpine AS runtime

WORKDIR /app

COPY --from=builder /app/web/build ./build
COPY --from=builder /app/web/node_modules ./node_modules
COPY --from=builder /app/web/package.json ./

ENV NODE_ENV=production
ENV HOST=0.0.0.0
ENV PORT=3000
# adapter-node rejects request bodies over 512K by default, which is too small
# for uploaded PTD/CSV files. Override at runtime if larger uploads are needed.
ENV BODY_SIZE_LIMIT=25M

EXPOSE 3000

CMD ["node", "build/index.js"]