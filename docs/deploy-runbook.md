# Deploy runbook: Django site

For the OEES tech team. The marketing owner sends a zip that `make package` built. You import it into a new repository, prepare the database, review, and merge. **The merge is the deploy, and not merging is the veto.** [`troubleshooting.md`](troubleshooting.md) helps when a step fails.

How to use this runbook:

- Do the sections in order. Do sections 0 to 6 a few working days before the launch. Launch day must not be the first App Platform build.
- Each step is **READ-ONLY** or **CHANGES**. A step that needs a context that does not exist yet changes something.
- Each step with a command has one of these labels:
  - *Ran on <date>*, for example *Ran on 1 December 2026*: the command ran in this form in a launch of a site from this template. It ran with `doctl` 2.0, unless the label names another version.
  - *Not yet run: verify once*: no launch recorded the command in this form. Run it once, and record the result in `HANDOFF.md`, before you rely on it.
- If you run a command that has *Not yet run* or *Not run in this form*, change its label to *Ran on <date>*. If your `doctl` version is not 2.0, add it to the label. Change the label in `docs/deploy-runbook.md` of `oees/oees-template`, in a pull request. Then the next launch can rely on the command.
- An agent asks before each step that is visible outside the laptop: a push, a pull request, a console change, or a `doctl` command that changes something. One yes covers one action. An agent never merges or approves a pull request.
- Never put a token or a password on a command line, in a file or in the chat.
- `<site>` is the slug, for example `campaign-2027`. `<db>` is the slug with underscores, for example `campaign_2027`. It is both `db_name` and `db_user` in `.do/app.yaml`. `CLUSTER_ID`, `APP_ID` and `DEPLOYMENT_ID` are the IDs that the steps give you.
- A site runbook (`docs/launch-runbook.md`) adds only the values of its site and the checks of its own features. It does not repeat these steps.
- A decision with an ID such as O-2 is an open decision for the org rules. The template backlog of the `oees-web-infra` skill (`references/template-backlog.md`) lists them.

## How the deploy works

- One App Platform app per site, named `<site>-prod`, in the App Platform region `ams`. The database cluster is in the same place: `doctl` reports its region as `ams3`, the datacenter of `ams`.
- App Platform deploys every push to `main` by itself (`deploy_on_push: true`), through the DigitalOcean GitHub app. There is no deploy workflow in `.github/`.
- `main` changes only through a pull request. The protection of `main` (step 1.1) is the only gate before production. A pull request runs `ci`: `check` (`make check` against Postgres 18), `secrets` (gitleaks) and `image`.
- `image` builds the Docker image and runs a smoke test on it. It runs `migrate` inside the image against Postgres 18, and starts the image with the production settings. Then it requires HTTP 200 from `/readyz` and from the main pages. `image` builds with Docker Buildx, which has features that the App Platform builder does not have. So only a real App Platform build proves the `Dockerfile`.
- The `migrate` `PRE_DEPLOY` job runs `python manage.py migrate --noinput` before each rollout. The `purge-login-attempts` scheduled job removes the failed admin logins that are older than one day. The admin lockout (django-axes) stores them. Each job holds one database connection while it runs.
- App Platform keeps its own copy of the app spec. You create the app from `.do/app.yaml` once (section 4). A later change to `.do/app.yaml` reaches the app only when you apply it (section 8).
- Secrets have no value in `.do/app.yaml`. You set each one in the App Platform console, encrypted (section 5). The live spec holds them as encrypted values (`EV[…]`).
- Never change the app only in the console, except secret values and alert destinations. Put the change in `.do/app.yaml` in a pull request, then apply it.
- The database is on a shared cluster, which `cluster_name` in `.do/app.yaml` names. Every site on the cluster has its own database, its own user and a connection limit on that user. App Platform did not create the cluster. So attaching it in the spec does **not** create the database, the user, the limit or the firewall rule. You do those by hand (sections 3 and 4).

The template has no Celery worker and no Redis. Add them only when a site needs background jobs, and provision Valkey for them. For a task that runs on a schedule, add an App Platform job of `kind: SCHEDULED` instead.

## 0. Preflight

Do this at least a few working days before the launch. Agree the launch date with marketing only when every check can pass in time. Record each result, with the date, in a **Preflight** table under **Production** in `HANDOFF.md`.

| Check | How | Pass |
|---|---|---|
| `doctl` version | `doctl version` | Record it. The commands in this runbook ran on `doctl` 2.0. |
| `doctl` context of the `oees` team | `doctl auth list`, then `doctl account get -o json \| jq .team` | The `oees` context exists and shows the team. If not, do section 2. |
| The spec | `doctl apps spec validate .do/app.yaml` | It exits 0. |
| The network path to the cluster | Step 3.2 | It exits 0, through an approved path. If not, the date is blocked until the path works. |
| Free connections | Step 3.4 | They hold the peak of the site, with room for the other sites. |
| DNS | Look at the zone, and do step 6.3 | You can edit the zone, and you know if the record already exists. |
| Data protection officer | **Approvals** in `HANDOFF.md` | A written go for each outside service that receives personal data. Without it, the service stays off. |
| Alert destinations | The console | An email or a channel exists for this team. |
| Second reviewer | A name | A second tech reviewer is named for the launch window (step 1.1). |
| Staff groups | **Admin access** in `HANDOFF.md` | One group for each person. |
| Forged client address | Step 7.6 | If this runbook records no dated result for the template, plan the test for this site. |

