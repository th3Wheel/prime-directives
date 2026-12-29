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

## Use it in a repository

`.github/workflows/antigravity-review.yml` is the reusable workflow. Each calling repository
needs the four `ANTIGRAVITY_*` repository variables that `gcp/setup.sh` prints; until they are set
the job does a dry run and posts nothing.

- A repository with `open-agent-pr.yml` (like this one) also calls it from that workflow, as a
  job after `open-pr`. Agent PRs are opened with the workflow token, which does not fire
  `pull_request` events, so that job is the only place that sees them. GitHub refuses to load a
  workflow that calls a reusable workflow missing from `main`, so that job is added in a
  follow-up PR once this file is on `main`.
- Any other repository adds this file as `.github/workflows/antigravity-review.yml`:

```yaml
name: Antigravity review
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

permissions: {}

jobs:
  antigravity-review:
    if: github.actor != 'dependabot[bot]'
    permissions:
      contents: read
      pull-requests: write
      issues: write
      id-token: write
    uses: th3Wheel/prime-directives/.github/workflows/antigravity-review.yml@main
    with:
      pr_number: ${{ github.event.pull_request.number }}
      head_sha: ${{ github.event.pull_request.head.sha }}
      gcp_project: ${{ vars.ANTIGRAVITY_GCP_PROJECT }}
      gcp_location: ${{ vars.ANTIGRAVITY_GCP_LOCATION }}
      wif_provider: ${{ vars.ANTIGRAVITY_WIF_PROVIDER }}
      service_account: ${{ vars.ANTIGRAVITY_SERVICE_ACCOUNT }}
```

Always call it at `@main`: the Google provider trusts only the copy on `main`.

The workflow has two jobs. `review` holds the Google sign-in and runs the model with a read-only
GitHub token; `post` has write access to the PR and posts the comment, once per head commit. A
failed review fails the job and posts a short "could not finish" comment that names only the
error type; the details are in the run log, where the project ID and account are masked.
