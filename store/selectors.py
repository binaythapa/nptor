from urllib.parse import urlencode

from django.db.models import Avg, Case, Count, F, Prefetch, Q, Sum, Value, When
from django.urls import reverse

from orders.models import Order, SubOrder
from store.models import Category, Product, ProductReview, ProductVariant, Wishlist
from vendors.models import VendorProfile

SECTION_LIMIT = 8
CATEGORY_TILE_LIMIT = 8
FEATURED_SELLER_LIMIT = 6


def get_active_root_categories(request=None):
    """Return active root categories with active children prefetched once per request."""
    if request is not None and hasattr(request, "_cached_store_root_categories"):
        return request._cached_store_root_categories

    categories = list(
        Category.objects.filter(is_active=True, parent=None)
        .prefetch_related("children")
        .order_by("display_order", "name")
    )
    if request is not None:
        request._cached_store_root_categories = categories
    return categories


def eligible_vendor_q():
    """Return Q filter restricting storefront visibility to NPTOR or active sellers."""
    return Q(vendor__isnull=True) | Q(vendor__status=VendorProfile.STATUS_ACTIVE)


def available_stock_q():
    """Return Q filter matching active purchasable digital or stocked physical variants."""
    return Q(variants__is_active=True) & (
        Q(product_type=Product.TYPE_DIGITAL)
        | Q(variants__inventory__allow_backorder=True)
        | Q(variants__inventory__quantity__gt=F("variants__inventory__reserved_quantity"))
    )


def get_storefront_base_queryset(*, require_available_stock=False, include_annotations=True):
    """
    Shared storefront product queryset used by homepage showcases and Store views.

    Enforces approved product status, active flag, active category, active/NPTOR
    vendor ownership, optional stock availability, and prefetched variants/images.
    """
    qs = (
        Product.objects.filter(
            eligible_vendor_q(),
            approval_status=Product.STATUS_APPROVED,
            is_active=True,
            category__is_active=True,
        )
        .select_related("category", "vendor")
        .prefetch_related(
            Prefetch(
                "variants",
                queryset=ProductVariant.objects.filter(is_active=True)
                .select_related("inventory")
                .order_by("price", "id"),
            ),
            "images",
        )
    )
    if require_available_stock:
        qs = qs.filter(available_stock_q()).distinct()

    if include_annotations:
        approved_reviews = Q(reviews__status=ProductReview.STATUS_APPROVED)
        qs = qs.annotate(
            annotated_avg_rating=Avg("reviews__rating", filter=approved_reviews),
            annotated_review_count=Count("reviews", filter=approved_reviews, distinct=True),
        )
    return qs


def _store_url(**params):
    base = reverse("store:product_list")
    clean = {k: v for k, v in params.items() if v not in (None, "", False)}
    return f"{base}?{urlencode(clean)}" if clean else base


def _match_categories_by_keywords(root_categories, keywords):
    """Return matching root categories plus their active child IDs without inventing rows."""
    matched_roots = []
    matched_ids = set()
    for cat in root_categories:
        haystack = f"{cat.name} {cat.slug}".lower()
        if any(kw in haystack for kw in keywords):
            matched_roots.append(cat)
            matched_ids.add(cat.id)
            for child in cat.children.all():
                if child.is_active:
                    matched_ids.add(child.id)
    return matched_roots, list(matched_ids)


def _eligible_id_base_qs():
    return Product.objects.filter(
        eligible_vendor_q(),
        available_stock_q(),
        approval_status=Product.STATUS_APPROVED,
        is_active=True,
        category__is_active=True,
    )


def _pick_recommended_ids(request, eligible_id_qs, limit=SECTION_LIMIT):
    """Return recommended product IDs only when real behavioral or rating signals exist."""
    recent_ids = request.session.get("store_recently_viewed") or []
    if recent_ids:
        recent_cats = list(
            Product.objects.filter(id__in=recent_ids).values_list("category_id", flat=True)
        )
        if recent_cats:
            rec_ids = list(
                eligible_id_qs.filter(category_id__in=recent_cats)
                .exclude(id__in=recent_ids)
                .order_by("-created_at")
                .values_list("id", flat=True)
                .distinct()[:limit]
            )
            if rec_ids:
                return rec_ids

    if request.user.is_authenticated:
        wish_cats = list(
            Wishlist.objects.filter(user=request.user).values_list("product__category_id", flat=True)
        )
        if wish_cats:
            rec_ids = list(
                eligible_id_qs.filter(category_id__in=wish_cats)
                .order_by("-created_at")
                .values_list("id", flat=True)
                .distinct()[:limit]
            )
            if rec_ids:
                return rec_ids

    approved_reviews = Q(reviews__status=ProductReview.STATUS_APPROVED)
    return list(
        eligible_id_qs.annotate(
            avg_r=Avg("reviews__rating", filter=approved_reviews),
            cnt_r=Count("reviews", filter=approved_reviews, distinct=True),
        )
        .filter(cnt_r__gt=0, avg_r__gte=4.0)
        .order_by("-avg_r", "-cnt_r", "-created_at")
        .values_list("id", flat=True)[:limit]
    )


