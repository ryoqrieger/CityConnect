# CityConnect

Built with Django, PostgreSQL (Neon) and Vercel.

## What even is this?

This is a social app for people who live in the same city and somehow still don't know each other.

You sign up, pick your interests, and it shows you people in your city (or your exact neighborhood) who are into the same stuff. Add them, mail them, join the same groups, show up to the same events, rate each other after. Think tiny local internet with its own mod team and no algorithm gaslighting you.

But it's not just a CRUD app. Lowkey, a lot is happening behind the scenes:

- Every query is **hand-written SQL**. No ORM. A test scans the whole codebase and fails if anyone builds a query out of strings.
- The **last event spot can't be oversold**. Eight people hit "join" at the same millisecond and exactly the right number get in.
- The **last admin can't be removed**, even if two admins try to demote each other at the exact same time.
- **Five real design patterns** (Decorator, Adapter, Singleton, Strategy, Factory), each solving an actual problem.
- **Zero inline styles, zero inline scripts.** A strict Content-Security-Policy blocks them and a test keeps it that way. No cap.
- **805 tests** that run on their own separate database, so my real data never gets touched.

## What's in the app

| Section | What you get |
|---|---|
| Accounts | Email-verified signup (6-digit code), rate-limited login, password reset by email, change password |
| Settings | Privacy choices, change email, sign out everywhere, download your data, delete your account |
| Profile | Bio, interests, city, neighborhood, profile photo (stored in the database itself) |
| Find People | Everyone in your city or neighborhood, ranked by shared interests, plus "people you may know" from mutual friends |
| Friends | Send, accept, decline, cancel, remove. Restricted accounts can't be added |
| Mail | Proper email-style Inbox, Sent and Bin with replies, restore and permanent delete, search, bulk actions, mark unread. Friends only |
| Groups | Public or private, posts, comments, group admins, member management, invitations. A group never ends up without an admin |
| Events | Made by group admins, limited spots, join and leave, tabs for upcoming, going, my groups, past. Waitlist when full, calendar download, reminders |
| Notifications | Friend requests, accepts, new mail, events, waitlist spots, group invites and "an admin removed your stuff" notices. Badges update on their own |
| Ratings | 1 to 5 stars and a comment, only for friends or people you've been to an event with |
| Search | People and groups in one bar. Private stuff stays hidden, weird characters can't break it |
| Safety | Report people or content, block people |
| Admin panel | Live dashboard with 30-day charts, report queue, restrict or promote users, delete content with a reason, full activity log |
| Comfort | Dark mode, install it like an app, friendly offline page |

The look is neo-brutalist: thick black borders, hard shadows, loud flat colors on cream. It's a little too much, on purpose.

## Architecture

It's a server-rendered **Django** project split into small apps. The big idea: **the database is the source of truth.** Django only handles the boring plumbing it's great at (sessions, CSRF, flash messages, static files) and everything else is plain Python plus plain SQL.

### The big picture

```mermaid
flowchart LR
    B([browser]) -->|HTTPS| V[Vercel<br/>Django function]
    V --> MW[middleware<br/>headers, session, CSRF, current user]
    MW --> VIEW[views + decorators]
    VIEW --> SVC[services + patterns]
    SVC --> REPO[repositories<br/>raw SQL]
    REPO <-->|psycopg2| DB[(Neon Postgres)]
    SVC -.->|email adapter| SMTP[Gmail SMTP]
    V -.->|WhiteNoise| B
```

### What happens when someone opens a page

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant M as Middleware
    participant V as View
    participant R as Repository
    participant D as PostgreSQL

    U->>M: GET /groups/12/
    M->>R: load the signed-in user
    R->>D: SELECT ... FROM users
    D-->>R: fresh user row
    M->>V: request.current_user attached
    V->>V: decorators check login, rate limit, admin
    V->>R: get what this page needs
    R->>D: parameterised SQL
    D-->>R: rows as dicts
    V-->>U: HTML + security headers