*The `doctl` and `nc` commands ran on 1 December 2026, on launch day, not days before.*

## 1. GitHub and the import

### 1.1 The protection of `main`

`main` deploys on every push, so its ruleset is the gate before production. Step 1.2.5 creates the repository ruleset `main` from this JSON. It requires:

- a pull request with one approval, merged with rebase only;
- the `ci` checks `check`, `secrets` and `image`, on a branch that is up to date with `main`;
- no force push and no deletion of `main`.

Its `bypass_actors` list is empty, so nobody can bypass it, org admins included.

```json
{
  "name": "main",
  "target": "branch",
  "enforcement": "active",
  "bypass_actors": [],
  "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
  "rules": [
    {"type": "deletion"},
    {"type": "non_fast_forward"},
    {"type": "pull_request", "parameters": {
      "required_approving_review_count": 1,
      "dismiss_stale_reviews_on_push": false,
      "require_code_owner_review": false,
      "require_last_push_approval": false,
      "required_review_thread_resolution": false,
      "allowed_merge_methods": ["rebase"]
    }},
    {"type": "required_status_checks", "parameters": {
      "strict_required_status_checks_policy": true,
      "required_status_checks": [
        {"context": "check"}, {"context": "secrets"}, {"context": "image"}
      ]
    }}
  ]
}
```

The org ruleset `baseline-main` of `oees` also applies to `main`. *Read on 2 December 2026, on `oees/oees-template`.* It requires:

- a pull request with one approval, merged with rebase only;
- a review from a code owner, and an approval after the last push;
- resolved review threads, and `require_extra_approval_for_unattributed_changes`;
- a linear history, no force push and no deletion.

A push after an approval dismisses that approval. `baseline-main` has no required status check. Org admins and one team can always bypass it. To read every rule that applies to `main` of a repository, run `gh api repos/oees/<site>/rules/branches/main`.

The two rulesets together have these effects:

- Nobody merges without the approval of a second person, because the repository ruleset has no bypass actor. This also applies to an org admin.
- GitHub never lets the author approve their own pull request. The approver must not be the last person who pushed.
- The Claude review on site repositories posts only a notice that reviews are manual. It is not a review.

**Who merges.** The org rules do not say yet who approves when one tech person does the whole import (decision O-2). Until they do, use this policy:

1. Name a second tech reviewer before the zip arrives. This is the normal path. The reviewer approves, and a human merges with rebase.
2. If no second reviewer exists, an org admin can merge alone. First, do a separate **CHANGES** step: set the approvals of the repository ruleset to 0. *The `PUT` with `jq` is not yet run: verify once. The `RID` line and the read-back ran on 2 December 2026, on the first site.*

   ```bash
   RID="$(gh api repos/oees/<site>/rulesets --jq '.[] | select(.source_type == "Repository" and .name == "main") | .id')"
   jq '(.rules[] | select(.type == "pull_request") | .parameters.required_approving_review_count) = 0' \
     /tmp/<site>-ruleset.json | gh api --method PUT "repos/oees/<site>/rulesets/$RID" --input -
   gh api "repos/oees/<site>/rulesets/$RID" \
     --jq '.rules[] | select(.type == "pull_request") | .parameters.required_approving_review_count'   # 0
   ```

   `/tmp/<site>-ruleset.json` is the JSON above (step 1.2.5). The required checks still apply.
3. Then the org admin merges each pull request alone. *Ran on 1 December 2026.*

   ```bash
   gh pr merge <number> --repo oees/<site> --rebase --admin
   ```

   `--admin` bypasses `baseline-main` only. The repository ruleset has no bypass actor, so its checks still apply.
4. Write the reason, the ruleset change and the numbers of the pull requests under **Decisions to check** in `HANDOFF.md`.
5. Treat this as an exception, not as the default. When a second reviewer exists, put the ruleset back to 1 approval. Write the date in `HANDOFF.md`. *Not yet run: verify once.*

   ```bash
   gh api --method PUT "repos/oees/<site>/rulesets/$RID" --input /tmp/<site>-ruleset.json
   ```

*On the first site, the repository admin used this exception on 1 December 2026. The launch pull requests merged with `gh pr merge --rebase --admin`. On 2 December 2026, the repository ruleset of that site still had 0 approvals.*

### 1.2 Record the zip, and create the repository

Do these steps in this order. A ruleset that requires a pull request can refuse the push that creates `main`. So the ruleset comes after that push. No app exists yet, so no push deploys. *Steps 2 to 6 ran on 30 November 2026.*

1. **CHANGES** (local only) — Record the zip as it came. Unzip it into a new, empty folder. Commit the tree unchanged as the first commit on `main`, before any change:

   ```bash
   unzip <site>-<stamp>.zip -d <a new, empty folder>
   cd <the new folder>/<site>
   git init -b main
   git add -A
   git ls-files | grep -v '^\.claude/' | grep -iE '(^|/)\.env$|\.pem$|\.key$|secret'   # must print nothing
   git commit -m "Import <site> from marketing"
   ```

   The `grep` leaves out `.claude/`, because the generated rule `.claude/rules/secrets.md` always matches. The `secrets` job of `ci` (gitleaks) is the real gate. With this first commit, the review diff shows only your changes, and the tree of marketing stays recoverable. *The import ran on 30 November 2026. The `grep` line is new: it prints nothing on the import tree of the first site.*
