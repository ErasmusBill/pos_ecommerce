"""Seed the local database with reusable demo data.

Run with ``uv run python -m dbconfig.seed`` after setting
``SEED_ADMIN_PASSWORD`` in the environment or local ``.env`` file.
"""

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cart.models import Cart, CartItem, CartStatus
from common.utils import hash_password
from config import settings
from dbconfig.db import AsyncSessionLocal, create_db_and_tables
from discount.models import (
    Discount,
    DiscountScope,
    DiscountType,
    DiscountUsage,
)
from inventory.models import (
    AuditStock,
    Category,
    InventoryTransaction,
    Product,
    TransactionType,
)
from notification.models import (
    Notification,
    NotificationChannel,
    NotificationType,
)
from payments.models import (
    PaymentProvider,
    PaymentStatus,
    PaymentTransaction,
)
from sales.models import (
    DeliveryStatus,
    DeliveryTracking,
    PaymentMethod,
    POSShift,
    Sale,
    SaleChannel,
    SaleItem,
    SaleStatus,
    SaleTag,
    SaleTagLink,
    ShiftStatus,
)
from users.models import (
    Permission,
    Profile,
    Role,
    RolePermissionLink,
    User,
    UserRoleLink,
)
from tenancy.constants import DEFAULT_TENANT_ID
from tenancy.models import Tenant, TenantMembership, TenantMemberRole

SEED_ADMIN_EMAIL = "admin@example.com"
SEED_DISCOUNT_CODE = "SEEDWELCOME10"
SEED_CART_SESSION = "seed-demo-cart-001"
SEED_AUDIT_DATE = date(2026, 1, 1)


async def _get_or_create_category(
    session: AsyncSession, name: str, description: str
) -> Category:
    category = await session.scalar(select(Category).where(Category.name == name))
    if category is None:
        category = Category(name=name, description=description)
        session.add(category)
        await session.flush()
    return category


async def _get_or_create_tag(session: AsyncSession, name: str) -> SaleTag:
    tag = await session.scalar(select(SaleTag).where(SaleTag.name == name))
    if tag is None:
        tag = SaleTag(name=name, description=f"Seeded {name} sale tag")
        session.add(tag)
        await session.flush()
    return tag


async def _link_sale_tag(
    session: AsyncSession, sale: Sale, tag: SaleTag
) -> None:
    link = await session.get(SaleTagLink, (sale.id, tag.id))
    if link is None:
        session.add(SaleTagLink(sale_id=sale.id, tag_id=tag.id))


async def _get_or_create_admin(
    session: AsyncSession, password: str
) -> User:
    user = await session.scalar(select(User).where(User.email == SEED_ADMIN_EMAIL))
    if user is None:
        user = User(
            first_name="Demo",
            last_name="Admin",
            email=SEED_ADMIN_EMAIL,
            hashed_password=hash_password(password),
            is_active=True,
            is_email_verified=True,
            is_superuser=True,
        )
        session.add(user)
        await session.flush()
    elif not user.is_superuser:
        has_superadmin_role = await session.scalar(
            select(UserRoleLink.user_id)
            .join(Role, Role.id == UserRoleLink.role_id)
            .where(
                UserRoleLink.user_id == user.id,
                Role.name == "superadmin",
            )
        )
        if has_superadmin_role is None:
            raise ValueError(
                f"{SEED_ADMIN_EMAIL} already belongs to a non-admin account; "
                "refusing to grant it admin access."
            )
    return user


async def _ensure_admin_membership(session: AsyncSession, user: User) -> None:
    membership = await session.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == DEFAULT_TENANT_ID,
            TenantMembership.user_id == user.id,
        )
    )
    if membership is None:
        session.add(
            TenantMembership(
                tenant_id=DEFAULT_TENANT_ID,
                user_id=user.id,
                role=TenantMemberRole.OWNER,
            )
        )


async def _ensure_admin_profile(session: AsyncSession, user: User) -> None:
    profile = await session.scalar(select(Profile).where(Profile.user_id == user.id))
    if profile is None:
        session.add(Profile(user_id=user.id, bio="Local demo administrator"))


async def _get_or_create_role(
    session: AsyncSession, name: str, description: str
) -> Role:
    role = await session.scalar(select(Role).where(Role.name == name))
    if role is None:
        role = Role(name=name, description=description)
        session.add(role)
        await session.flush()
    return role


