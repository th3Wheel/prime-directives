# Google Cloud setup for the Antigravity review

The review signs in to Vertex AI without any stored key. GitHub gives each workflow run a
short-lived OIDC token; Google's Workload Identity Federation checks it and lets the run act as
one service account for about an hour. `setup.sh` creates that trust once. `undo.sh` removes it.

## Who can get in

The provider accepts a GitHub token only when both hold:

- the repository's owner has the numeric id `2407198` (th3Wheel). Numeric, so a renamed or
  re-registered account name cannot match.
- the job runs the reusable workflow
  `th3Wheel/prime-directives/.github/workflows/antigravity-review.yml` from `main`. A pull request
  branch that edits the workflow, or any other workflow in any repository, gets nothing.

The service account holds one custom role with one permission, `aiplatform.endpoints.predict`:
it can call a Vertex AI model and nothing else. No service account key is created.

## Run it

1. Pick or create a Google Cloud project with billing on.
2. Open [Cloud Shell](https://shell.cloud.google.com) from that project. It already has `gcloud`,
   signed in as you, so nothing is installed on your PC.
3. Get the scripts and look first (the dry run changes nothing):

   ```bash
   git clone --depth 1 https://github.com/th3Wheel/prime-directives
   cd prime-directives/antigravity-review/gcp
   bash setup.sh --project YOUR_PROJECT_ID --dry-run
   ```

4. Run it for real:

   ```bash
   bash setup.sh --project YOUR_PROJECT_ID
   ```

   Add `--location us-central1` (or another region) only if you don't want the `global`
   endpoint.

5. It prints four repository variables. Set them in each repository that calls the review
   (Settings > Secrets and variables > Actions > Variables). They are identifiers, not secrets.
   Until they are set, the review job only does a dry run and posts nothing.

## Undo

```bash
bash undo.sh --project YOUR_PROJECT_ID --dry-run   # shows what it would remove
bash undo.sh --project YOUR_PROJECT_ID
```

It removes only what `setup.sh` recorded in `~/.antigravity-review-gcp-YOUR_PROJECT_ID.state`
(Cloud Shell keeps your home folder). APIs that were already on, or a pool that already existed,
are left alone. Then delete the four repository variables. Deleted pools and providers can be
restored for about 30 days, and roles for 7, with `gcloud ... undelete`.

## Cost

Each review is a handful of Gemini calls, billed to the project. The tool caps a review at 40
model calls. A [budget alert](https://console.cloud.google.com/billing/budgets) on the project is
a cheap safety net.