2. **CHANGES** — Create the empty repository. Do not add a README, a licence or a `.gitignore`:

   ```bash
   gh repo create oees/<site> --private
   ```

3. **CHANGES** — Allow rebase merges only:

   ```bash
   gh api --method PATCH repos/oees/<site> \
     -F allow_merge_commit=false -F allow_squash_merge=false -F allow_rebase_merge=true
   ```

4. **CHANGES** — Push `main`. It holds only the import commit:

   ```bash
   git remote add origin git@github.com:oees/<site>.git
   git push -u origin main
   ```

5. **CHANGES** — Create the ruleset of step 1.1. Save its JSON in a file outside the repository, for example `/tmp/<site>-ruleset.json`. Then send it. *Ran on 30 November 2026, with the same JSON in a heredoc.*

   ```bash
   gh api --method POST repos/oees/<site>/rulesets --input /tmp/<site>-ruleset.json
   ```

6. **READ-ONLY** — Check the merge methods and the ruleset:

   ```bash
   gh api repos/oees/<site> --jq '{allow_merge_commit, allow_squash_merge, allow_rebase_merge}'
   gh api repos/oees/<site>/rulesets
   ```

7. **CHANGES** — Give the DigitalOcean GitHub app access to `oees/<site>`. Do this in the GitHub settings of the `oees` organisation, under the installed GitHub apps.

### 1.3 Review, and fix on a branch

1. **READ-ONLY** — Read `HANDOFF.md`: **Blocks the launch** first, then **Decisions to check**, then the rest. Read every item under **Data the site stores**, **Migrations** and **Secrets needed**.
2. **CHANGES** (local only) — Make the branch for your changes: `git switch -c harden/<yyyy-mm-dd>`.
3. **READ-ONLY** — Review:
   - Every migration. Each one must work with the code that is already running.
   - Each change to `.do/`, `.github/`, `Dockerfile`, `compose.yml`, `Makefile`, `make/`, `config/settings/`, `pyproject.toml` and `scripts/`. **Decisions to check** must list each one. A new workflow that deploys is a reason to veto.
   - The smoke test of the `image` job. It must request the main pages from **Pages** in `HANDOFF.md`.
   - The code, against the production checklist of the `oees-web-infra` skill (`references/production-checklist.md`). Write each gap as a commit on the branch, or as an item under **Blocks the launch**.
   - The agent configuration: `uvx --from git+https://github.com/oees/agents@v1.0.0 oees-agents check`. It fails if someone edited the generated rules. *Not yet run: verify once.*

   To see the changes against the template, compare the import with the `main` of the template. If the template changed after the owner started, the diff also shows those changes. `TEMPLATE_VERSION` names the version that the owner started from. *Not yet run: verify once.*

   ```bash
   git fetch git@github.com:oees/oees-template.git main
   git diff --stat FETCH_HEAD main -- .do .github Dockerfile compose.yml Makefile make config/settings pyproject.toml scripts
   ```

4. **CHANGES** (local only) — Fix what the owner could not know, on the branch:
   - In `.do/app.yaml`: `name: <site>-prod`, every `github.repo: oees/<site>` (one for each service and job), `db_name` and `db_user` (`<db>`), and `cluster_name`. Take the cluster from its owner (step 3.1).
   - Keep `version: "18"`: it is the major version of the cluster. If the cluster moves to another major, change `version` and the Postgres images in `compose.yml` and `.github/workflows/ci.yml` together, pinned by digest.
   - In `.oees-agents.toml`: the `[project]` name and description. Then run `uvx --from git+https://github.com/oees/agents@v1.0.0 oees-agents update`, and commit the result. *Not yet run: verify once.*
5. **READ-ONLY** — Check each commit of the branch. Rebase and merge lands every commit on `main`, and `ci` checks only the head of the branch. So each commit must pass on its own. On a Mac, use `gmake` (GNU make 3.82 or later). *Not run in this form: a similar script, with the same three variables, ran on 30 November 2026.*

   ```bash
   WT="$(mktemp -d)/percommit"
   git worktree add --detach "$WT" main
   export DATABASE_URL=postgres://<role>@localhost:5432/<database>   # a local Postgres 18
   export DJANGO_SETTINGS_MODULE=config.settings.test
   export MYPY_CACHE_DIR="$(mktemp -d)"
   for c in $(git rev-list --reverse main..HEAD); do
     git -C "$WT" checkout -q --detach "$c"
     (cd "$WT" && gmake lint types test) || { echo "FAILED at $c"; break; }
   done
   git worktree remove --force "$WT"
   ```

   The loop leaves out `migrations-check`, `vendor-check`, `lint-templates`, `messages-check` and `audit`. Add a target if the branch changes its area. Fix a failure in the commit that causes it, then replay the branch. Put fixes to shared tooling (the catalogue format, CI) first in the series. If two branches change translated strings, make the catalogue again after each rebase. Do not merge its conflict blocks.
