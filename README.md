# Local demo data

The database seeder creates a small, connected demo dataset across users and
roles, inventory, discounts, carts, POS and e-commerce sales, payments,
delivery tracking, and notifications. It is safe to run more than once and
does not send email or contact a payment provider.

Set `SEED_ADMIN_PASSWORD` in your local `.env` file to a password of at least
8 characters, then run:

```sh
uv run python -m dbconfig.seed
```

The seeded administrator email is `admin@example.com`. The seeder is a manual
development tool; do not run it against a production database.

## Category images

Upload or replace a category image with a multipart `file` field:

```sh
curl -X POST http://localhost:8000/inventory/categories/<category_id>/image \
  -F "file=@category.webp"
```

Category responses include `image_url`, `thumbnail`, and `blurhash`.

Product creation generates a unique SKU (`SKU-` plus 12 random uppercase
letters or digits) when the SKU is omitted or blank. A manually supplied SKU
is still supported.

## Sales dashboard

`GET /sales/dashboard` summarizes completed POS and e-commerce sales for the
last 30 days by default. Optional inclusive `start_date` and `end_date` query
parameters accept `YYYY-MM-DD`. The response includes gross revenue, discounts,
net revenue before tax, tax collected, cost of goods sold, gross profit, margin,
average order value, channel totals, and daily totals. Pending, cancelled, and
refunded sales are excluded. Gross profit is net revenue minus snapshotted item
costs; operating expenses are not tracked.

## Tenants

The application uses shared PostgreSQL tables with tenant-scoped commerce
records. Run `alembic upgrade head` before starting an existing database; the
tenant migration creates the default tenant, assigns existing business records
to it, and gives existing users active default-tenant memberships. The Docker
Compose API service runs migrations before starting; direct local app starts
must run the migration explicitly.

Only a platform superadmin can create or edit tenants, manage memberships, and
change global account activation. Create a tenant with `POST /tenants`, edit it
with `PATCH /tenants/{tenant_id}`, and manage members with
`POST /tenants/{tenant_id}/members`. Membership roles are `owner`, `admin`,
`staff`, and `customer`.

The enforced tenant capability map is:

| Role | Tenant capabilities |
| --- | --- |
| `owner`, `admin` | All tenant routes, including catalog/discount management and Paystack settings |
| `staff` | Read catalog; operate inventory, carts, sales, and notifications; read/validate discounts; initiate/verify payments and read payment status |
| `customer` | Public catalog, discount lookup/validation, cart/checkout, payment initiation/verification/reference status, receipts, and delivery tracking |

Unmapped operations are denied to `staff` and `customer`. Staff and customers
cannot edit tenant settings or configure Paystack. Activate or deactivate a
global account with `PATCH /users/{user_id}/status` and a JSON body such as
`{"is_active": true}`; only platform superadmins can call it. Activation
also verifies the email, while deactivation immediately blocks authenticated
requests and refreshes. The last active platform superadmin cannot be disabled.

### Platform superadmin role

`superadmin` is the global system-engineer role. It can manage users and
account activation, create and assign roles and permissions, create and manage
tenants and memberships, and bypass tenant-level role checks when operating
inside a selected tenant. It is separate from tenant roles such as `owner` and
`admin`. Run `alembic upgrade head` to create the built-in role and assign it
to existing accounts whose legacy `is_superuser` flag is set. The local demo
seeder also assigns `superadmin` to `admin@example.com`.

An existing superadmin can assign the role through the protected
`PUT /users/{user_id}/roles` endpoint. First get the role ID from `GET
/users/roles`, then send `{ "role_ids": ["<superadmin-role-uuid>"] }`. The last
active superadmin cannot be demoted, deactivated, or deleted. The legacy
`is_superuser` flag remains supported for existing accounts; new code should
check for a `superadmin` entry in the user's `roles` array when displaying
platform role controls.

### CounterSell platform administration API

Platform endpoints require a bearer token for an active, email-verified
superadmin. `GET /users` returns platform-wide accounts and accepts `page`,
`page_size`, and `search`; `POST /users` creates an account; `PATCH
/users/{user_id}` edits `first_name`, `last_name`, `email`, and/or `is_active`;
`DELETE /users/{user_id}` removes an account when safeguards permit. The
existing `PATCH /users/{user_id}/status` route remains supported. Deactivation
increments the user's authentication version, immediately invalidating access
and refresh tokens, and prevents future login. Deletion detaches nullable user
references from sales, carts, and discount records; accounts referenced by POS
shifts cannot be deleted until those shifts are reassigned.

