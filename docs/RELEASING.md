# Releasing

The private repo is the source of truth. The public repo is a mirror produced by
`scripts/export_public.py`, which applies the allow/deny rules and the secret and
email scan. Nothing is edited by hand in the public repo.

## Release loop

1. Commit your work in the private repo on `master`.
2. Preview (optional): `uv run python scripts/export_public.py --out <temp dir> --ref master`.
   The export must report no findings and no missing required files.
3. Sync into the public clone:
   `uv run python scripts/sync_public.py --clone <path to public clone> --ref master`
   (add `--dry-run` first to see added/changed/deleted counts). The script runs the
   export, mirrors it into the clone (preserving the clone's `.git`) and prints the
   suggested commit message `Sync from <hash>`. It never stages, commits or pushes.
4. In the public clone, review `git diff --stat` and `git diff`.
5. The OWNER runs `git add -A`, commits with the suggested message using the GitHub
   noreply author address (`<id>+<username>@users.noreply.github.com`, not a personal
   address), and runs `git push`.
6. Railway (API) and Vercel (frontend) auto-deploy from `main`.

A second sync with no new private commits must leave `git diff` empty in the clone.

## First release

1. Create an EMPTY public repository on GitHub: no README, no license, no .gitignore
   (the export supplies them).
2. Clone it locally, outside the private repo.
3. Run the sync as above, review, then add, commit and push to `main`.

## Verifying an exported copy

In a throwaway copy of the export (or the public clone):

1. `uv sync`
2. Start a Postgres 17 and set `DATABASE_URL` for it.
3. Run the targeted pytest files for the changed areas.
4. In `frontend/`: `npm ci`, then `VITE_API_URL=https://api.example.invalid npm run ci`.

## Production data copy

`scripts/prod_db_copy.py` is run by the owner in their own terminal. The production
URL goes in the environment variable `RAILWAY_DATABASE_PUBLIC_URL` (never on a command
line, never pasted into chat or files). Every remote step needs `--confirm-host` with
the exact host of that URL; localhost and Docker-internal hosts are refused.

1. Stop the local app, then `python scripts/prod_db_copy.py dump`.
2. `python scripts/prod_db_copy.py restore --confirm-host <host>` (`--rerun` to repeat).
3. `python scripts/prod_db_copy.py analyze --confirm-host <host>`.
4. `python scripts/prod_db_copy.py purge-sportradar --confirm-host <host>`. This runs
   the built image with `python -m src.admin --db-url "$DATABASE_URL" purge-sportradar --yes`
   (`--db-url` is a global option and must come before the subcommand) and
   `SPORTRADAR_ENABLED=false`.
5. `python scripts/prod_db_copy.py verify --confirm-host <host>` and compare
   `counts --target local` with `counts --target remote --confirm-host <host>`.

## Manual steps only the owner can do

- Create the empty public GitHub repo and clone it.
- Commit and push the public clone (with the noreply author address).
- Create the Railway project, Postgres service and variables; run the data copy above.
- Create the Vercel project and set `VITE_API_URL`.
- Choose and confirm the license and public contact details.
- Rotate any credential that was ever exposed before making the repo public.
