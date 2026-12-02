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


def is_product_storefront_eligible(product):
    """Return True if a product is approved, active, in an active category, and owned by NPTOR or an active seller."""
    if product is None:
        return False
    return (
        product.approval_status == Product.STATUS_APPROVED
        and bool(product.is_active)
        and bool(product.category_id and product.category.is_active)
        and (product.vendor_id is None or product.vendor.status == VendorProfile.STATUS_ACTIVE)
    )


def is_product_cod_eligible(product):
    """Return True only if product is physical, COD-enabled, and its seller permits COD."""
    if not product or product.product_type != Product.TYPE_PHYSICAL or not product.is_cod_eligible:
        return False
    return product.vendor is None or bool(product.vendor.is_cod_enabled)


def is_variant_purchasable(product, variant):
    """Return True if an active variant is digital or has available/backorderable physical stock."""
    if not product or not variant or not variant.is_active:
        return False
    if product.product_type == Product.TYPE_DIGITAL:
        return True
    inv = getattr(variant, "inventory", None)
    if not inv:
        return False
    return bool(inv.allow_backorder or inv.available_quantity > 0)


def pick_primary_variant(product, *, prefer_discounted=False):
    """
    Pick the canonical display variant for cards and product detail from prefetched
    active variants: prefer the lowest-priced purchasable active variant, else cheapest active.
    When prefer_discounted=True, prioritize purchasable discounted variants first.
    """
    variants = [v for v in product.variants.all() if v.is_active]
    if not variants:
        return None
    variants.sort(key=lambda v: (v.price, v.id))
    if prefer_discounted:
        for v in variants:
            if v.compare_at_price and v.compare_at_price > v.price and is_variant_purchasable(product, v):
                return v
    for v in variants:
        if is_variant_purchasable(product, v):
            return v
    return variants[0]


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
    """
    Return (product_ids, is_personalized) from session/wishlist signals, or fall back to top-rated items.
    """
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
                return rec_ids, True

    if request.user.is_authenticated:
        wish_pairs = list(
            Wishlist.objects.filter(user=request.user).values_list("product_id", "product__category_id")
        )
        if wish_pairs:
            wish_prod_ids = [pair[0] for pair in wish_pairs]
            wish_cats = list({pair[1] for pair in wish_pairs if pair[1]})
            if wish_cats:
                rec_ids = list(
                    eligible_id_qs.filter(category_id__in=wish_cats)
                    .exclude(id__in=wish_prod_ids)
                    .order_by("-created_at")
                    .values_list("id", flat=True)
                    .distinct()[:limit]
                )
                if not rec_ids:
                    rec_ids = list(
                        eligible_id_qs.filter(category_id__in=wish_cats)
                        .order_by("-created_at")
                        .values_list("id", flat=True)
                        .distinct()[:limit]
                    )
                if rec_ids:
                    return rec_ids, True

    approved_reviews = Q(reviews__status=ProductReview.STATUS_APPROVED)
    return (
        list(
            eligible_id_qs.annotate(
                avg_r=Avg("reviews__rating", filter=approved_reviews),
                cnt_r=Count("reviews", filter=approved_reviews, distinct=True),
            )
            .filter(cnt_r__gt=0, avg_r__gte=4.0)
            .order_by("-avg_r", "-cnt_r", "-created_at")
            .values_list("id", flat=True)[:limit]
        ),
        False,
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


def _root_tree_ids(root_cat):
    """Return root category ID and all active direct child IDs."""
    return [root_cat.id] + [c.id for c in root_cat.children.all() if c.is_active]


def get_homepage_marketplace_context(request, root_categories):
    """
    Assemble bounded homepage marketplace sections using targeted ID queries
    and a single deduplicated product-hydration pass.
    """
    id_base = _eligible_id_base_qs()

    seen_new = list(
        id_base.order_by("-created_at").values_list("id", flat=True).distinct()[:SECTION_LIMIT]
    )

    discounted_stocked_q = (
        Q(variants__is_active=True, variants__compare_at_price__gt=F("variants__price"))
        & (
            Q(product_type=Product.TYPE_DIGITAL)
            | Q(variants__inventory__allow_backorder=True)
            | Q(variants__inventory__quantity__gt=F("variants__inventory__reserved_quantity"))
        )
    )
    deal_qs = Product.objects.filter(
        eligible_vendor_q(),
        discounted_stocked_q,
        approval_status=Product.STATUS_APPROVED,
        is_active=True,
        category__is_active=True,
    )
    todays_deals_count = deal_qs.values("id").distinct().count()
    deal_ids = (
        list(deal_qs.order_by("-created_at").values_list("id", flat=True).distinct()[:SECTION_LIMIT])
        if todays_deals_count
        else []
    )

    digital_ids = list(
        id_base.filter(product_type=Product.TYPE_DIGITAL)
        .order_by("-created_at")
        .values_list("id", flat=True)
        .distinct()[:4]
    )

    # Best Sellers: sum across ALL variants of currently eligible products, excluding cancelled & unpaid pending orders
    valid_sales = (
        Q(variants__order_items__isnull=False)
        & (
            Q(variants__order_items__suborder__master_order__online_payment_status=Order.ONLINE_STATUS_PAID)
            | Q(variants__order_items__suborder__master_order__payment_method=Order.PAYMENT_METHOD_COD)
        )
        & ~Q(variants__order_items__suborder__fulfillment_status=SubOrder.FULFILLMENT_CANCELLED)
        & ~Q(variants__order_items__suborder__master_order__order_status=Order.ORDER_STATUS_CANCELLED)
    )
    eligible_product_ids = id_base.values("id")
    bestseller_ids = list(
        Product.objects.filter(id__in=eligible_product_ids)
        .annotate(sold_units=Sum("variants__order_items__quantity", filter=valid_sales))
        .filter(sold_units__gt=0)
        .order_by("-sold_units", "-created_at")
        .values_list("id", flat=True)[:SECTION_LIMIT]
    )

    approved_reviews = Q(reviews__status=ProductReview.STATUS_APPROVED)
    featured_candidates = list(
        id_base.annotate(
            is_first_party_rank=Case(When(vendor__isnull=True, then=Value(0)), default=Value(1)),
            rev_cnt=Count("reviews", filter=approved_reviews, distinct=True),
        )
        .order_by("is_first_party_rank", "-rev_cnt", "-created_at")
        .values_list("id", flat=True)
        .distinct()[: SECTION_LIMIT * 2]
    )
    # Reduce duplication with already selected showcase IDs when surplus candidates exist
    already_featured_pool = set(seen_new)
    non_dup_featured = [pid for pid in featured_candidates if pid not in already_featured_pool]
    if len(non_dup_featured) >= 4:
        featured_ids = non_dup_featured[:SECTION_LIMIT]
    else:
        featured_ids = featured_candidates[:SECTION_LIMIT]

    recommended_ids, is_personalized_recs = _pick_recommended_ids(request, id_base, limit=SECTION_LIMIT)

    # Data-driven Category Showcases: prefer primary showcase departments first, then any active root category
    preferred_keywords = (
        ("TECH & GADGETS", ("electronic", "tech", "gadget", "laptop", "computer", "audio", "keyboard", "headphone", "watch")),
        ("STYLE & EVERYDAY", ("fashion", "clothing", "apparel", "shoe", "footwear", "wear", "lifestyle", "home", "kitchen")),
        ("STUDY & READING", ("book", "study", "learning", "education", "exam", "stationery", "notes", "academic")),
    )
    used_root_ids = set()
    ordered_showcase_roots = []
    for eyebrow, keywords in preferred_keywords:
        matched_roots, _ = _match_categories_by_keywords(root_categories, keywords)
        for root in matched_roots:
            if root.id not in used_root_ids:
                ordered_showcase_roots.append((root, eyebrow))
                used_root_ids.add(root.id)
                break

    if len(ordered_showcase_roots) < 3:
        for root in root_categories:
            if root.id not in used_root_ids:
                ordered_showcase_roots.append((root, "DEPARTMENT HIGHLIGHTS"))
                used_root_ids.add(root.id)
            if len(ordered_showcase_roots) >= 3:
                break

    showcase_entries = []
    for root, eyebrow in ordered_showcase_roots:
        tree_ids = _root_tree_ids(root)
        collected = list(
            id_base.filter(category_id__in=tree_ids)
            .order_by("-created_at")
            .values_list("id", flat=True)
            .distinct()[:4]
        )
        if collected:
            showcase_entries.append((f"cat-{root.slug}", eyebrow, root.name, f"Browse approved items in {root.name}", _store_url(category=root.slug), collected))

    # Collect union of all product IDs needed and hydrate ONCE
    needed_ids = set(seen_new) | set(deal_ids) | set(bestseller_ids) | set(featured_ids) | set(recommended_ids) | set(digital_ids)
    for _, _, _, _, _, ids in showcase_entries:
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
        "Top-ordered products verified by confirmed marketplace orders",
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
        "Latest approved physical listings and digital previews",
        _store_url(sort="newest"),
        seen_new,
    )
    _add_section(
        "recommended-products",
        "TAILORED PICKS" if is_personalized_recs else "CUSTOMER FAVORITES",
        "Recommended for You" if is_personalized_recs else "Top Rated Products",
        (
            "Selected from your recent browsing history and saved wishlist"
            if is_personalized_recs
            else "Highest-rated approved products across NPTOR Marketplace"
        ),
        _store_url(sort="rating"),
        recommended_ids,
    )

    for sec_id, eyebrow, title, subtitle, url, ids in showcase_entries:
        _add_section(sec_id, eyebrow, title, subtitle, url, ids)

    _add_section(
        "digital-products",
        "DIGITAL PREVIEW",
        "Digital Products",
        "Preview downloadable guides and study packs (public digital checkout launching soon)",
        _store_url(product_type=Product.TYPE_DIGITAL),
        digital_ids,
    )

    # Build category tiles reusing already hydrated representative product images (zero extra queries!)
    cat_to_root = {}
    roots = list(root_categories[:CATEGORY_TILE_LIMIT])
    for root in roots:
        for cid in _root_tree_ids(root):
            cat_to_root[cid] = root.id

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
        "todays_deals_count": todays_deals_count,
    }
