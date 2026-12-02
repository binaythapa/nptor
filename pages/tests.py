from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from cart.models import Cart, CartItem
from orders.models import Order, OrderItem, SubOrder
from store.models import (
    Category,
    Product,
    ProductInventory,
    ProductReview,
    ProductVariant,
    Wishlist,
)
from vendors.models import VendorProfile

User = get_user_model()


class MarketplaceHomepageTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username="shopper_user",
            email="shopper@example.com",
            password="testpassword123",
            first_name="Aarav",
        )
        self.seller_active_user = User.objects.create_user(
            username="seller_active",
            email="seller_active@example.com",
            password="testpassword123",
        )
        self.seller_suspended_user = User.objects.create_user(
            username="seller_suspended",
            email="seller_suspended@example.com",
            password="testpassword123",
        )

        self.active_vendor = VendorProfile.objects.create(
            user=self.seller_active_user,
            store_name="Kathmandu Tech Mart",
            slug="kathmandu-tech-mart",
            business_email="ktm@example.com",
            business_phone="+977-9800000001",
            status=VendorProfile.STATUS_ACTIVE,
            approved_at=timezone.now(),
        )
        self.suspended_vendor = VendorProfile.objects.create(
            user=self.seller_suspended_user,
            store_name="Suspended Hidden Shop",
            slug="suspended-hidden-shop",
            business_email="susp@example.com",
            business_phone="+977-9800000002",
            status=VendorProfile.STATUS_SUSPENDED,
        )

        self.cat_electronics = Category.objects.create(
            name="Electronics",
            slug="electronics",
            is_active=True,
            display_order=1,
        )
        self.cat_books = Category.objects.create(
            name="Books & Guides",
            slug="books-guides",
            is_active=True,
            display_order=2,
        )

    def _create_product(
        self,
        *,
        title,
        slug,
        category,
        vendor=None,
        product_type=Product.TYPE_PHYSICAL,
        approval_status=Product.STATUS_APPROVED,
        is_active=True,
        price="1200.00",
        compare_at_price=None,
        quantity=10,
        reserved=0,
    ):
        product = Product.objects.create(
            vendor=vendor,
            title=title,
            slug=slug,
            category=category,
            product_type=product_type,
            approval_status=approval_status,
            is_active=is_active,
            is_cod_eligible=(product_type == Product.TYPE_PHYSICAL),
        )
        variant = ProductVariant.objects.create(
            product=product,
            sku=f"SKU-{slug.upper()}"[:64],
            variant_name="Standard",
            price=Decimal(price),
            compare_at_price=Decimal(compare_at_price) if compare_at_price else None,
            currency="NPR",
            is_active=True,
        )
        if product_type == Product.TYPE_PHYSICAL:
            ProductInventory.objects.create(
                variant=variant,
                quantity=quantity,
                reserved_quantity=reserved,
            )
        return product, variant

    def test_homepage_handles_empty_catalog_gracefully(self):
        response = self.client.get(reverse("pages:home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "pages/home.html")
        content = response.content.decode("utf-8")

        self.assertIn("Marketplace Catalog Is Being Prepared", content)
        self.assertNotIn("Today's Deals (", content)
        self.assertNotIn("Featured Sellers", content)
        # Integrated education section remains accessible even with empty store catalog
        self.assertIn(reverse("courses:course_list"), content)
        self.assertIn(reverse("quiz:practice"), content)

    def test_homepage_renders_marketplace_sections_and_excludes_ineligible_items(self):
        # First-party deal item
        official_book, official_var = self._create_product(
            title="NPTOR Official Study Pack",
            slug="nptor-official-study-pack",
            category=self.cat_books,
            vendor=None,
            product_type=Product.TYPE_PHYSICAL,
            price="799.00",
            compare_at_price="999.00",
            quantity=12,
        )
        # Active vendor digital item + review (also triggers Best Sellers & Recommended)
        digital_guide, digital_var = self._create_product(
            title="Cloud Engineering Digital Handbook",
            slug="cloud-engineering-digital-handbook",
            category=self.cat_electronics,
            vendor=self.active_vendor,
            product_type=Product.TYPE_DIGITAL,
            price="450.00",
        )
        ProductReview.objects.create(
            product=digital_guide,
            user=self.user,
            rating=5,
            title="Great guide",
            content="Clear and concise",
            status=ProductReview.STATUS_APPROVED,
        )
        order = Order.objects.create(
            order_number="ORD-HP-TEST-1",
            user=self.user,
            payment_method=Order.PAYMENT_METHOD_ONLINE,
            total_items_amount=Decimal("900.00"),
            grand_total=Decimal("900.00"),
            order_status=Order.ORDER_STATUS_COMPLETED,
        )
        suborder = SubOrder.objects.create(
            master_order=order,
            suborder_number="SUB-HP-TEST-1",
            vendor=self.active_vendor,
            items_subtotal=Decimal("900.00"),
            fulfillment_status=SubOrder.FULFILLMENT_DELIVERED,
        )
        OrderItem.objects.create(
            suborder=suborder,
            variant=digital_var,
            product_title_snapshot=digital_guide.title,
            sku_snapshot=digital_var.sku,
            unit_price=Decimal("450.00"),
            quantity=2,
            total_price=Decimal("900.00"),
        )

        # Ineligible listings that MUST NOT appear on homepage:
        self._create_product(
            title="Suspended Seller Gadget",
            slug="suspended-seller-gadget",
            category=self.cat_electronics,
            vendor=self.suspended_vendor,
            price="500.00",
            quantity=10,
        )
        self._create_product(
            title="Pending Unapproved Keyboard",
            slug="pending-unapproved-keyboard",
            category=self.cat_electronics,
            vendor=self.active_vendor,
            approval_status=Product.STATUS_PENDING,
            price="1500.00",
            quantity=10,
        )
        self._create_product(
            title="Zero Stock Mouse",
            slug="zero-stock-mouse",
            category=self.cat_electronics,
            vendor=self.active_vendor,
            price="600.00",
            quantity=5,
            reserved=5,
        )

        response = self.client.get(reverse("pages:home"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Eligible products & sections
        self.assertIn("NPTOR Official Study Pack", content)
        self.assertIn("Cloud Engineering Digital Handbook", content)
        self.assertIn("Today's Deals", content)
        self.assertIn("Best Sellers", content)
        self.assertIn("Featured Products", content)
        self.assertIn("New Arrivals", content)
        self.assertIn("Recommended for You", content)
        self.assertIn("Digital Products", content)
        self.assertIn("Shop by Category", content)

        # First-party & active vendor attribution + physical/digital labels
        self.assertIn("NPTOR Official", content)
        self.assertIn("Kathmandu Tech Mart", content)
        self.assertIn("Featured Sellers", content)
        self.assertIn(">Digital<", content)
        self.assertIn(">Physical<", content)
        self.assertIn("-20%", content)

        # Ineligible items & suspended sellers strictly excluded
        self.assertNotIn("Suspended Seller Gadget", content)
        self.assertNotIn("Suspended Hidden Shop", content)
        self.assertNotIn("Pending Unapproved Keyboard", content)
        self.assertNotIn("Zero Stock Mouse", content)

        # Links to category & detail work
        cat_resp = self.client.get(reverse("store:product_list"), {"category": "electronics"})
        self.assertEqual(cat_resp.status_code, 200)
        self.assertContains(cat_resp, "Cloud Engineering Digital Handbook")

        detail_resp = self.client.get(reverse("store:product_detail", args=[official_book.slug]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, "NPTOR Official Study Pack")

        search_resp = self.client.get(reverse("store:product_list"), {"q": "Handbook"})
        self.assertEqual(search_resp.status_code, 200)
        self.assertContains(search_resp, "Cloud Engineering Digital Handbook")

    def test_authenticated_user_sees_cart_count_and_wishlist_on_homepage(self):
        _, variant = self._create_product(
            title="Laptop Cooling Pad",
            slug="laptop-cooling-pad",
            category=self.cat_electronics,
            vendor=self.active_vendor,
            price="1800.00",
            quantity=8,
        )
        cart = Cart.objects.create(user=self.user, currency="NPR")
        CartItem.objects.create(cart=cart, variant=variant, quantity=3, unit_price_snapshot=Decimal("1800.00"))
        Wishlist.objects.create(user=self.user, product=variant.product)

        self.client.force_login(self.user)
        response = self.client.get(reverse("pages:home"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn('id="store-cart-badge">3<', content)
        self.assertIn(reverse("store:wishlist_view"), content)
        self.assertIn(reverse("orders:customer_order_list"), content)
        self.assertIn("Laptop Cooling Pad", content)

    def test_education_links_footer_mobile_drawer_and_no_retired_features(self):
        response = self.client.get(reverse("pages:home"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Education routes retained
        self.assertIn(reverse("courses:course_list"), content)
        self.assertIn(reverse("quiz:practice"), content)
        self.assertIn(reverse("quiz:certifications"), content)
        self.assertIn(reverse("payments:subscription_plans"), content)

        # Auth & Footer links
        self.assertIn(reverse("accounts:request-login-otp"), content)
        self.assertIn(reverse("pages:about"), content)
        self.assertIn(reverse("pages:contact"), content)
        self.assertIn(reverse("pages:privacy"), content)
        self.assertIn(reverse("pages:terms"), content)
        self.assertIn(reverse("vendors:onboarding"), content)

        # Responsive mobile navigation & hero carousel markers
        self.assertIn('id="store-mobile-drawer"', content)
        self.assertIn('data-hero-carousel', content)

        # Retired features strictly excluded
        for retired in (
            "Government Exams",
            "Academic &amp; Entrance",
            "AI CV Builder",
            "Create CV",
            "Study Plan",
            "/quiz/government-exams/",
            "/quiz/academic-entrance/",
            "/quiz/study-plan/",
            "/cv/",
        ):
            self.assertNotIn(retired, content)

        # Auth endpoints remain operational
        self.assertEqual(self.client.get(reverse("accounts:request-login-otp")).status_code, 200)
        self.assertEqual(self.client.get(reverse("accounts:register")).status_code, 200)

    def test_homepage_database_query_count_is_bounded(self):
        for idx in range(10):
            self._create_product(
                title=f"Bulk Marketplace Item {idx}",
                slug=f"bulk-marketplace-item-{idx}",
                category=self.cat_electronics if idx % 2 == 0 else self.cat_books,
                vendor=None if idx % 2 == 0 else self.active_vendor,
                product_type=Product.TYPE_DIGITAL if idx % 3 == 0 else Product.TYPE_PHYSICAL,
                price="999.00",
                compare_at_price="1299.00" if idx % 2 == 0 else None,
                quantity=10,
            )

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("pages:home"))
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(queries), 22, f"Expected <= 22 queries, ran {len(queries)}")
