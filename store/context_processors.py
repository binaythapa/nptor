from django.db.models import Sum

from cart.models import Cart, CartItem
from store.selectors import get_active_root_categories
from vendors.models import VendorProfile


def store_context(request):
    """
    Provides store categories and cart item count for store & marketplace navigation
    while reusing request-scoped category results to avoid duplicate queries.
    """
    cart_count = 0
    try:
        if request.user.is_authenticated:
            cart_count = (
                CartItem.objects.filter(cart__user=request.user).aggregate(total=Sum("quantity"))["total"] or 0
            )
        else:
            guest_id = request.session.get("guest_cart_id")
            session_key = request.session.session_key
            if guest_id:
                cart_count = (
                    CartItem.objects.filter(cart_id=guest_id).aggregate(total=Sum("quantity"))["total"] or 0
                )
            elif session_key:
                cart_count = (
                    CartItem.objects.filter(cart__session_key=session_key).aggregate(total=Sum("quantity"))["total"]
                    or 0
                )
    except Exception:
        cart_count = 0

    try:
        categories = get_active_root_categories(request)
    except Exception:
        categories = []

    is_active_vendor = False
    try:
        if request.user.is_authenticated:
            is_active_vendor = VendorProfile.objects.filter(
                user=request.user, status=VendorProfile.STATUS_ACTIVE
            ).exists()
    except Exception:
        is_active_vendor = False

    return {
        "store_header_categories": categories,
        "store_cart_count": cart_count,
        "store_user_is_vendor": is_active_vendor,
        "store_query": request.GET.get("q", "") if hasattr(request, "GET") else "",
        "store_category_slug": request.GET.get("category", "") if hasattr(request, "GET") else "",
    }