6. **CHANGES** (local only) — Write `HANDOFF.md`, and the site runbook if the site needs one, after the last code change. Then a reviewer who did not write them checks every command, variable name and step order against the code and the real tools.
7. **CHANGES** — You may change a rule that customers or marketing see: a limit, a lockout, a text, a deadline or an admin permission. Then send marketing one plain message in their language before the launch. List each change, what customers will see, and what customer service must know.

### 1.4 The pull request

1. **CHANGES** — Push the branch, and open the pull request into `main`. *Not yet run: verify once.*

   ```bash
   git push -u origin harden/<yyyy-mm-dd>
   gh pr create --repo oees/<site> --base main --head harden/<yyyy-mm-dd> \
     --title "Import and harden <site>" --body "HANDOFF.md lists what to review."
   ```

2. **READ-ONLY** — Wait until `check`, `secrets` and `image` are green. If a check fails, read its log. Fix the cause on the branch, and push again. *Not yet run: verify once.*

   ```bash
   gh pr checks harden/<yyyy-mm-dd> --repo oees/<site> --watch
   ```

3. Do not merge yet: the database comes first (section 3).

To veto at any point, request changes or close the pull request, and tell the owner what to change.

## 2. The `doctl` context of the `oees` team

Do this once on each laptop. It changes only your local `doctl` configuration. The person does these steps in their own terminal.

1. Choose one way to sign in:
   - **Browser sign-in** (first choice): `doctl auth login --context oees`. No token reaches the terminal. The help of `doctl` 2.0 offers it. *Not yet run: verify once that it works with the `oees` team.*
   - **A token at a hidden prompt.** In the DigitalOcean console, switch to the `oees` team. Open **API**, then **Tokens**. Create a token with a short expiry, for example 7 days. Then run `doctl auth init --context oees`. Paste the token only at its hidden prompt, never at the shell prompt. *Ran on 1 December 2026.*
2. **CHANGES** (local only) — Switch to the context, and check the team. *Ran on 1 December 2026.*

   ```bash
   doctl auth switch --context oees
   doctl account get -o json | jq .team
   ```

If a token reaches a shell prompt, the shell history, a terminal scrollback or the chat, do these steps in order:

1. Revoke the token in the console now.
2. The person closes the terminal pane or tab that holds the token. zsh can write the line to the history when the shell exits. Closing the pane also clears its tmux scrollback.
3. The person opens a new tab and runs `sed -i '' '/dop_v1_/d' ~/.zsh_history`. An agent does not edit the shell history.
4. In the new tab, run `grep -c dop_v1_ ~/.zsh_history`. It prints only a count, and it must print 0. If not, do steps 2 and 3 again.
5. Sign in again with step 1 of the list above.

*On 1 December 2026, the history still held 1 token line after the `sed`. The count of step 4 found it.*

An agent runs its commands in its own terminal tab. It never reads a tab where a person typed a secret: the output of that tab carries the scrollback.

After the launch, remove the context with `doctl auth remove --context oees`, and revoke the token. *Not yet run: verify once.*

## 3. The database

### 3.1 The cluster

1. **READ-ONLY** — Confirm the target cluster with its owner. Do not assume that the template value of `cluster_name` is the target. The org has not decided yet which cluster each class of site uses (decision O-1).
2. **READ-ONLY** — Get the cluster ID, region and version. `doctl` reports the region as `ams3`, the datacenter of the App Platform region `ams`. The major version must be the `version` in the spec (18). *Ran on 1 December 2026.*

   ```bash
   doctl databases list --format ID,Name,Engine,Version,Region
   doctl databases get CLUSTER_ID --format ID,Name,Engine,Version,Region
   ```

### 3.2 The network path

1. **READ-ONLY** — Test the path before any `psql` step. `<cluster host>` is the `Host` of `doctl databases connection CLUSTER_ID`. The `-G` flag is for the `nc` of macOS. *Ran on 1 December 2026.*

   ```bash
   nc -z -G 5 -w 5 <cluster host> 25060; echo "exit=$?"
   ```

2. If it times out, ask the owner of the cluster to check that the egress addresses of your network are in its Trusted Sources.
3. A company proxy can send the traffic through another address. *On the first site, the cluster did not answer on port 25060 while the company proxy was on. Both egress addresses of the laptop were in the Trusted Sources, and the port worked to other hosts. The cause is not known.*
4. Never turn off a company proxy to reach a database. Until the org approves a path (decision O-3), stop and escalate. Do not agree a launch date without a path, and never improvise one.
5. Never use `doctl databases firewalls replace` (alias `r`). It replaces every rule, and cuts off the other sites on the cluster. Never use `doctl databases firewalls remove` on a rule that you did not add. Use only `append`.

### 3.3 Connect as `doadmin`

*Not yet run: verify once.* On 1 December 2026, every connection used `sslmode=require`, which does not check the certificate. `get-ca` ran only to list its JSON keys.

`doctl` 2.0 masks passwords unless you add `--show`. So a password from `--format URI` is masked, and `psql` cannot sign in with it. This snippet keeps the password in an environment variable of `psql`, not on its command line. `verify-full` checks the certificate of the cluster, so a proxy cannot read the password.