```

### The 3 rules every app follows

1. **`views.py` talks HTTP only.** Read the request, call the layers below, pick a template.
2. **`repository.py` is the only place SQL lives.** Want to know why a page is slow? It's right there.
3. **Templates just display.** They never decide anything.

The apps: `core` (db helper, limiter, decorators, adapter, headers, search), `accounts`, `social`, `mail`, `groups`, `events`, `notifications`, `ratings`, `reports` and `adminpanel`.

> **Small flex:** the signed-in user is re-read from the database on **every** request. So when an admin restricts someone, they get kicked out of the session they already had open, instantly. And a freshly promoted admin gets in without logging out and back in.

### The guardrail chain (it's giving "nobody breaks this")

| Thing | The rule | How it's enforced |
|---|---|---|
| Last event spot | Only one person can take it | Row lock (`SELECT ... FOR UPDATE`) inside the transaction |
| Last admin | Can never be removed or restricted | Same row locks, so even a simultaneous double-demote loses |
| Notifications | Can fail without hurting anything | Best-effort: the mail, event or request still goes through |
| Activity log | Can fail without blocking a moderation action | Best-effort: the failure is logged instead |
| Deleted admin | Their history stays | The log keeps their name and nulls the link |
| Restricted user | Out of the app immediately | Checked on every request, not just at login |

### Data model

Plain Postgres tables from one file, `schema/schema.sql`, plus one file of demo data. No migrations for the app's own tables.

| Group | Tables |
|---|---|
| Places | `city`, `neighborhood` |
| People | `users`, `interest`, `user_interest` |
| Social | `friendship`, `friendrequest`, `mail`, `user_block` |
| Groups | `grouptable`, `group_interest`, `user_group`, `group_invite`, `grouppost`, `groupcomment` |
| Events | `event`, `event_participation`, `event_waitlist` |
| Feedback | `user_rating`, `notification` |
| Admin and safety | `admin_log`, `report`, `rate_limit`, `email_change` |

Logins live in a signed cookie and rate limits in `rate_limit`, so a click does not cost extra database trips.

### The patterns

#### Decorator: `core/decorators.py`

- `login_required_custom` sends guests to login and remembers where they were headed
- `admin_required` stacks on top and shows a styled 403 to non-admins
- `rate_limited` counts attempts per scope
- They stack, so protecting a new page is one line above the view

#### Adapter: `core/email_service.py`

- The app sends emails (signup codes, resets, welcome) and doesn't care how
- `EmailService` talks to an abstract `EmailAdapter` that only has `send`
- `DjangoEmailAdapter` plugs Django's mail backend into it: console in dev, Gmail SMTP in production
- Switching providers means writing one adapter and touching nothing else. Tests use a fake adapter that just records what would've been sent

#### Singleton: `core/services.py`

- `ServiceRegistry` is built exactly once and shared everywhere as `services`
- One configured email service, and no module quietly makes its own copy

#### Strategy: `accounts/matching.py`

- Privacy choices (who sees your profile, who can mail you) are strategies too, in `accounts/privacy.py`
- Find People can scope by **city** or **neighborhood**
- Each scope is its own class that builds its own location filter, and a registry picks one by name at runtime
- Unknown name falls back to city. A new scope is one new class and the view never changes

#### Factory: `notifications/factory.py`

- You say what happened and who it's for, the factory builds the message and link

```python
notify('friend_request', receiver_id, sender_name='ria')
notify('content_removed', author_id, kind='post', label='Hikers', reason='Spam')
```

- Each type has its own creator class, unknown types and missing details raise clear errors, and new types plug in by registering a creator

### Auth and sessions

CityConnect skips Django's built-in user model. The `users` table is the source of truth, passwords are PBKDF2 hashes, and the signed session cookie holds the user id plus a password fingerprint, so changing your password signs out other devices. `request.current_user` is `None` for guests and a dict for members. Cookies are `HttpOnly`, `SameSite=Lax`, and `Secure` in production.

### The admin panel

- **Dashboard:** users, restricted accounts, admins, groups, events (and how many are upcoming), posts, comments, ratings, new signups, and charts of sign-ups, mails, events and reports for the last 30 days
- **Reports:** a queue of what people flagged, handled in the same place as moderation
- **Users:** filter, search, then restrict, unrestrict, promote or demote. You can't restrict an admin, can't promote a restricted user, and can't touch your own account
- **Moderation:** delete groups, events, posts, comments and ratings with a confirm page and an optional reason. Deleting a group makes you type its name first
- **Activity log:** every action with who, what, to whom and why
- The owner gets a notification with the reason when their content is removed, and admin actions are rate limited too

### Security

- Every response carries a **Content-Security-Policy** (`script-src 'self'`, no inline anything, no framing), plus `X-Frame-Options`, `X-Content-Type-Options`, a referrer policy and a permissions policy. HSTS is on in production
- Templates escape output by default, and `|safe` and `mark_safe` are banned by test
- Every form has CSRF protection with a friendly "that page expired" screen
- Login, signup codes, mail, group posts, search, event creation, ratings and admin actions are all **rate limited**
- The `next` redirect parameter only accepts local paths
- **No default settings.** Everything comes from environment variables, so a missing one fails loudly instead of quietly using something weak
- Error reports carry no names, emails, cookies, form data or variable values, and reset links are cut out
- `check_deploy` refuses to approve DEBUG on, a weak secret, wildcard hosts, http cookies, a local database or stale static files. `smoke_test` then pokes the live site from the outside

### Frontend

- **Server-rendered Django templates.** Every page extends one `base.html`. No React, no build step
- **One design system in CSS variables.** Colors, radii, spacing and shadows in a single file, so re-theming is a few-line change
- Five accent colors on cream, with black text anywhere white would fail contrast
- Vanilla JS only for small stuff: mobile menu, alerts, live badges, theme, install button
- Light, dark or follow-the-device theme, set before the page paints so nothing flashes
- Installable app: the service worker saves design files and an offline page, never your private pages
- One self-hosted font and one stylesheet, with menu pages fetched ahead so clicks feel quick
- A tiny skyline icon in the browser tab, because even the tab deserves to look good

### Where it lives

```mermaid
flowchart TB
    GH[GitHub] -->|push| VC[Vercel build]
    VC --> FN[Python function<br/>config/wsgi.py]
    FN --> WN[WhiteNoise<br/>static files]
    FN -->|psycopg2, SSL| NEON[(Neon Postgres)]
    FN -->|SMTP over TLS| SMTP[Gmail SMTP]
    FN -.->|errors| SENTRY[Sentry]
    GH -->|every push| CI[GitHub Actions<br/>all tests]
