# Troubleshooting a deploy: Django site

Start with the app's **Activity** tab in the DigitalOcean console: it lists each deployment with its logs. For more, run these **read-only** commands:

```bash
doctl apps list-deployments APP_ID              # ACTIVE or ERROR?
doctl apps logs APP_ID web --type build         # build failures
doctl apps logs APP_ID migrate --type deploy    # the PRE_DEPLOY migrate job
doctl apps logs APP_ID web --type run           # runtime errors
doctl apps spec get APP_ID                      # the live config
```

The step numbers below are the steps of [`deploy-runbook.md`](deploy-runbook.md).

Never use `doctl databases firewalls replace` (alias `r`): it replaces every rule, and cuts off the other sites on the cluster. Never use `doctl databases firewalls remove` on a rule that you did not add. Use only `append`.

## The import and the first deploy

| Symptom | Likely cause | Fix |
|---|---|---|
| `psql` cannot sign in as `doadmin` with a password from `doctl` | `doctl` 2.0 masks passwords unless you add `--show`, also in `--format URI` | Connect as in step 3.3. The password goes into an environment variable of `psql`, never on its command line. |
| `psql` or `nc` to port 25060 times out | The egress address of your network is not in the Trusted Sources of the cluster, or a company proxy sends the traffic through another address | Ask the owner of the cluster to check the Trusted Sources (step 3.2). Never turn off a company proxy to reach a database: stop and escalate. |
| `doctl databases user create` refuses `--format` | The command has no `--format` flag | Leave out the flag (step 3.5). |
| `doctl databases firewalls list` errors, and a `grep` over it reports "not found" | The command does not accept `--no-header` | Use `doctl databases firewalls list CLUSTER_ID -o json`. |
| The build fails with `error: No pyproject.toml found in current directory or any parent directory`, but the `image` check of `ci` passed | The App Platform builder ignores `RUN --mount`, so a bind-mounted file is missing. Docker Buildx in `ci` supports it | Copy the files with `COPY` before the `RUN` step that needs them. Never use `RUN --mount` in the `Dockerfile`. |
| The first deploy fails at `migrate`. The log ends with `ImproperlyConfigured: Set the DJANGO_SECRET_KEY environment variable` or `The SECRET_KEY setting must not be empty.` | Expected on the first deploy: the secret has no value yet | Set the secrets (step 5.1). Then start a deployment if none started (step 4.8). |
| The first deploy fails at `migrate` with a Postgres connection error | The app is not in the Trusted Sources of the cluster yet | Do step 4.5 (`append` only), then step 4.8. |
| A deployment shows CANCELED | A save of the app-level variables started a new deployment, and cancelled the deployment that ran | Normal. Only the newest deployment counts. Set every secret in one Edit, and save once (step 5.1). |
| A timeout on a later deploy, or `/readyz` returns 503 | The firewall rule is gone, a URL is pasted instead of bound, or the regions differ | Use `${db.DATABASE_URL}` only. Keep `region: ams`: the cluster is in `ams3`, the datacenter of `ams`. Check `doctl databases firewalls list CLUSTER_ID -o json`. |
| "database … does not exist" | Nobody created the database. The spec does not create it on a shared cluster | Do step 3.5. |
| "permission denied for schema public" | The app user cannot create tables | Do step 3.5. |
| "too many connections for role" in the log, and visitors see the error page | The site holds more connections than the `CONNECTION LIMIT` of its role. A rollout, a job or `doctl apps console` added to the web connections | Do the math of step 3.4 again with the live values. Lower the workers, the threads or the instances in a pull request, or agree a larger limit with the owner of the cluster (step 3.5). |
| The migrate job tries to create a user and fails | `db_user` is missing from the `databases:` block | Pin `db_user` to the site's own user. Never `doadmin`. |
| `/healthz` is 200 but pages return 500 | The tables do not exist: no `migrate` job, it failed, or a migration is not committed | Check the `migrate` deploy log. `make check` fails on a model change without a migration. |
| The app does not start, and the log says that `SECRET_KEY` is empty | The secret has no value in App Platform, or someone applied `.do/app.yaml` itself and removed it | Set it in the console (step 5.1). Apply spec changes only from the live spec (section 8). |
| A merge did not deploy | `deploy_on_push` is off in the live spec, or the DigitalOcean GitHub app cannot read the repository | Check `doctl apps spec get APP_ID` and the repository access of the GitHub app (step 1.2.7). |