Superadmins manage shops through the existing `GET/POST /tenants` and
`PATCH /tenants/{tenant_id}` routes. Use `is_active` to activate or deactivate
a shop. Assign or update an owner with `POST /tenants/{tenant_id}/members` or
`PATCH /tenants/{tenant_id}/members/{user_id}` and role `owner`.

Paystack settings use the existing `GET/PUT /payments/paystack/settings`
routes. A superadmin selects the target shop with `X-Tenant-ID`; the backend
checks that selection against the authenticated superadmin and scopes the
settings row to that shop. Shop owners/admins can still manage settings only
for the tenant selected in their own token. The API accepts a secret key but
stores only its encrypted form and returns configuration status, currency, and
callback URL; it never returns the key. Set `PAYMENT_CREDENTIAL_ENCRYPTION_KEY`
in the environment before saving any Paystack credentials.

`GET /admin/audit-logs` returns paginated platform events. Optional filters are
`tenant_id`, `actor_id`, `action`, `outcome`, `date_from`, and `date_to` (ISO
8601 timestamps). Audit metadata is allowlisted per operation and excludes
passwords, Paystack keys, tokens, and credential values.

After deploying this version, run `alembic upgrade head` to add user auth
versions and the platform audit log table. The API's OpenAPI schema is
available at `/openapi.json`; the checked-in `openapi.json` and
`request_response_schemas.json` describe the current contracts.

Users can belong to multiple tenants. Include `tenant_id` in
`POST /users/login` to select one. A user with multiple memberships who omits
it receives `409` with their available tenants. The returned access and refresh
tokens carry the selected tenant; send the access token on subsequent
authenticated requests. If `X-Tenant-ID` is also supplied, it must match the
token claim. Anonymous storefront requests must include `X-Tenant-ID` and are
limited to public catalog, cart, checkout, receipt, tracking, and payment
operations.

Tenant data is isolated in ORM queries and cache keys. Production caching
continues to use Redis; cache keys for tenant-owned data are namespaced by
tenant, while authentication and global user-cache keys remain global.

### Tenant storefront API

The frontend can resolve a public tenant slug with
`GET /tenants/resolve/{slug}`. The response includes only the tenant ID, name,
slug, persistent appearance settings, and storefront currency/locale. Send that
ID as `X-Tenant-ID` when loading the public category and product endpoints.
Guest and customer product responses include active products for that tenant
only and omit internal cost and stock fields. Tenant dashboards continue to
use the selected tenant in the authenticated token.

Store appearance is stored on the tenant record, not in browser storage. An
owner or admin selected into the tenant can save settings with
`PATCH /tenants/{tenant_id}/storefront`:

```json
{
  "storefront_logo_url": "/media/store/logo.png",
  "theme_primary_color": "#2563EB",
  "theme_secondary_color": "#E5E7EB",
  "theme_accent_color": "#16A34A",
  "theme_background_color": "#FFFFFF",
  "theme_text_color": "#111827",
  "theme_font_family": "Inter",
  "storefront_currency": "GHS",
  "storefront_locale": "en-GH"
}
```

Send the access token and the matching `X-Tenant-ID`. The endpoint accepts
partial updates, returns all persisted settings, and restricts edits to the
selected tenant. Omitted fields remain unchanged; send `null` to clear nullable
copy, layout, image, or background-color settings. It validates colors as
`#RRGGBB`, button shape as `rounded`, `pill`, or `square`, product card radius
from 0–28, and catalog columns as 2, 3, 4, or 5. `GET /tenants/resolve/{slug}`
exposes the theme and display settings publicly so storefronts on other devices
can load them, without exposing tenant membership or administrative data.

Supported storefront currencies are GHS, NGN, ZAR, and USD. When Stripe is
initiated without an explicit currency, it uses the tenant's storefront
currency. Paystack uses its separate tenant payment configuration; configure
both currencies to match. Sale totals do not store their own currency, so set
the storefront currency before taking orders and avoid changing it afterward.

v## Tenant Paystack accounts

Each tenant configures its own Paystack secret key and optional frontend
`callback_url` through `PUT /payments/paystack/settings` while authenticated
in that tenant as an owner or admin. Set
`PAYMENT_CREDENTIAL_ENCRYPTION_KEY` in the server environment to a Fernet key
before configuring credentials; generate one with
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Keep this key backed up and secret. The settings response reports whether
Paystack is configured, the currency, and the callback URL, but never returns
the secret key.

