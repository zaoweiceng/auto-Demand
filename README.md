# AutoDemand

AutoDemand is a local-first, AI-assisted product design and implementation
workspace. It turns a project brief into a progressively refined architecture,
lets users approve each design scope, and can implement approved components in
an isolated project directory.

## Development

Requirements:

- Python 3.12+ and `uv`
- Node.js 20+ and `pnpm`

```bash
pnpm install
uv sync --project apps/api --dev
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head
pnpm dev
```

The web app runs at `http://127.0.0.1:5173` and proxies API requests to the
FastAPI server at `http://127.0.0.1:8000`.

You can also use the local one-click scripts:

```bash
pnpm start:dev
pnpm stop:dev
```

The scripts write PIDs and logs under `.autodemand/`.

## Tests

```bash
uv run --project apps/api pytest
pnpm --dir apps/web test
```
