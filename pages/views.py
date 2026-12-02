from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages

from quiz.models import Question, Exam, ExamTrack
from pages.models import Feedback
from courses.models import Course
from store.models import Wishlist
from store.selectors import (
    get_active_root_categories,
    get_homepage_marketplace_context,
)
from .forms import TestimonialForm


def home(request):
    """Render the NPTOR e-commerce-first marketplace homepage with integrated education."""
    root_categories = get_active_root_categories(request)
    marketplace_context = get_homepage_marketplace_context(request, root_categories)

    user_wishlist_ids = set()
    if request.user.is_authenticated:
        user_wishlist_ids = set(
            Wishlist.objects.filter(user=request.user).values_list("product_id", flat=True)
        )

    context = {
        **marketplace_context,
        "is_marketplace_home": True,
        "user_wishlist_ids": user_wishlist_ids,
        "total_questions": Question.objects.active().count(),
        "total_exams": Exam.objects.filter(is_published=True).count(),
        "total_tracks": ExamTrack.objects.filter(is_active=True).count(),
        "total_courses": Course.objects.filter(is_published=True, is_public=True).count(),
    }
    return render(request, "pages/home.html", context)


def about(request):
    return render(request, "pages/about.html")


def privacy(request):
    return render(request, "pages/privacy.html")


def terms(request):
    return render(request, "pages/terms.html")


def contact(request):
    return render(request, "pages/contact.html")


@login_required
def feedback(request):
    if request.method == "POST":
        Feedback.objects.create(
            user=request.user,
            email=request.user.email,
            message=request.POST.get("message"),
        )
        return render(request, "pages/feedback.html", {"success": True})

    return render(request, "pages/feedback.html")


@login_required
def submit_testimonial(request):
    if request.method == "POST":
        form = TestimonialForm(request.POST)
        if form.is_valid():
            testimonial = form.save(commit=False)
            testimonial.user = request.user
            testimonial.name = request.user.get_full_name() or request.user.username
            testimonial.is_approved = False
            testimonial.save()
            messages.success(
                request,
                "Thank you! Your testimonial has been submitted for review.",
            )
            return redirect(request.POST.get("next") or "/")

        return redirect(request.POST.get("next") or "/")

    return redirect("/")
