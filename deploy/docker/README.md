# Octop Docker Deployment

---

This directory contains the Docker build and deployment assets for Octop.

### Files

| File | Description |
|------|-------------|
| `Dockerfile` | Multi-stage image definition (build context is the repo root) |
| `../.dockerignore` | Build context ignore rules (applies to both Podman and BuildKit) |
| `docker_build.sh` | Build image from source (BuildKit cache enabled by default) |
| `docker-compose.yml` | One-command local / self-hosted deployment |
| `docker-compose.asset-review-workers.yml` | Optional three-process Asset Review deployment overlay (shared PostgreSQL required) |
| `docker-compose.asset-review-offline.yml` | Offline stack overlay with a local PostgreSQL/pgvector service |
| `export_asset_review_offline.sh` | Export application + PostgreSQL images and checksummed offline installation archive |
| `asset-review-offline.env.example` | Offline deployment environment template (no real secrets) |
| `docker-compose.cn.yml` | Same stack, pulls `ghcr.nju.edu.cn/tencentcloud/octop:latest` (no local build) |
| `docker-compose.postgres.yml` | PostgreSQL (+ pgvector) for dual-backend dev/tests |
| `docker-compose.cluster.yml` | Lab: one PostgreSQL and two Octop processes with separate data directories |
| `postgres/init-vector.sql` | Instance-level `CREATE EXTENSION vector` (initdb.d; **not** Octop migrations) |
| `docker-entrypoint.sh` | Container entrypoint: first-run init + start server |

### Quick start

**Option 1: Compose (recommended)**

From the repository root:

```bash
docker compose -f deploy/docker/docker-compose.yml up -d --build
```

Open `http://localhost:8088`. A valid `OCTOP_DEFAULT_PASSWORD` (≥8 characters with letters and digits) creates the admin on first boot and writes credentials to `/data/.octop/credential.txt`. If the variable is unset, or the password fails policy (too short, missing letters/digits, or a common password), **no** admin is created — open the dashboard and complete the setup wizard. The wizard unlock password is in `/data/.octop/octop-login.txt` (also noted in `credential.txt`).

Compose sets the open-file limit to 65535 for multi-agent workloads. Server startup also raises the soft limit up to 65535 within the inherited hard limit and logs the effective limits. Recreate existing containers to apply changed Compose limits; a restart alone does not change their hard limit.

**Option 2: Build script**

```bash
bash deploy/docker/docker_build.sh
docker run -d \
  --name octop \
  --ulimit nofile=65535:65535 \
  -p 8088:8088 \
  -v octop-data:/data/.octop \
  -e HOME=/data \
  octop:latest
```

