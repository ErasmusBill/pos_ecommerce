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

Only a platform superuser can create or edit tenants, manage memberships, and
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
`{"is_active": true}`; only platform superusers can call it. Activation
also verifies the email, while deactivation immediately blocks authenticated
requests and refreshes. The last active platform superuser cannot be disabled.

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
and slug. Send that ID as `X-Tenant-ID` when loading the public category and
product endpoints. Guest and customer product responses include active products
for that tenant only and omit internal cost and stock fields. Tenant dashboards
continue to use the selected tenant in the authenticated token.

## Tenant Paystack accounts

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