async def _ensure_role_permission(
    session: AsyncSession, role: Role, permission: Permission
) -> None:
    link = await session.get(RolePermissionLink, (role.id, permission.id))
    if link is None:
        session.add(RolePermissionLink(role_id=role.id, permission_id=permission.id))


async def _ensure_user_role(
    session: AsyncSession, user: User, role: Role
) -> None:
    link = await session.get(UserRoleLink, (user.id, role.id))
    if link is None:
        session.add(UserRoleLink(user_id=user.id, role_id=role.id))


async def _get_or_create_product(
    session: AsyncSession,
    *,
    sku: str,
    name: str,
    description: str,
    quantity: int,
    reorder_level: int,
    cost_price: Decimal,
    selling_price: Decimal,
    category: Category,
) -> Product:
    product = await session.scalar(select(Product).where(Product.sku == sku))
    if product is None:
        product = Product(
            sku=sku,
            name=name,
            description=description,
            quantity=quantity,
            reorder_level=reorder_level,
            cost_price=cost_price,
            selling_price=selling_price,
            category_id=category.id,
            is_active=True,
        )
        session.add(product)
        await session.flush()
        session.add(
            InventoryTransaction(
                product_id=product.id,
                quantity=quantity,
                transaction_type=TransactionType.ADDITION,
                occurred_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            )
        )
        session.add(
            AuditStock(
                product_id=product.id,
                audited_quantity=quantity,
                audit_date=SEED_AUDIT_DATE,
            )
        )
    return product


async def _get_or_create_discount(
    session: AsyncSession,
) -> Discount:
    discount = await session.scalar(
        select(Discount).where(Discount.code == SEED_DISCOUNT_CODE)
    )
    if discount is None:
        discount = Discount(
            name="Welcome discount",
            code=SEED_DISCOUNT_CODE,
            description="10% off a demo order, up to GHS 50",
            discount_type=DiscountType.PERCENTAGE,
            value=Decimal("10.00"),
            scope=DiscountScope.ORDER,
            max_discount_amount=Decimal("50.00"),
            is_active=True,
        )
        session.add(discount)
        await session.flush()
    return discount


async def _get_or_create_cart(
    session: AsyncSession, user: User, products: dict[str, Product]
) -> None:
    cart = await session.scalar(
        select(Cart).where(Cart.session_id == SEED_CART_SESSION)
    )
    if cart is None:
        cart = Cart(
            user_id=user.id,
            session_id=SEED_CART_SESSION,
            channel=SaleChannel.ECOMMERCE,
            status=CartStatus.ACTIVE,
            discount_code=SEED_DISCOUNT_CODE,
        )
        session.add(cart)
        await session.flush()

    for sku, quantity in (("SEED-COFFEE-001", 1), ("SEED-COOKIES-001", 1)):
        product = products[sku]
        item = await session.scalar(
            select(CartItem).where(
                CartItem.cart_id == cart.id,
                CartItem.product_id == product.id,
            )
        )
        if item is None:
            session.add(
                CartItem(cart_id=cart.id, product_id=product.id, quantity=quantity)
            )


async def _get_or_create_sale(
    session: AsyncSession,
    *,
    receipt_number: str,
    channel: SaleChannel,
    customer_id: uuid.UUID | None,
    cashier_id: uuid.UUID | None,
    items: list[tuple[Product, int]],
    payment_method: PaymentMethod,
    amount_paid: Decimal | None,
    notes: str,
    tags: list[SaleTag],
    delivery: DeliveryTracking | None = None,
    discount: Discount | None = None,
) -> Sale:
    sale = await session.scalar(
        select(Sale).where(Sale.receipt_number == receipt_number)
    )
    if sale is not None:
        return sale

    subtotal = sum(
        (product.selling_price * quantity for product, quantity in items),
        start=Decimal("0.00"),
    )
    discount_amount = (
        (subtotal * discount.value / Decimal("100.00"))
        if discount is not None and discount.discount_type == DiscountType.PERCENTAGE
        else Decimal("0.00")
    )
    total = subtotal - discount_amount
    paid = total if amount_paid is None else amount_paid
    sale_items = [
        SaleItem(
            product_id=product.id,
            product_name=product.name,
            sku=product.sku,
            quantity=quantity,
            unit_price=product.selling_price,
            cost_price=product.cost_price,
            line_total=product.selling_price * quantity,
        )
        for product, quantity in items
    ]
    sale = Sale(
        receipt_number=receipt_number,
        channel=channel,
        status=SaleStatus.COMPLETED,
        customer_id=customer_id,
        cashier_id=cashier_id,
        subtotal=subtotal,
        discount_amount=discount_amount,
        total_amount=total,
        payment_method=payment_method,
        amount_paid=paid,
        change_given=max(Decimal("0.00"), paid - total),
        notes=notes,
        items=sale_items,
        delivery=delivery,
    )
    session.add(sale)
    await session.flush()

    for tag in tags:
        await _link_sale_tag(session, sale, tag)
    for product, quantity in items:
        product.quantity -= quantity
        session.add(
            InventoryTransaction(
                product_id=product.id,
                quantity=quantity,
                transaction_type=TransactionType.SALE,
            )
        )
    if discount is not None:
        discount.usage_count += 1
        session.add(
            DiscountUsage(
                discount_id=discount.id,
                sale_id=sale.id,
                customer_id=customer_id,
                discount_amount=discount_amount,
            )
        )
    return sale