```bash
CA="$(mktemp)"
doctl databases get-ca CLUSTER_ID -o json | jq -r .certificate | base64 -d > "$CA"
read -r H P U D <<< "$(doctl databases connection CLUSTER_ID --format Host,Port,User,Database --no-header)"
PGPASSWORD="$(doctl databases connection CLUSTER_ID --format Password --no-header --show)" \
  psql "host=$H port=$P user=$U dbname=$D sslmode=verify-full sslrootcert=$CA"
```

If `verify-full` fails, record why in `HANDOFF.md`. When you finish the database steps, run `rm -f "$CA"`.

### 3.4 The connection budget

Measure the free connections before you set `instance_count`, the gunicorn workers or the threads. Never size a site without this measurement.

1. **READ-ONLY** — In the `psql` session of step 3.3. *Ran on 1 December 2026.*

   ```sql
   SHOW max_connections;
   SHOW superuser_reserved_connections;
   SHOW reserved_connections;
   -- Background processes do not use a connection slot: count client backends only.
   SELECT count(*) AS in_use FROM pg_stat_activity WHERE backend_type = 'client backend';
   -- CONNECTION LIMIT applies to each role, so look at each role.
   SELECT datname, usename, count(*) FROM pg_stat_activity
     WHERE backend_type = 'client backend' GROUP BY 1, 2 ORDER BY 3 DESC;
   ```

   A plain `count(*)` on `pg_stat_activity` also counts the background processes. *On 1 December 2026, it gave 10 free connections instead of 22.*
2. Do the math. Write it as a comment next to `instance_count` in `.do/app.yaml`, on the branch of step 1.3, before the merge:
   - free = `max_connections` − `superuser_reserved_connections` − `reserved_connections` − `in_use`.
   - web = instances × workers × threads. `CONN_MAX_AGE` keeps one connection open for each thread. `config/gunicorn.py` sets the workers, and a sync worker has 1 thread.
   - peak = 2 × web + 1 for each job that can run: `migrate`, `purge-login-attempts` and each other scheduled job. Old and new instances overlap in a rollout, so the web part counts twice.
   - limit = peak + 2, for `doctl apps console`.

   *Example: 2 instances × 3 sync workers × 1 thread give web = 6. With `migrate` and one scheduled job, peak = 2 × 6 + 2 = 14, and limit = 16.*
3. The limit must be smaller than the free connections, with room for the busy times of the other sites. Your reading is one moment only.
4. If it does not fit, choose one of these, and agree it with the owner of the cluster:
   - Fewer threads, workers or instances, in a pull request.
   - A PgBouncer pool. Set `CONN_MAX_AGE` to 0 in `config/settings/base.py`. A pool in transaction mode also needs `DISABLE_SERVER_SIDE_CURSORS`, and it does not accept the `statement_timeout` option.
   - A larger node. A resize interrupts every site on the cluster for a short time.
5. If the site uses gthread workers with few threads, set `worker_connections` equal to the threads, and `keepalive = 0`. If not, a slow request makes other requests, and the `/healthz` probe, wait.
6. Make the code defaults equal to the production values, or state each value in the spec. *Example: the code default of the first site was 4 threads, and production used 1.*

### 3.5 Create the database and its user

1. **CHANGES** — Create them. `doctl` 2.0 masks the password by default: do not add `--show`. `doctl databases user create` has no `--format` flag. Do not record the password: App Platform reads it through the `${db.DATABASE_URL}` binding. *Ran on 1 December 2026.*

   ```bash
   doctl databases db create CLUSTER_ID <db>
   doctl databases user create CLUSTER_ID <db>
   ```

2. **CHANGES** — In the `psql` session of step 3.3, as `doadmin`, let the user create tables in its own database. If the cluster already has a pattern for each app, use it instead. *The `GRANT` and the `ALTER ROLE` ran on 1 December 2026. The `SELECT` is not yet run: verify once.*

   ```sql
   \c <db>
   GRANT USAGE, CREATE ON SCHEMA public TO <db>;
   -- Cap this site, so that it never takes the connections of the other sites.
   ALTER ROLE <db> CONNECTION LIMIT <the limit of step 3.4>;
   SELECT rolconnlimit FROM pg_roles WHERE rolname = '<db>';  -- must return the limit
   -- Optional: only the user of this app can connect to this database.
   -- REVOKE CONNECT ON DATABASE <db> FROM PUBLIC;
   -- GRANT CONNECT ON DATABASE <db> TO <db>;
   ```

3. If DigitalOcean refuses the `ALTER ROLE`, write "no connection limit" under **Blocks the launch** in `HANDOFF.md`. The limit is the only cap that keeps this site from the connections of the other sites.
4. If a later pull request changes the math of step 3.4, change the limit in the same release.

Never use `doadmin` as the user of the app. It is the cluster superuser, and it reaches the data of every site on the cluster.

## 4. Merge, and the first deployment

1. **READ-ONLY** — Check the spec on the branch. *`spec validate` ran on 1 December 2026.*
   - `doctl apps spec validate .do/app.yaml` exits 0.
   - `cluster_name`, `db_name`, `db_user`, `name` and each `github.repo` are right.
   - No secret has a value.
   - No single secret turns on a flow of personal data that waits for an approval. If the spec already holds the endpoint of such a service, remove the endpoint from the spec.
