# antigravity-review

An independent pull request reviewer that runs the Google Antigravity SDK on Vertex AI. It is
the second reviewer next to the Claude reviewer in `.github/workflows/ai-review.yml`, from a
different vendor, and it only ever posts a comment.

It signs in to Vertex AI with Application Default Credentials only and never takes an API key.
In GitHub Actions those credentials come from Workload Identity Federation, so no key is stored.
`gcp/` holds the one-time Google Cloud setup script and its undo; see `gcp/README.md`.

## What the reviewer can do

- Read files, list and search directories inside one workspace: a checkout of the pull request's
  head commit and its diff. Symlinks are removed from the checkout first.
- Nothing else. No shell, no file writes, no web access, no subagents. A tool-call hook rejects
  any other tool and any path outside the workspace, on top of the SDK's own deny-all policy.
- It never sees a GitHub token that can write. A separate job posts the comment.

## Run it locally

```bash
uv sync --frozen
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run ty check
```

A dry run builds the prompt and checks the inputs without calling the model:

```bash
uv run antigravity-review --dry-run --workspace /tmp/review --diff /tmp/review/pr.diff \
  --repo owner/name --pr 1 --head-sha <sha> --base-ref main --out /tmp/review.md
```

A real run needs `GOOGLE_CLOUD_PROJECT` (and optionally `GOOGLE_CLOUD_LOCATION`, default
`global`) and Application Default Credentials for an identity that may call Vertex AI.

## Exit codes

- `0`: review written (or dry run done).
- `2`: bad arguments or missing `GOOGLE_CLOUD_PROJECT`.
- `3`: the model run failed; a short failure comment is written to `--out`.
