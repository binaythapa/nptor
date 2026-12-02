import re
from urllib.parse import urlencode
from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

from store.selectors import is_product_cod_eligible, pick_primary_variant

register = template.Library()


@register.filter(name="category_icon")
def category_icon(name):
    """
    Returns an appropriate FontAwesome icon class for any general marketplace
    category name (electronics, fashion, home, beauty, books, groceries, sports, etc.).
    """
    if not name:
        return "fa-tag"
    n = str(name).lower()
    if any(k in n for k in ["digital", "ebook", "software", "pdf", "download"]):
        return "fa-file-arrow-down"
    if any(k in n for k in ["shoe", "sneaker", "footwear", "sandal", "boot", "slide"]):
        return "fa-shoe-prints"
    if any(k in n for k in ["watch", "smartwatch", "wearable"]):
        return "fa-clock"
    if any(k in n for k in ["headphone", "earbud", "audio", "speaker", "soundbar"]):
        return "fa-headphones"
    if any(k in n for k in ["keyboard", "mouse"]):
        return "fa-keyboard"
    if any(k in n for k in ["fashion", "clothing", "apparel", "wear", "shirt", "dress", "hoodie", "jacket", "jeans", "trouser", "activewear", "short", "top"]):
        return "fa-shirt"
    if any(k in n for k in ["keyboard", "mouse"]):
        return "fa-keyboard"
    if any(k in n for k in ["electronic", "tech", "gadget", "mobile", "phone", "computer", "laptop", "monitor", "cable", "charger", "hub", "camera", "engineering"]):
        return "fa-laptop"
    if any(k in n for k in ["home", "kitchen", "furniture", "living", "appliance", "decor"]):
        return "fa-couch"
    if any(k in n for k in ["beauty", "personal care", "cosmetic", "skincare", "fragrance", "health", "wellness"]):
        return "fa-spa"
    if any(k in n for k in ["book", "study", "exam", "guide", "notes", "education", "academic", "learning"]):
        return "fa-book-bookmark"
    if any(k in n for k in ["stationery", "pen", "notebook", "office", "supplies"]):
        return "fa-pen-ruler"
    if any(k in n for k in ["grocery", "groceries", "food", "beverage", "snack", "daily"]):
        return "fa-basket-shopping"
    if any(k in n for k in ["sport", "fitness", "gym", "exercise", "outdoor", "athletic"]):
        return "fa-dumbbell"
    if any(k in n for k in ["toy", "game", "gaming", "baby", "kid"]):
        return "fa-gamepad"
    if any(k in n for k in ["desk", "organizer", "storage"]):
        return "fa-boxes-stacked"
    if any(k in n for k in ["auto", "vehicle", "car", "tool", "hardware"]):
        return "fa-screwdriver-wrench"
    return "fa-layer-group"


@register.filter(name="render_markdown")
def render_markdown(value):
    """
    Safely converts Markdown syntax (headings, bold, italics, lists, paragraphs)
    into sanitized HTML without requiring external third-party dependencies.
    """
    if not value:
        return ""

    # 1. Escape any raw HTML characters to prevent XSS
    text = escape(str(value).strip())

    # 2. Parse headings
    text = re.sub(r"^\s*###\s+(.+)$", r'<h4 class="title is-6 mb-2 mt-4">\1</h4>', text, flags=re.MULTILINE)
    text = re.sub(r"^\s*##\s+(.+)$", r'<h3 class="title is-5 mb-2 mt-4">\1</h3>', text, flags=re.MULTILINE)
    text = re.sub(r"^\s*#\s+(.+)$", r'<h2 class="title is-4 mb-3 mt-4">\1</h2>', text, flags=re.MULTILINE)

    # 3. Bold: **text**
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)

    # 4. Italics: *text* (excluding already formatted bold)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", text)

    # 5. Process lists & paragraphs line by line
    lines = text.split("\n")
    in_list = False
    output_lines = []

    for line in lines:
        stripped = line.strip()
        if re.match(r"^[-*]\s+(.+)$", stripped):
            item_text = re.sub(r"^[-*]\s+", "", stripped)
            if not in_list:
                output_lines.append('<ul class="store-desc-list">')
                in_list = True
            output_lines.append(f"<li>{item_text}</li>")
        else:
            if in_list:
                output_lines.append("</ul>")
                in_list = False
            if stripped:
                if stripped.startswith("<h") and (
                    stripped.endswith("</h3>") or stripped.endswith("</h4>") or stripped.endswith("</h2>")
                ):
                    output_lines.append(stripped)
                else:
                    output_lines.append(f'<p class="mb-3">{stripped}</p>')

    if in_list:
        output_lines.append("</ul>")

    return mark_safe("\n".join(output_lines))

@register.filter(name="get_item")
def get_item(dictionary, key):
    """Safe dictionary lookup in templates."""
    if isinstance(dictionary, dict):
        return dictionary.get(key, 0)
    return 0


@register.filter(name="star_range")
def star_range(rating):
    """Returns a list of 5 booleans indicating filled stars."""
    try:
        val = int(round(float(rating)))
    except (ValueError, TypeError):
        val = 0
    return [i < val for i in range(5)]


@register.filter(name="discount_percentage")
def discount_percentage(price, compare_at_price):
    """Return integer discount percentage when compare_at_price exceeds price."""
    try:
        if compare_at_price and price is not None and compare_at_price > price > 0:
            pct = int(round(((compare_at_price - price) / compare_at_price) * 100))
            return max(0, min(pct, 99))
    except Exception:
        return 0
    return 0


@register.filter(name="primary_active_variant")
def primary_active_variant(product, prefer_discounted=False):
    """Return the canonical purchasable active variant from prefetched variants."""
    if not product:
        return None
    return pick_primary_variant(product, prefer_discounted=bool(prefer_discounted))


@register.filter(name="is_cod_available")
def is_cod_available(product):
    """Return True if physical product and its seller both allow Cash on Delivery."""
    return is_product_cod_eligible(product)


@register.simple_tag(takes_context=True)
def catalog_url(context, **updates):
    """
    Build a catalog query string preserving existing active filters while updating
    or removing specific query keys (pass key=None or key='' to remove).
    """
    request = context.get("request")
    params = request.GET.copy() if request is not None else {}
    if "page" not in updates:
        params.pop("page", None)
    for key, val in updates.items():
        if val in (None, "", False):
            params.pop(key, None)
        else:
            params[key] = str(val)
    encoded = params.urlencode() if hasattr(params, "urlencode") else urlencode(params)
    return f"?{encoded}" if encoded else "?"