2. **CHANGES** — When the checks are green and the reviewer approved, a human merges with rebase (step 1.1). No app exists yet, so nothing deploys.
3. **CHANGES** — Create the app from the merged `main` only. A spec from before the merge can bind the wrong cluster. The output gives the app ID. *Ran on 1 December 2026.*

   ```bash
   git fetch origin && git switch main && git merge --ff-only origin/main
   git log -1 --oneline                         # the last commit of the pull request
   grep -n 'cluster_name' .do/app.yaml          # the target cluster
   doctl apps create --spec .do/app.yaml --format ID,Spec.Name,DefaultIngress,Created
   ```

4. **READ-ONLY** — Read the app. The default ingress stays empty until a deployment succeeds. *Ran on 1 December 2026.*

   ```bash
   doctl apps get APP_ID --format ID,DefaultIngress,ActiveDeployment.ID
   ```

5. **CHANGES** — Add the app to the Trusted Sources of the cluster at once. Use only `append` (step 3.2). Count the rules before and after: only one rule must be new. *Ran on 1 December 2026.*

   ```bash
   doctl databases firewalls list CLUSTER_ID -o json | jq length
   doctl databases firewalls append CLUSTER_ID --rule app:APP_ID
   doctl databases firewalls list CLUSTER_ID -o json | jq length
   ```

   `doctl databases firewalls list` does not accept `--no-header`. With it, the command errors, and a `grep` over the error reports a false "not found".
6. **READ-ONLY** — Read the result of the first deployment. *The commands ran on 1 December 2026.*

   ```bash
   doctl apps list-deployments APP_ID --format ID,Cause,Phase,Progress,Updated
   doctl apps get-deployment APP_ID DEPLOYMENT_ID -o json | jq '.[0].progress.error_steps'
   doctl apps logs APP_ID <component> --type build --deployment DEPLOYMENT_ID
   doctl apps logs APP_ID migrate --type deploy --deployment DEPLOYMENT_ID
   ```

   What you can see:
   - **The deployment fails at `migrate`. This is expected**, because `DJANGO_SECRET_KEY` has no value until section 5. The build succeeds. Then the deployment fails in its deploy phase, at the `PRE_DEPLOY` job `migrate`, so `web` does not roll out. `list-deployments` shows the phase `ERROR`. The deploy log of `migrate` ends with one of these lines:
     - `django.core.exceptions.ImproperlyConfigured: Set the DJANGO_SECRET_KEY environment variable`, if App Platform leaves out the variable;
     - `django.core.exceptions.ImproperlyConfigured: The SECRET_KEY setting must not be empty.`, if App Platform sets it to an empty value.

     *No launch has seen this failure on App Platform yet: on the first site, the build failed first. The two lines come from a local run of `migrate` with the production settings, on 2 December 2026. Write the real line in `HANDOFF.md`.*
   - **A Postgres connection error at `migrate`** means that the app is not in the Trusted Sources yet. Do step 5, then step 8.
   - **A build error is a real defect.** Stop, and read the build log. *On the first site, the build failed with `error: No pyproject.toml found in current directory or any parent directory`. The App Platform builder ignores `RUN --mount`.*
   - **A CANCELED deployment after a save of the variables** is normal (section 5).

   Write what you saw under **Production** in `HANDOFF.md`, so that the next launch can compare.
7. **CHANGES** — Set the secrets (section 5).
8. **CHANGES** — If no deployment started, start one. *Not yet run: verify once.*

   ```bash
   doctl apps create-deployment APP_ID
   ```

9. **READ-ONLY** — Verify. *Ran on 1 December 2026.*

   ```bash
   doctl apps list-deployments APP_ID                 # the newest deployment is ACTIVE
   doctl databases firewalls list CLUSTER_ID -o json  # the app is present
   doctl databases db list CLUSTER_ID                 # <db> is present
   doctl apps get APP_ID --format DefaultIngress      # prints a host now
   curl -s -o /dev/null -w '%{http_code}\n' https://<default ingress host>/healthz   # 200
   ```

   With a `PRIMARY` domain, pages on the default `ondigitalocean.app` host answer 400. `/healthz` and `/readyz` answer on every host.
10. **CHANGES** — Create the DNS record (section 6). Do it only now: the CNAME target is the default ingress host, and it exists only after a deployment succeeds.

## 5. Secrets

1. **CHANGES** — Open the app, then **Settings**, then **App-Level Environment Variables**, then **Edit**. Set every secret in this one Edit, tick **Encrypt** for each, and save once. The app level gives the values to the jobs too. *Ran on 1 December 2026.*

   | Secret | Value |
   |---|---|
   | `DJANGO_SECRET_KEY` | `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`. Never use `get_random_secret_key()`: a key that starts with `$` breaks django-environ. |
   | `AXIOM_TOKEN` | An ingest-only Axiom token for the dataset of the site, and for no other dataset. Create the dataset first, in EU Central 1 with 90-day retention, named in PascalCase like `SiteProd`. Then set the same name in `AXIOM_URL` in `.do/app.yaml`. The `oees-axiom-setup` skill creates the dataset, the labels, the standard monitors and the dashboard, and prepares the token form. Step 5.3 applies. Without the token, the logs stay in App Platform only. |
   | Each name under **Secrets needed** in `HANDOFF.md` | As the hand-off says. Keep the value only in the password manager and in App Platform. |