Published tags: `ghcr.io/tencentcloud/octop:<version>` and `:latest` are the lite image. `:<version>-full` and `:full` add desktop, OCR, and local embedding. A local build is full unless you pass `--build-arg OCTOP_IMAGE_VARIANT=lite`. `docker-compose.cn.yml` and `docker-compose.cluster.yml` pull `:latest`, the lite image. To use local ONNX embeddings or local OCR in the knowledge base, use `:<version>-full` (see [Knowledge-base dependencies](#knowledge-base-dependencies)).


### Asset Review split worker deployment

For an Asset Review deployment that separates HTTP/API, report workflow
execution and notification delivery into different containers, combine the
base Compose file with the worker overlay from the repository root:

```bash
export OCTOP_DATABASE_URL='postgresql://<user>:<password>@<db-host>:5432/<database>'
docker compose \
  -f deploy/docker/docker-compose.yml \
  -f deploy/docker/docker-compose.asset-review-workers.yml \
  up -d --build
```

This deployment requires shared PostgreSQL; independent containers must not
use separate SQLite files. The overlay starts the workflow worker separately
and leaves notification delivery disabled by default. Enable the
`notification-delivery` profile only after a real notification Provider
adapter is registered and its credentials are injected securely. See
`docs/asset-review-worker-deployment.md` for role isolation, storage volumes,
health monitoring and operational constraints.


### Asset Review offline delivery package

The offline delivery exporter creates one archive containing the exact local
application image, PostgreSQL/pgvector image, Compose files, vector-extension
initialization SQL, deployment instructions, an image manifest and SHA-256
checksums. It does not pull images or include deployment credentials.

On a connected build machine, build or import both images for the target server
architecture. For example:

```bash
OCTOP_IMAGE_REF=octop:asset-review \
  bash deploy/docker/docker_build.sh octop:asset-review

docker pull pgvector/pgvector:pg16

OCTOP_IMAGE_REF=octop:asset-review \
OCTOP_POSTGRES_IMAGE_REF=pgvector/pgvector:pg16 \
  bash deploy/docker/export_asset_review_offline.sh
```

The resulting archive and a portable `.sha256` sidecar are written under
`dist/offline/` by default. On the intranet host, verify the archive sidecar
before extraction, then follow the package `INSTALL.md`, verify the internal
`SHA256SUMS`, load `images/asset-review-images.tar`, configure a private
`.env` file and start the three Compose overlays with the stable project name
`asset-review`. Keep that project name and the configured absolute `OCTOP_DATA`
path unchanged across upgrades so persistent named volumes and host data remain
attached to the same installation. The offline overlay starts
PostgreSQL locally; it is an alternative to the external-PostgreSQL deployment
example above. The image bundle is platform-specific, so the application and
database images must both target the destination CPU architecture.

The exporter requires Docker, tar and sha256sum, and both image references must
already exist in the local Docker image store. It intentionally does not
silently fetch dependencies. A generated archive is not evidence that a target
intranet host has passed installation, backup/restore or acceptance testing.


### Faster downloads (China mirrors)

Pass mirror env vars when building:

```bash
PIP_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple \
PIP_TRUSTED_HOST=mirrors.cloud.tencent.com \
NPM_REGISTRY=https://mirrors.cloud.tencent.com/npm/ \
APT_MIRROR=mirrors.cloud.tencent.com \
bash deploy/docker/docker_build.sh
```

### Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `HOME` | `/data` | Must be `/data` so `~/.octop` maps to the data volume |
| `OCTOP_PORT` | `8088` | HTTP listen port |
| `OCTOP_DEFAULT_PASSWORD` | _(unset)_ | First-run admin password (≥8 chars, letters + digits). Valid → `octop init`; unset or rejected → web setup wizard |
| `OCTOP_ADMIN_USERNAME` | `admin` | Initial admin username |
| `OCTOP_DATABASE_URL` | — | PostgreSQL DSN (or other `OCTOP_DATABASE_*`; see [configuration.md](../docs/configuration.md)) |
| `OCTOP_DATABASE_DRIVER` | — | `sqlite` \| `postgresql` when overriding defaults via env |
| `OPENAI_API_KEY` | — | OpenAI-compatible API key |
| `DASHSCOPE_API_KEY` | — | Alibaba DashScope API key |

For Compose, put these in `deploy/docker/.env`. Values only reach the container if listed under `environment:` in `docker-compose.yml` (Compose interpolates `.env`; it does not auto-export every key). Alternatively write the same keys into the mounted data dir as `~/.octop/env`.

### Node.js

The runtime image includes Node.js 20 (`node`, `npm`, and `npx`), the same major version used to build the dashboard, so skills and expert shells that need Node can run. The toolchain is copied from the `node:20-slim` build stage. Existing deployments must rebuild or upgrade the image to receive it; restarting an older image is insufficient. Packages installed with `npm install -g` live in the container writable layer and must be reinstalled after the container is recreated.

### Knowledge-base dependencies

Only the full image includes the `local-embedding` and `knowledge-ocr` extras:
the published `:<version>-full` and `:full` tags, and local builds by default.
The lite image (`:<version>`, `:latest`, or `OCTOP_IMAGE_VARIANT=lite`) installs
only `browser`, so local ONNX embeddings and local OCR are unavailable there.
With the lite image, use a remote embedding / OCR model instead.

In the full image, both dependency installation steps use these extras, so the
final `uv sync` retains them. The build checks that the embedding and OCR
modules can be imported; it does not download model weights or enable either
feature.

Dependencies installed from the dashboard into a running container live in its
writable layer and disappear when that container is recreated. Pull
`ghcr.io/tencentcloud/octop:<version>-full` (or build the default full variant)
instead of relying on runtime installation. Keep the `/data/.octop` volume to
preserve settings, knowledge indexes and the local embedding model cache. When
upgrading, keep the `-full` suffix on the new tag: moving to `:<version>` or
`:latest` switches to the lite image, and a knowledge base that uses local
embeddings stops working until you switch back.

### Data persistence

- Compose bind-mounts the invoking user's `~/.octop` → container `/data/.octop`. Existing installs keep that directory with no config change and no data migration
- The compose file uses `${HOME}/.octop` (`/root/.octop` when `HOME` is unset). A literal `~` is not expanded by Compose when `HOME` is missing, and would mount an empty `~` directory next to the compose file
- `docker run` example uses named volume `octop-data`
- First boot: a valid `OCTOP_DEFAULT_PASSWORD` runs `octop init` and writes `credential.txt`; unset or rejected passwords skip admin creation and write the wizard unlock password to `/data/.octop/octop-login.txt`. The container does not exit because of a weak default.

### Kubernetes

The Helm chart for multiple replicas, a shared PostgreSQL (with pgvector), and one external entrypoint is in [../helm/octop/README.md](../helm/octop/README.md).

### Health check

The image probes `GET /api/health`:

```bash
curl http://localhost:8088/api/health
```

### Operations

```bash
docker logs -f octop
docker exec -it octop octop --version
docker compose -f deploy/docker/docker-compose.yml down
docker compose -f deploy/docker/docker-compose.yml up -d --build
```