async def seed_data(session: AsyncSession, admin_password: str) -> None:
    """Create connected demo records without overwriting existing app data."""
    if len(admin_password) < 8:
        raise ValueError("SEED_ADMIN_PASSWORD must be at least 8 characters long.")

    transaction = (
        session.begin_nested() if session.in_transaction() else session.begin()
    )
    async with transaction:
        session.info["tenant_id"] = DEFAULT_TENANT_ID
        if await session.get(Tenant, DEFAULT_TENANT_ID) is None:
            session.add(
                Tenant(id=DEFAULT_TENANT_ID, name="Default Tenant", slug="default")
            )
            await session.flush()

        admin = await _get_or_create_admin(session, admin_password)
        await _ensure_admin_membership(session, admin)
        await _ensure_admin_profile(session, admin)

        superadmin_role = await _get_or_create_role(
            session,
            "superadmin",
            "Platform-wide system engineer with access to users, roles, "
            "permissions, tenants, memberships, and tenant-scoped operations.",
        )
        await _ensure_user_role(session, admin, superadmin_role)

        permission_names = (
            "inventory:read",
            "inventory:write",
            "sales:read",
            "sales:write",
            "users:manage",
        )
        permissions: dict[str, Permission] = {}
        for name in permission_names:
            permission = await session.scalar(
                select(Permission).where(Permission.name == name)
            )
            if permission is None:
                permission = Permission(
                    name=name, description=f"Demo permission: {name}"
                )
                session.add(permission)
                await session.flush()
            permissions[name] = permission

        admin_role = await _get_or_create_role(
            session, "admin", "Full access to the demo application"
        )
        cashier_role = await _get_or_create_role(
            session, "cashier", "Manage demo point-of-sale sales"
        )
        await _ensure_user_role(session, admin, admin_role)
        for permission in permissions.values():
            await _ensure_role_permission(session, admin_role, permission)
        for name in ("inventory:read", "sales:read", "sales:write"):
            await _ensure_role_permission(
                session, cashier_role, permissions[name]
            )

        beverages = await _get_or_create_category(
            session, "Beverages", "Tea and coffee"
        )
        snacks = await _get_or_create_category(session, "Snacks", "Packaged snacks")
        home_goods = await _get_or_create_category(
            session, "Home goods", "Reusable cups and kitchen items"
        )
        products = {
            "SEED-TEA-001": await _get_or_create_product(
                session,
                sku="SEED-TEA-001",
                name="Hibiscus Tea",
                description="Dried hibiscus tea, 100 g",
                quantity=3,
                reorder_level=5,
                cost_price=Decimal("2.50"),
                selling_price=Decimal("4.50"),
                category=beverages,
            ),
            "SEED-COFFEE-001": await _get_or_create_product(
                session,
                sku="SEED-COFFEE-001",
                name="Arabica Coffee Beans",
                description="Medium roast coffee beans, 250 g",
                quantity=30,
                reorder_level=8,
                cost_price=Decimal("7.00"),
                selling_price=Decimal("12.50"),
                category=beverages,
            ),
            "SEED-MUG-001": await _get_or_create_product(
                session,
                sku="SEED-MUG-001",
                name="Ceramic Mug",
                description="Reusable ceramic coffee mug",
                quantity=12,
                reorder_level=4,
                cost_price=Decimal("4.00"),
                selling_price=Decimal("8.00"),
                category=home_goods,
            ),
            "SEED-COOKIES-001": await _get_or_create_product(
                session,
                sku="SEED-COOKIES-001",
                name="Cocoa Cookies",
                description="Cocoa cookies, 200 g",
                quantity=24,
                reorder_level=6,
                cost_price=Decimal("3.00"),
                selling_price=Decimal("6.00"),
                category=snacks,
            ),
        }

        discount = await _get_or_create_discount(session)
        await _get_or_create_cart(session, admin, products)

        online_tag = await _get_or_create_tag(session, "ecommerce")
        promo_tag = await _get_or_create_tag(session, "promotion")
        pos_tag = await _get_or_create_tag(session, "pos")

        online_sale = await _get_or_create_sale(
            session,
            receipt_number="SEED-ORD-0001",
            channel=SaleChannel.ECOMMERCE,
            customer_id=admin.id,
            cashier_id=None,
            items=[
                (products["SEED-COFFEE-001"], 1),
                (products["SEED-MUG-001"], 1),
            ],
            payment_method=PaymentMethod.MOBILE_MONEY,
            amount_paid=None,
            notes="Seeded demo e-commerce order",
            tags=[online_tag, promo_tag],
            delivery=DeliveryTracking(
                tracking_number="SEED-TRK-0001",
                carrier="Demo Courier",
                status=DeliveryStatus.SHIPPED,
                recipient_name=f"{admin.first_name} {admin.last_name}",
                recipient_phone="+233200000000",
                address_line="1 Demo Street",
                city="Accra",
                country="Ghana",
                shipped_at=datetime.now(timezone.utc),
            ),
            discount=discount,
        )

        await _get_or_create_sale(
            session,
            receipt_number="SEED-POS-0001",
            channel=SaleChannel.POS,
            customer_id=None,
            cashier_id=admin.id,
            items=[(products["SEED-COOKIES-001"], 2)],
            payment_method=PaymentMethod.CASH,
            amount_paid=Decimal("15.00"),
            notes="Seeded demo point-of-sale transaction",
            tags=[pos_tag],
        )

        payment = await session.scalar(
            select(PaymentTransaction).where(
                PaymentTransaction.reference == "SEED-PAY-0001"
            )
        )
        if payment is None:
            session.add(
                PaymentTransaction(
                    sale_id=online_sale.id,
                    provider=PaymentProvider.MANUAL,
                    reference="SEED-PAY-0001",
                    idempotency_key="seed-payment-order-0001",
                    amount=online_sale.total_amount,
                    currency="GHS",
                    status=PaymentStatus.SUCCESS,
                    paid_at=datetime.now(timezone.utc),
                    raw_event="Seeded demo payment; no external payment was made.",
                )
            )

        for title, message, notification_type, reference_id in (
            (
                "Order confirmed",
                "Your demo order SEED-ORD-0001 has been confirmed.",
                NotificationType.ORDER_CONFIRMATION,
                "seed:order:SEED-ORD-0001",
            ),
            (
                "Low stock alert",
                "Hibiscus Tea is at or below its reorder level.",
                NotificationType.LOW_STOCK_ALERT,
                "seed:low-stock:SEED-TEA-001",
            ),
        ):
            notification = await session.scalar(
                select(Notification).where(
                    Notification.user_id == admin.id,
                    Notification.reference_id == reference_id,
                )
            )
            if notification is None:
                session.add(
                    Notification(
                        user_id=admin.id,
                        title=title,
                        message=message,
                        notification_type=notification_type,
                        channel=NotificationChannel.IN_APP,
                        reference_id=reference_id,
                    )
                )

        shift = await session.scalar(
            select(POSShift).where(
                POSShift.cashier_id == admin.id,
                POSShift.notes == "Seeded demo POS shift",
            )
        )
        if shift is None:
            session.add(
                POSShift(
                    cashier_id=admin.id,
                    status=ShiftStatus.OPEN,
                    opening_float=Decimal("100.00"),
                    notes="Seeded demo POS shift",
                )
            )


async def main() -> None:
    password = settings.SEED_ADMIN_PASSWORD
    if len(password) < 8:
        raise SystemExit(
            "Set SEED_ADMIN_PASSWORD to a value of at least 8 characters "
            "in your local .env file before running the seeder."
        )

    await create_db_and_tables()
    async with AsyncSessionLocal() as session:
        await seed_data(session, password)
    print("Demo data is ready. Re-running this command will not duplicate seed records.")


if __name__ == "__main__":
    asyncio.run(main())