2. Tell the person who watches the deployments:
   - Each save starts a new deployment, and cancels the deployment that runs. *On 1 December 2026, two deployments showed CANCELED for this reason.*
   - The list keeps old failed and cancelled deployments. Only the newest one counts.
3. Never set the token of an outside service that receives personal data before the written go of the data protection officer (**Approvals** in `HANDOFF.md`). Pseudonymous ids count as personal data.
4. Check a secret by the behaviour that it turns on, never by the length of its encrypted value. After each secret change, count the failure lines of the integration in the runtime log.

## 6. The domain (Cloudflare, DNS-only)

1. Agree the hostname with the owner.
2. **CHANGES** — Add the `domains:` block (`type: PRIMARY`) to `.do/app.yaml` in a pull request. After the merge, apply it as in section 8. `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` follow the primary domain through `${APP_DOMAIN}` and `${APP_URL}`.
3. **READ-ONLY** — Before you add the record, check if it already exists. Ask the authoritative nameservers of the zone first, then the public resolvers. Never call a record wrong from a recursive answer only: it can be an old cached state. *Ran on 1 December 2026.*

   ```bash
   dig +short NS <zone>
   dig +short +norecurse A <name> @<each nameserver>
   dig +short A <name> @1.1.1.1
   dig +short A <name> @8.8.8.8
   ```

4. Use a DNS-only record (grey cloud). The site counts each client by `DO-Connecting-IP`. With the proxy, that header holds a Cloudflare address, so every limit and the admin lockout break. The proxy can also break the strict CSP and cache personal pages.
5. **CHANGES** — In Cloudflare, open the zone, then **DNS**. Add one record:
   - Type: `CNAME`.
   - Name: the name of the site. For the apex, use `@`: Cloudflare flattens a CNAME at the apex.
   - Target: the default ingress host, without `https://`.
   - Proxy status: **DNS only**.

   *Not run on the first site: the record already existed.*
6. **READ-ONLY** — Wait until App Platform shows the domain as active, with its certificate. Then this command prints 200. *Ran on 1 December 2026.*

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://<domain>/healthz
   ```

7. Know the negative cache. A resolver that asked before the record existed keeps "not found" for up to the SOA minimum of the zone. The SOA minimum is the 7th field of this answer. *Ran on 1 December 2026.*

   ```bash
   dig +short SOA <zone> @<a nameserver>
   ```

   Before you tell people that the site is live, check it from 1.1.1.1 and 8.8.8.8. Then tell marketing, in plain words: "If the site does not open yet, wait <the SOA minimum> or restart the computer." Never ask marketing to open a terminal. On your own Mac, you can clear the cache with `sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder` (*ran on 1 December 2026*). A browser can have its own DNS cache too: restart it.

If a site must use the Cloudflare proxy, it needs a code change and a separate review:

- The client-address helper trusts `CF-Connecting-IP` only from the Cloudflare ranges.
- SSL is Full (strict).
- Rocket Loader, Email Obfuscation and every script injection are off.
- No cache rule covers HTML.

## 7. After the first deployment

1. **READ-ONLY** — Smoke test. Take the paths from **Pages** in `HANDOFF.md`. *Not run in this form. On 1 December 2026, the launch checked `/healthz` and the headers of one response by hand.*

   ```bash
   SITE=https://<domain>
   for path in /healthz /readyz / <the main pages>; do
     curl -s -o /dev/null -w "%{http_code} $path\n" "$SITE$path"
   done
   curl -s -D - -o /dev/null "$SITE/<a page>" \
     | grep -i -E '^(cache-control|content-security-policy|strict-transport-security):'
   ```

   - Each path answers 200. An unknown path shows the 404 page of the site.
   - Take the expected headers from the tests of the app, not from memory. The order of the CSP directives can differ.
   - For a staff-only site, an anonymous visitor gets the login page.
2. **CHANGES** — Use each form once in a private browser window, with synthetic data. Then delete the test record in `/admin/`. In the browser console of each page, there must be no Content Security Policy errors.
3. **CHANGES** — If the owner reads the stored data in `/admin/`, make the staff accounts:
   1. Make a superuser for tech only. You type the password yourself. *Not yet run: verify once.*

      ```bash
      doctl apps console APP_ID web
      python manage.py createsuperuser
      ```

   2. In `/admin/`, create the groups that **Admin access** in `HANDOFF.md` gives. Create a staff account for each person, and give it the one group that `HANDOFF.md` names. If `HANDOFF.md` gives no group, give only the view permission on the models of the site. Do not make these accounts superusers.
   3. Send each password through the password manager, never in chat or email.
   4. Tell each person about the admin lockout. After 5 wrong passwords, django-axes locks the username on that address, or the address for every username, for 1 hour. [`troubleshooting.md`](troubleshooting.md) gives the unlock commands.
4. **CHANGES** — If `HANDOFF.md` says that the site is staff-only, decide how staff log in: a Django account for each person (not staff, no admin access), or the company login. Then create the accounts, or connect the company login in a pull request.
5. **CHANGES** — On the day of `doctl apps create`, open the app in the console, and set the destination of each alert. `.do/app.yaml` holds the rules, but not the destinations. Write the destination under **Production** in `HANDOFF.md`. No alert covers "too many connections for role" yet. Visitors see that error as the error page. Write it under **Decisions to check**.
6. **CHANGES** — The forged-header test. Run it only from a network that no staff member uses: it can lock that network out of `/admin/` for 1 hour. The limits of the public forms and the admin lockout trust `DO-Connecting-IP`. Nobody has recorded yet whether App Platform replaces a forged value. Until this runbook records a dated result for the template, run the test for each site, after the staff accounts exist. Section 10 of `references/tech-launch.md` in the `oees-web-infra` skill has the steps and the unlock commands.
7. **READ-ONLY** — After the first run of each scheduled job, for example `purge-login-attempts`, list its runs. Then read the log of one run, and find its summary event. *Ran on 1 December 2026.*

   ```bash
   doctl apps list-job-invocations APP_ID --job-name <job> -o json \
     | jq -r '.[] | "\(.id) \(.phase) \(.created_at)"'
   doctl apps logs APP_ID <job> --type job --job-invocation <invocation id>
   ```

   The help of `doctl` 2.0 lists no `job` type: it names only `--job-invocation`. If `--type job` gives an error, leave it out.
8. **READ-ONLY** — If `AXIOM_TOKEN` is set, check that the logs reach Axiom. In Axiom, run `['<Dataset>'] | summarize count()` over the last 15 minutes. One line or more is a pass. *Ran on 2 December 2026, on the advent calendar.* If no line arrives, search the runtime log of the app for `axiom_send_failed`, and read its `error`:

   | `error` | Cause | Fix |
   |---|---|---|
   | `HTTP 404` | The dataset in `AXIOM_URL` does not exist in EU Central 1. The name is case-sensitive. | Correct `AXIOM_URL`, then apply the spec (section 8). *This was the cause on the advent calendar on 2 December 2026.* |
   | `HTTP 401` or `HTTP 403` | The token is wrong, or it cannot ingest into this dataset. | Create a new ingest-only token for the dataset, and set it again (step 5.1). |
   | Another value | The network, or Axiom. | Check again later. The shipper drops a batch that fails; it does not retry. |

   If the deployment fails and its log says `AXIOM_URL must be https://eu-central-1.aws.edge.axiom.co/v1/ingest/<dataset>`, the URL names another host, region or path. App Platform keeps the previous deployment. Correct `AXIOM_URL`, then apply the spec (section 8). If the app runs, has no `axiom_send_failed` line and sends no data to Axiom, then `AXIOM_TOKEN` or `AXIOM_URL` is empty in that app.