## The running site

| Symptom | Likely cause | Fix |
|---|---|---|
| A staff user cannot sign in to `/admin/`. The login answers 429, and the log has `admin_login_locked` | The admin lockout (django-axes): 5 wrong passwords for this username from this address, or 5 wrong passwords from this address for any usernames. An office address counts the typos of all its staff. The lock lasts 1 hour, also for the right password | Wait 1 hour from the 5th failure, or unlock now. Run `doctl apps console APP_ID web`. For one username, run `python manage.py axes_reset_username <username>`. For an address, run `python manage.py axes_reset_ip <address>`. Give the address in the form that the site stores: an IPv4 address unchanged, an IPv6 address as the first address of its /64, for example `2001:db8:1:2::`. To see the stored addresses, run `python manage.py shell -c "from axes.models import AccessAttempt; print(list(AccessAttempt.objects.values_list('username', 'ip_address', 'failures_since_start')))"`. |
| 400 Bad Request on the custom domain | The hostname is not in `DJANGO_ALLOWED_HOSTS` | Keep `DJANGO_ALLOWED_HOSTS: ${APP_DOMAIN}` and make the domain `PRIMARY`. |
| Pages answer 400 on the default `ondigitalocean.app` host | Normal with a `PRIMARY` domain: `DJANGO_ALLOWED_HOSTS` holds only the custom domain | Use the custom domain. `/healthz` and `/readyz` answer on every host. |
| The custom domain does not open for some people, but `dig` at the nameservers of the zone finds it | A resolver keeps an old "not found" for up to the SOA minimum of the zone | Wait for the SOA minimum (step 6.7). Check from 1.1.1.1 and 8.8.8.8 before you call the record wrong. |
| "CSRF verification failed" on forms | The origin is not in `DJANGO_CSRF_TRUSTED_ORIGINS` | Keep `DJANGO_CSRF_TRUSTED_ORIGINS: ${APP_URL}`. |
| Pages show English instead of Spanish | The catalogues were not compiled, or a string has no translation | The image build compiles them. `make check` fails on untranslated entries. |
| A page loads a font, map or script but the browser blocks it | The origin is not in the Content Security Policy | Add the origin in `config/settings/csp.py` with a comment giving the reason. Review it like code. |
| Tests pass in CI, but SQL fails in production | The cluster runs another Postgres major than CI | Match the Postgres images in `compose.yml` and `ci.yml` to the cluster. |
| `.do/app.yaml` and the live app differ | Someone changed the app in the console, or nobody applied a merged spec change | Compare `doctl apps spec get APP_ID` with `.do/app.yaml`. Fix the file in a pull request, then apply it (section 8). |
| A secret is in a zip or in git | Committed or zipped by mistake | Rotate it now. If it reached git, scrub the history. |
| Personal data reached Axiom: an email, a name or a phone in a log line | A log event or an error message holds a value that no key or mask covers | This is a leak. Follow the data-protection rule: 1. Tell the data protection officer (dpd@octopusenergy.es) the same day. 2. Purge the dataset. Axiom deletes data only by age or as a whole dataset, so an Axiom org admin chooses one: trim the dataset to remove everything older than a duration (Axiom API `POST /v1/datasets/<Dataset>/trim`), or delete the dataset and create it again. Both are permanent, take hours, and remove clean lines too. The same lines are also in the runtime log of App Platform, which keeps them for a short time. 3. Close the path: redact the field or add a mask, with a test, and deploy. To stop new lines before the fix deploys, empty `AXIOM_TOKEN` in App Platform. Record what you did under **For review** in `HANDOFF.md`. |