```

Vercel runs the app as a serverless function in Singapore, close to the database. Serverless functions come and go, so each request opens one short connection and reuses it for every query, instead of keeping a pool that goes stale. Avatars and rate-limit counters live in the database and sessions in the cookie, so nothing important sits on a disk that disappears.

## Project layout

```text
CityConnect/
├── config/                 # settings, urls, wsgi
├── apps/
│   ├── core/               # db helper, limiter, decorators, adapter, registry, middleware, tooling
│   ├── accounts/           # signup, login, passwords, profile, matching strategies
│   ├── social/             # friends and requests
│   ├── mail/               # inbox, sent, bin, search
│   ├── groups/             # groups, posts, comments
│   ├── events/             # events and attendance
│   ├── notifications/      # factory, sender, pages
│   ├── ratings/            # ratings
│   ├── reports/            # reporting people and content
│   └── adminpanel/         # dashboard, moderation, users, activity log
├── templates/              # base.html, per-app pages, error pages
├── static/                 # css, js, fonts, icons
├── schema/                 # schema.sql and dummy_data.sql
├── tests/                  # 805 tests
├── .github/workflows/      # tests on every push
└── vercel.json
```

Custom commands: `run_tests` (safe test run), `check_db` (database health), `check_deploy` (pre-flight safety check), `smoke_test` (checks a live site from outside), `send_event_reminders`, `fix_groups_without_admin` and `send_test_error`.

## Design choices (aka why I built it like this)

- **SQL you can read.** No magic. When a query is wrong, it's right there in the repository file.
- **Fail loud, not weird.** No default settings and no silent fallbacks for secrets.
- **Guardrails over trust.** Anything a race or an admin could break has a lock, a rule and a test.
- **Best-effort for the nice-to-haves.** Notifications and logs can fail without taking the real action down.
- **Tiny stack on purpose.** Fewer moving parts means fewer things breaking at 2am.

## Tests

805 tests, and they do real stuff:

- **Run on every push.** GitHub Actions runs the whole suite against a fresh PostgreSQL.
- **Separate database.** The test command refuses to run unless `TEST_DATABASE_URL` is set, differs from the real database and has "test" in its name. Three independent checks make sure real data can't be touched.
- **Real behavior, not vibes.** Tests log in through the actual login view and hit the actual URLs.
- **Race tests.** Eight threads fight for the last event spot. Two admins demote each other at once. The right number win.
- **Permission sweep.** One test walks every route: guests get redirected, nothing ever 500s, and the admin panel is a 403 for everyone else.
- **Link check.** Every sidebar link and internal link has to resolve for guests, members and admins.
- **Source sweeps.** Tests read the code itself and fail on inline styles, inline scripts, hard-coded secrets, unescaped output or string-built SQL.
- **Mutation checks.** While building it I broke things on purpose (removed a row lock, removed the admin check) to prove the tests notice.

## Tech stack

| Layer | What |
|---|---|
| Backend | Python, Django |
| Database | PostgreSQL (Neon), raw SQL via psycopg2 |
| Email | Django mail backend behind an adapter, Gmail SMTP |
| Frontend | Django templates, CSS variables, vanilla JS |
| Static files | WhiteNoise |
| Hosting | Vercel |
| Checks and alerts | GitHub Actions, Sentry |
| Testing | Django test runner on a separate Postgres database |