The supported Paystack currencies are GHS, NGN, ZAR, and USD. Initiating a
Paystack payment uses the tenant's configured currency and server-calculated
sale total, then returns Paystack's `authorization_url` and `access_code`.
For guest sales, include `customer_email` in `POST /payments/initiate`.
When `callback_url` is configured, Paystack returns the customer there with the
payment `reference`. The frontend sends that reference to
`POST /payments/verify` with `X-Tenant-ID`; the backend verifies it directly
with Paystack using that tenant's secret key and checks the reference, amount,
and currency before completing the sale. A browser redirect alone never marks
a payment successful. The response is `{ "message": "...", "data": { ... } }`;
the `data` object is a payment transaction with `reference`, `status`,
`amount`, `currency`, and `paid_at`. The frontend should treat `pending` as
unconfirmed and only show success when `data.status` is `success`.
Configure `POST /payments/webhooks/paystack` as the webhook URL on each
tenant's Paystack account. The webhook resolves the tenant from the globally
unique payment reference and verifies the signature, amount, and currency
against that tenant's payment record; it does not require `X-Tenant-ID`.

## Frontend integration

### Barcode scanning and receiving stock

Products can store a barcode when created or edited. A USB/Bluetooth scanner
typically enters that code into the focused field, like keyboard input. For a
sale, look up the scanned code with `GET /inventory/lookup/{code}` and add the
returned product ID and quantity to the cart or sale. Repeated scans can
increase the item quantity; alternatively, the cashier can edit the quantity.

For a box or case arriving into stock, scan its barcode once, ask how many
individual sellable units are in the box, then call `POST /inventory/receive`:

```json
{
  "code": "0123456789012",
  "quantity": 24
}
```

The endpoint resolves the SKU/barcode inside the selected tenant and
atomically adds 24 units to stock while recording an `addition` inventory
transaction. Its response includes the updated product and ledger transaction.
This quantity is the number of individual units, not the number of boxes.
Unknown codes return `404`; quantities must be between 1 and 1,000,000.

### POS offline queue and reconnect sync

For the POS to keep working through an internet outage, the frontend must be
installed/cached as a PWA and persist its tenant's active product catalog and
unsent POS receipts in IndexedDB. It should create the receipt locally, show it
as pending sync, and keep retrying queued receipts after connectivity returns.
The backend does not make a browser work offline by itself.

Upload a queued cash/POS receipt through the existing `POST /sales` endpoint
with the access token and matching `X-Tenant-ID`. Generate one
`idempotency_key` (for example, `crypto.randomUUID()`) when creating a local
receipt and reuse it unchanged on every retry. For offline receipts, include
the cached unit prices and the device's timezone-aware creation time:

```json
{
  "channel": "pos",
  "payment_method": "cash",
  "amount_paid": "24.00",
  "cashier_id": "<cashier-uuid>",
  "idempotency_key": "<stable-client-generated-uuid>",
  "offline_sync": true,
  "client_created_at": "2026-12-18T10:30:00Z",
  "items": [
    {"product_id": "<product-uuid>", "quantity": 2, "unit_price": "12.00"}
  ]
}
```

The first successful upload creates the server receipt, snapshots its lines,
and applies stock movements. Retrying the same key and same payload returns
the original receipt without charging stock again; reusing a key with different
sale data returns `409`. Offline sync is POS-only. It uses the saved unit price
and records negative stock if sales made while offline exceed the server's
current stock, so the shop can reconcile inventory after reconnecting. Keep
offline payments to cash or payments independently confirmed by the terminal;
Paystack checkout requires an internet connection. A key is unique per shop.

The frontend is not in this repository, so IndexedDB persistence, offline
catalog caching, pending-sync UI, and reconnect retry still need implementation
in CounterSell itself.

The FastAPI routes are mounted at paths such as `/users/login`, `/cart`, and
`/inventory/products`; the backend does not add an `/api` prefix. If the
frontend uses `/api`, its development proxy must remove that prefix before
forwarding requests. The proxy also needs to forward `/media`, because image
URLs returned by the API are relative paths such as `/media/products/...`.

For a Vite frontend running on port `5173`, add a proxy like this to
`vite.config.js`:

```js
import { defineConfig } from "vite";

export default defineConfig({
  server: {
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
      "/media": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
```

Set the frontend API base URL to `/api` (for example,
`VITE_API_BASE_URL=/api` in its local environment file). Restart Vite after
changing its config. Requests from the browser will use URLs such as
`http://localhost:5173/api/cart`, while FastAPI receives `/cart`.

If the frontend calls FastAPI directly at `http://localhost:8000` instead of
using a proxy, allow the exact frontend origin in the backend `.env` and restart
the API:

```dotenv
CORS_ORIGINS=["http://localhost:5173"]
FRONTEND_URL=http://localhost:5173
```

`CORS_ORIGINS` controls browser cross-origin access. `FRONTEND_URL` is used to
build account activation and password reset links. For a frontend on another
host or port, replace `localhost:5173` with its exact origin, including scheme
and port. The proxy approach avoids browser CORS configuration during local
development.

### Tenant and authentication headers

Resolve a storefront's tenant from its slug with
`GET /tenants/resolve/{slug}`. Send the returned tenant `id` as `X-Tenant-ID`
on public storefront requests. Public routes still require this header so the
backend can select the tenant's data. A missing header returns `400`; an
unknown or inactive tenant returns `404`.

After login, keep the returned `access_token`, `refresh_token`, `tenant_id`,
and `user.id` available to the API client. Select the tenant at login when a
user belongs to more than one:

```json
{
  "email": "buyer@example.com",
  "password": "your-password",
  "tenant_id": "<tenant-uuid>"
}
```

Login returns `{ "message": "...", "data": { "access_token": "...",
"refresh_token": "...", "tenant_id": "...", "user": { ... } } }`. Send
`Authorization: Bearer <access_token>` on authenticated requests. The token
already identifies its selected tenant; if the frontend also sends
`X-Tenant-ID`, it must equal the token's tenant ID. Users with several tenant
memberships who omit `tenant_id` receive `409` with their available tenants.

Keep the access token out of URLs and logs. Refresh it with
`POST /users/token/refresh` and the `refresh_token` when needed; on logout call
`POST /users/logout` and discard both tokens. API responses are not all
enveloped: most commerce and auth operations return `{ "message": "...",
"data": ... }`, while some tenant, health, and list endpoints return their
model or list directly. Handle HTTP status codes and each endpoint's response
schema rather than assuming every response has `data`.

### Guest and signed-in carts

Create a persistent random guest session ID in the browser (for example with
`crypto.randomUUID()`) and send it as `X-Session-Id` on guest cart requests.
Keep the ID across page reloads so the same guest cart can be found. Send
`X-Tenant-ID` as well. Typical requests are:

```text
GET    /cart                         X-Session-Id: <guest-session>
POST   /cart/items                   X-Session-Id: <guest-session>
PATCH  /cart/items/{product_id}      X-Session-Id: <guest-session>
DELETE /cart/items/{product_id}      X-Session-Id: <guest-session>
```

For a signed-in user's cart, pass their `user.id` as the `user_id` query
parameter, along with the access token and tenant context. `GET /cart` creates
an empty active cart when one does not exist yet. `POST /cart/merge?user_id=...`
merges an active guest cart into the signed-in cart and also succeeds when
there is no guest cart. Send the guest `X-Session-Id` on this merge request.
The merge operation currently requires the tenant's `cart:manage` capability
(owner, admin, or staff in the default role map); customer-role users can use
the cart endpoints but do not have that merge capability by default.

For cart item creation, send JSON such as
`{"product_id":"<product-uuid>","quantity":1}` to `POST /cart/items`.
The backend calculates prices and totals; treat returned cart values as
authoritative. Do not create or merge carts by sending a user ID as the tenant
ID: these are separate identifiers.

### Payments and API reference

For Paystack, use the backend's `authorization_url` to redirect the customer.
On return, send the payment `reference` to `POST /payments/verify` with the
tenant header. A browser redirect does not prove payment success; show success
only when the verification response has `data.status` equal to `success`.

The interactive API reference is available at `http://localhost:8000/docs` and
the OpenAPI document at `http://localhost:8000/openapi.json`. Use these to
confirm required fields, query parameters, headers, and response schemas when
adding frontend calls. Common errors are `401` for missing or invalid
authentication, `403` for role or tenant access restrictions, `404` for a
missing resource, and `422` for request validation errors.