## 8. Change the app configuration

A merged change to `.do/app.yaml` does not change the app by itself. Apply it after the merge. Start from the live spec, because only the live spec holds the secrets. *Not yet run: verify once.*

1. **READ-ONLY** — `doctl apps spec get APP_ID > /tmp/<site>-live.yaml`. In it, each secret has an encrypted value (`EV[…]`).
2. In `/tmp/<site>-live.yaml`, make the change that the pull request made to `.do/app.yaml`, and nothing else. Keep every `EV[…]` value as it is. A new secret gets its key and `type: SECRET`, with no value.
3. **READ-ONLY** — `diff /tmp/<site>-live.yaml .do/app.yaml`. Only the secret values, and fields that App Platform adds by itself, may differ. Anything else came from the console: bring it into `.do/app.yaml` in a pull request.
4. **READ-ONLY** — `doctl apps propose --spec /tmp/<site>-live.yaml --app APP_ID`. It checks the spec against the existing app, and it deploys nothing. Do not use `doctl apps spec validate` here: it checks the spec as a new app, so it rejects the encrypted values with `secret env value must not be encrypted before app is created`. *Both ran on 2 December 2026, on the advent calendar.*
5. **CHANGES** — `doctl apps update APP_ID --spec /tmp/<site>-live.yaml`. This replaces the whole configuration of the app, and deploys it. Never apply `.do/app.yaml` itself to an existing app: it has no secret values, so the update would remove them.
6. **CHANGES** — For a new secret, set its value in the console as in step 5.1. Then remove `/tmp/<site>-live.yaml`.
7. If the change adds a job, or changes `instance_count`, the workers or the threads, do step 3.4 again. Change the `CONNECTION LIMIT` of the role in the same release (step 3.5).

## 9. Later rounds

The owner continues from the last zip that they have, not from `main`. So the changes that you make on `main` are not in their copy.

- After each merge, send the owner a zip of `main` to continue from. *Not yet run: verify once.*

  ```bash
  git archive --format=zip --prefix=<site>/ -o <site>-main.zip main
  ```

- Import each new zip on a new branch from `main`, and open a pull request into `main`. *Not yet run: verify once.*

  ```bash
  unzip <site>-<stamp>.zip -d <a new, empty folder>
  git switch main && git pull --ff-only
  git switch -c import/<yyyy-mm-dd>
  rsync -a --delete --exclude .git <the new folder>/<site>/ ./
  git add -A && git commit -m "Import <site> from marketing"
  git push -u origin HEAD
  ```

- Review the pull request as in section 1.3. Look for lines that the import removes. An import from an old copy undoes your changes, for example the database settings in `.do/app.yaml`.
