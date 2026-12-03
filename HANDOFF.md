# Hand-off to OEES tech

> **Agent:** keep this file current while you work, in English. The OEES tech team reads it first when the zip arrives, and decides from it what to review before they deploy. Replace every `<…>`. Do not delete sections; write "None" where nothing applies.

## The site

| Item | Value |
|---|---|
| Name | `<site>` (the same as `name` in `pyproject.toml`; lowercase, hyphens) |
| What it is for | <one or two sentences> |
| Who can see it | <"anyone", or "OEES staff only: a login on every page"> |
| Owner in marketing | <name> |
| Public address wanted | <hostname, or "not decided"> |
| Launch date wanted | <date, or "not decided"> |
| Template | `oees-template` <version from TEMPLATE_VERSION> |

## Pages

| Path | What it shows | Reads or writes the database |
|---|---|---|
| `/` | <…> | <no> |

## Data the site stores

For each model: what it holds, which fields are personal data, who reads it in `/admin/`, the retention period and how a record gets deleted (the erasure path).

<"None.">

## Personal data

<"None: the site stores no data about visitors." Or: the fields, the purpose, where the data goes after the site, the retention period, and if the data protection officer (dpd@octopusenergy.es) was informed.>

## Security and operations

How the site protects itself and how it runs. Tech reads this part before the deploy and the launch.

### Public forms

Each public form, its limits for each network and hour, and its honeypot field.

<"None: the site has no public form.">

### Admin access

Each staff reader by name, without an email address, with one group (read, edit or export). Tech creates the groups and the accounts.

<"None: nobody reads the data in `/admin/`.">

### Logs

The keys that the logs redact, the masks for personal values, and the tests that prove both. The same lines, after the same redaction, also go to Axiom in EU Central 1 when tech sets `AXIOM_TOKEN`. So list here each field of the site's own log events that holds an id of a person.

<"None: the site logs only the template events.">

### Production

The expected visitors at the busiest moment, the hostname, the DNS owner ("tech to confirm"), the DNS mode, and each scheduled job. Tech adds here the **Preflight** table, the result of the first deployment and the alert destinations (`docs/deploy-runbook.md`).

<…>

## Migrations

Every migration in this zip that is not in the template, with one line on what it does. Flag any that drops, renames or rewrites data.

<"None.">

## Secrets needed

Every entry with `type: SECRET` in `.do/app.yaml` other than `DJANGO_SECRET_KEY` and `AXIOM_TOKEN`, with what it is and where its value comes from. The template brings those two, and the deploy runbook sets them. Tech sets each value in App Platform. Never write a secret value here or in any file.

<"None.">

## Outside services

Every service the site loads or calls: fonts, analytics, tag managers, maps, video embeds, APIs, email. For each one: what it receives from the visitor, if it waits for cookie consent, and each origin added to `config/settings/csp.py`.

<"None.">

## Approvals

Each approval that the launch needs: the lead time from tech, the design note, the data protection officer, legal, and each owner of a price or a prize. Give each one its date and its answer, or "waiting".

<"None.">

## For review

Tech reads this part first: **Blocks the launch**, then **Decisions to check**.

### Blocks the launch

Each item that must close before the launch, with an owner and a date. For example: a legal text that legal has not given yet (privacy policy, cookie notice, consent text, conditions), or an approval that is still waiting.

<"None.">

### Decisions to check

Decisions that tech should check before the deploy. List each one with the reason:

- anything outside the template's stack (a new framework, a library, a service, background jobs);
- every change to `.do/app.yaml`, `.github/`, `Dockerfile`, `compose.yml`, `Makefile`, `make/`, `config/settings/` or `scripts/`;
- every new dependency in `pyproject.toml`;
- prices, tariffs or savings figures on a page, and where they come from;
- files larger than 5 MB.

<"None.">

## Checks

Run on <date>, in <where: for example "the Claude chat workspace, Postgres 18 started locally">.

| Check | Result | Notes |
|---|---|---|
| `make check-fast` | <passed / failed / blocked> | <…> |
| `make check` | <passed / failed / blocked> | <…> |

A blocked check is not a pass. Say what blocked it.