def get_featured_vendors(limit=FEATURED_SELLER_LIMIT):
    """Return active approved vendors who have at least one live purchasable product."""
    live_product_filter = Q(
        products__approval_status=Product.STATUS_APPROVED,
        products__is_active=True,
        products__category__is_active=True,
        products__variants__is_active=True,
    ) & (
        Q(products__product_type=Product.TYPE_DIGITAL)
        | Q(products__variants__inventory__allow_backorder=True)
        | Q(
            products__variants__inventory__quantity__gt=F(
                "products__variants__inventory__reserved_quantity"
            )
        )
    )
    return list(
        VendorProfile.objects.filter(status=VendorProfile.STATUS_ACTIVE)
        .annotate(live_product_count=Count("products", filter=live_product_filter, distinct=True))
        .filter(live_product_count__gt=0)
        .order_by("-live_product_count", "-approved_at", "store_name")[:limit]
    )


def get_homepage_marketplace_context(request, root_categories):
    """
    Assemble bounded homepage marketplace sections using a single deduplicated
    product-hydration pass to minimize queries and eliminate N+1 overhead.
    """
    id_base = _eligible_id_base_qs()

    # Fetch IDs cleanly using 1 bounded scan of newest eligible items plus targeted queries
    recent_pool = list(
        id_base.values_list(
            "id",
            "category_id",
            "product_type",
            "vendor_id",
            "variants__compare_at_price",
            "variants__price",
        )
        .order_by("-created_at")
        .distinct()[:80]
    )

    seen_new = []
    deal_ids = []
    digital_ids = []
    seen_deal_set = set()
    seen_digital_set = set()
    seen_new_set = set()
    cat_product_map = {}

    for pid, cat_id, ptype, _, cmp_price, price in recent_pool:
        if pid not in seen_new_set and len(seen_new) < SECTION_LIMIT:
            seen_new.append(pid)
            seen_new_set.add(pid)
        if cmp_price and price is not None and cmp_price > price and pid not in seen_deal_set:
            if len(deal_ids) < SECTION_LIMIT:
                deal_ids.append(pid)
                seen_deal_set.add(pid)
        if ptype == Product.TYPE_DIGITAL and pid not in seen_digital_set and len(digital_ids) < 4:
            digital_ids.append(pid)
            seen_digital_set.add(pid)
        cat_bucket = cat_product_map.setdefault(cat_id, [])
        if pid not in cat_bucket:
            cat_bucket.append(pid)

    valid_sales = (
        Q(variants__order_items__isnull=False)
        & ~Q(variants__order_items__suborder__fulfillment_status=SubOrder.FULFILLMENT_CANCELLED)
        & ~Q(variants__order_items__suborder__master_order__order_status=Order.ORDER_STATUS_CANCELLED)
    )
    bestseller_ids = list(
        id_base.annotate(sold_units=Sum("variants__order_items__quantity", filter=valid_sales))
        .filter(sold_units__gt=0)
        .order_by("-sold_units", "-created_at")
        .values_list("id", flat=True)[:SECTION_LIMIT]
    )

    approved_reviews = Q(reviews__status=ProductReview.STATUS_APPROVED)
    featured_ids = list(
        id_base.annotate(
            is_first_party_rank=Case(When(vendor__isnull=True, then=Value(0)), default=Value(1)),
            rev_cnt=Count("reviews", filter=approved_reviews, distinct=True),
        )
        .order_by("is_first_party_rank", "-rev_cnt", "-created_at")
        .values_list("id", flat=True)
        .distinct()[:SECTION_LIMIT]
    )

    recommended_ids = _pick_recommended_ids(request, id_base, limit=SECTION_LIMIT)

    # Category showcases derived cleanly from configured categories (zero extra queries if already in pool)
    showcase_specs = [
        (
            "electronics",
            "TECH & GADGETS",
            "Electronics",
            "Gadgets, audio accessories, and everyday workspace tech",
            ("electronic", "tech", "gadget", "laptop", "computer", "audio", "keyboard", "headphone", "watch"),
        ),
        (
            "fashion-lifestyle",
            "STYLE & EVERYDAY",
            "Fashion & Lifestyle",
            "Apparel, footwear, accessories, and daily essentials",
            ("fashion", "clothing", "apparel", "shoe", "footwear", "wear", "lifestyle", "home", "kitchen"),
        ),
        (
            "books-learning",
            "STUDY & READING",
            "Books & Learning",
            "Exam guides, notebooks, study kits, and desk organizers",
            ("book", "study", "learning", "education", "exam", "stationery", "notes", "academic"),
        ),
    ]

    showcase_id_lists = {}
    showcase_urls = {}
    for sec_id, _, _, _, keywords in showcase_specs:
        matched_roots, cat_ids = _match_categories_by_keywords(root_categories, keywords)
        if cat_ids:
            collected = []
            for cid in cat_ids:
                for pid in cat_product_map.get(cid, []):
                    if pid not in collected:
                        collected.append(pid)
                    if len(collected) >= 4:
                        break
                if len(collected) >= 4:
                    break
            if not collected:
                collected = list(
                    id_base.filter(category_id__in=cat_ids)
                    .order_by("-created_at")
                    .values_list("id", flat=True)
                    .distinct()[:4]
                )
            if collected:
                showcase_id_lists[sec_id] = collected
                showcase_urls[sec_id] = _store_url(category=matched_roots[0].slug)

    # Collect union of all product IDs needed and hydrate ONCE
    needed_ids = set(seen_new) | set(deal_ids) | set(bestseller_ids) | set(featured_ids) | set(recommended_ids) | set(digital_ids)
    for ids in showcase_id_lists.values():
        needed_ids.update(ids)

    products_by_id = {}
    if needed_ids:
        hydrated = get_storefront_base_queryset(require_available_stock=False, include_annotations=True).filter(
            id__in=needed_ids
        )
        products_by_id = {p.id: p for p in hydrated}

    def _resolve(id_list):
        return [products_by_id[pid] for pid in id_list if pid in products_by_id]

    sections = []

    def _add_section(sec_id, eyebrow, title, subtitle, view_all_url, id_list):
        items = _resolve(id_list)
        if items:
            sections.append(
                {
                    "id": sec_id,
                    "eyebrow": eyebrow,
                    "title": title,
                    "subtitle": subtitle,
                    "view_all_url": view_all_url,
                    "products": items,
                }
            )

    _add_section(
        "todays-deals",
        "VALUE & SAVINGS",
        "Today's Deals",
        "Real price drops from active sellers and NPTOR Official listings",
        _store_url(deals="1"),
        deal_ids,
    )
    _add_section(
        "best-sellers",
        "MOST POPULAR",
        "Best Sellers",
        "Top-ordered products verified by real marketplace orders",
        _store_url(sort="rating"),
        bestseller_ids,
    )
    _add_section(
        "featured-products",
        "CURATED PICKS",
        "Featured Products",
        "NPTOR Official selections and verified seller highlights",
        _store_url(),
        featured_ids,
    )
    _add_section(
        "new-arrivals",
        "JUST ADDED",
        "New Arrivals",
        "Latest approved products ready for immediate checkout",
        _store_url(sort="newest"),
        seen_new,
    )
    _add_section(
        "recommended-products",
        "TAILORED PICKS",
        "Recommended for You",
        "Selected from your browsing history, wishlist, or top-rated items",
        _store_url(sort="rating"),
        recommended_ids,
    )

    for sec_id, eyebrow, title, subtitle, _ in showcase_specs:
        if sec_id in showcase_id_lists:
            _add_section(sec_id, eyebrow, title, subtitle, showcase_urls[sec_id], showcase_id_lists[sec_id])

    _add_section(
        "digital-products",
        "INSTANT ACCESS",
        "Digital Products",
        "Downloadable guides, mock test packs, and digital resources",
        _store_url(product_type=Product.TYPE_DIGITAL),
        digital_ids,
    )

    # Build category tiles reusing already hydrated representative product images (zero extra queries!)
    cat_to_root = {}
    roots = list(root_categories[:CATEGORY_TILE_LIMIT])
    for root in roots:
        cat_to_root[root.id] = root.id
        for child in root.children.all():
            if child.is_active:
                cat_to_root[child.id] = root.id

    rep_images = {}
    for prod in products_by_id.values():
        root_id = cat_to_root.get(prod.category_id)
        if root_id and root_id not in rep_images and prod.primary_image:
            rep_images[root_id] = prod.primary_image.image.url

    category_tiles = [
        {
            "category": root,
            "image_url": rep_images.get(root.id, ""),
            "url": _store_url(category=root.slug),
        }
        for root in roots
    ]

    featured_vendors = get_featured_vendors()

    return {
        "category_tiles": category_tiles,
        "marketplace_sections": sections,
        "featured_vendors": featured_vendors,
        "has_marketplace_products": bool(seen_new),
        "todays_deals_count": len(deal_ids),
    }
