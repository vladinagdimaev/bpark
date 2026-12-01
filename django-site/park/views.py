from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, Case, Q, Value, When
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .forms import ObservationForm, ObservationFormSet, ReportForm
from .models import AREA_CHOICES, MunicipalImage, Observation, Report


def public_reports():
    return Report.objects.filter(state=Report.State.PUBLIC)


def observation_rows(queryset):
    return queryset.defer("photo").annotate(has_photo=Case(
        When(photo=b"", then=Value(False)), default=Value(True), output_field=BooleanField(),
    ))


def public_observations():
    return observation_rows(Observation.objects.filter(report__state=Report.State.PUBLIC))


def home(request):
    reports = list(public_reports())
    latest_by_area = {}
    observations = Observation.objects.filter(report__state=Report.State.PUBLIC)
    for area, report_id in observations.order_by(
        "-report__visited_on", "-report_id"
    ).values_list("area", "report_id"):
        latest_by_area.setdefault(area, report_id)
    return render(request, "park/home.html", {
        "reports": reports,
        "latest": reports[0] if reports else None,
        "areas": [
            (area, name, latest_by_area.get(area))
            for area, name in AREA_CHOICES
        ],
    })


def coordinator(user):
    return user.has_perm("park.publish_report")


def can_review_report(user, report):
    return report.state == Report.State.REVIEW and coordinator(user) and report.owner_id != user.pk


def can_publish_report(user, report):
    return report.state == Report.State.REVIEW and (
        user.is_superuser or can_review_report(user, report)
    )


def accessible_report(user, pk, lock=False):
    reports = Report.objects.select_for_update() if lock else Report.objects
    report = get_object_or_404(reports, pk=pk)
    if report.owner_id != user.pk and not coordinator(user):
        raise Http404
    return report


def report_page(request, report, preview=False):
    history = list(public_observations().filter(
        Q(report__visited_on__lt=report.visited_on) |
        Q(report__visited_on=report.visited_on, report_id__lt=report.pk)
    ).select_related("report").order_by("-report__visited_on", "-report_id"))
    current = {item.area: item for item in observation_rows(report.observations.all())}
    plans = {item.area: item for item in MunicipalImage.objects.defer("image")}
    return render(request, "park/report.html", {
        "report": report, "preview": preview, "overview": plans.get(0),
        "areas": [
            (area, name, plans.get(area), ([current[area]] if area in current else []) +
             [item for item in history if item.area == area])
            for area, name in AREA_CHOICES
        ],
    })


def report_detail(request, pk):
    return report_page(request, get_object_or_404(public_reports(), pk=pk))


@login_required
def preview(request, pk):
    return report_page(request, accessible_report(request.user, pk), preview=True)


def photo_response(data):
    if not data:
        raise Http404
    response = HttpResponse(bytes(data), content_type="image/jpeg")
    response["Cache-Control"] = "private, no-store"
    return response


def observation_photo(request, pk):
    item = get_object_or_404(Observation.objects.select_related("report"), pk=pk)
    if item.report.state != Report.State.PUBLIC and not (
        request.user.is_authenticated and (item.report.owner_id == request.user.pk or coordinator(request.user))
    ):
        raise Http404
    return photo_response(item.photo)


def municipal_photo(request, area):
    return photo_response(get_object_or_404(MunicipalImage, area=area).image)


@login_required
def desk(request):
    return render(request, "park/desk.html", {
        "mine": Report.objects.filter(owner=request.user),
        "other_reports": Report.objects.exclude(owner=request.user).select_related("owner") if request.user.is_superuser else [],
        "queue": Report.objects.filter(state=Report.State.REVIEW).exclude(owner=request.user) if coordinator(request.user) else [],
    })


@login_required
@require_http_methods(["GET"])
def draft_ping(request):
    return HttpResponse(status=204, headers={"Cache-Control": "no-store"})


def resume_draft(pk):
    return JsonResponse({
        "saved": True, "url": reverse("edit", args=[pk]), "reopen": True,
        "areas": dict(Observation.objects.filter(report_id=pk).values_list("area", "pk")),
    })


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def edit(request, pk=None):
    async_save = request.method == "POST" and request.headers.get("Accept") == "application/json"
    draft_key = None
    if async_save and not pk and request.POST.get("draft_key"):
        try:
            draft_key = UUID(request.POST["draft_key"])
        except ValueError:
            return JsonResponse({"error": "מזהה הטיוטה שגוי."}, status=400)
        pk = Report.objects.filter(owner=request.user, draft_key=draft_key).values_list("pk", flat=True).first()
        if pk:
            return resume_draft(pk)
    report = accessible_report(request.user, pk, lock=request.method == "POST") if pk else Report(
        owner=request.user, draft_key=draft_key,
    )
    editable = report.owner_id == request.user.pk and report.state == Report.State.DRAFT
    if request.method == "POST" and not editable:
        raise PermissionDenied
    bound = request.method == "POST"
    form = ReportForm(
        request.POST if bound else None, instance=report,
        initial={"reviewers": [request.user.pk]} if not report.pk else None,
    )
    area_forms = ObservationFormSet(
        request.POST if bound else None, request.FILES if bound else None,
        instance=report, queryset=observation_rows(Observation.objects.all()), prefix="areas",
    ) if editable else None
    if bound:
        report_valid = form.is_valid()
        areas_valid = area_forms.is_valid()
        if report_valid and areas_valid:
            try:
                with transaction.atomic():
                    area_forms.instance = form.save()
                    area_forms.save()
            except IntegrityError:
                if not draft_key:
                    raise
                existing = Report.objects.filter(owner=request.user, draft_key=draft_key).first()
                if not existing:
                    raise
                return resume_draft(existing.pk)
            if async_save:
                return JsonResponse({
                    "saved": True, "url": reverse("edit", args=[report.pk]), "pk": report.pk,
                    "rows": [area_form.instance.pk if area_form.cleaned_data and not
                             area_form.cleaned_data.get("DELETE") else None for area_form in area_forms],
                })
            messages.success(request, "הטיוטה נשמרה.")
            return redirect("edit", pk=report.pk)
        if request.headers.get("Accept") == "application/json":
            errors = [*form.errors.values(), area_forms.non_form_errors()]
            errors.extend(messages for fields in area_forms.errors for messages in fields.values())
            return JsonResponse({"error": " ".join(str(message) for group in errors for message in group)}, status=400)
    previous_by_area = {}
    if editable:
        earlier = public_observations().filter(report__visited_on__lte=report.visited_on)
        for item in earlier.select_related("report").order_by("-report__visited_on", "-report_id"):
            previous_by_area.setdefault(item.area, item)
    return render(request, "park/edit.html", {
        "report": report, "form": form, "editable": editable, "area_forms": area_forms,
        "previous": previous_by_area.values(),
        "can_review": can_review_report(request.user, report),
        "can_publish": can_publish_report(request.user, report),
    })


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def observation_edit(request, pk, area=None):
    report = accessible_report(request.user, pk, lock=request.method == "POST")
    if report.owner_id != request.user.pk or report.state != Report.State.DRAFT:
        raise PermissionDenied
    row = get_object_or_404(report.observations, area=area) if area is not None else Observation(report=report)
    form = ObservationForm(request.POST or None, request.FILES or None, instance=row)
    used = report.observations.exclude(pk=row.pk).values_list("area", flat=True)
    form.fields["area"].choices = [(key, name) for key, name in AREA_CHOICES if key not in used]
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("edit", pk=pk)
    return render(request, "park/observation.html", {"form": form, "report": report, "observation": row})


@login_required
@require_POST
@transaction.atomic
def transition(request, pk, action):
    report = accessible_report(request.user, pk, lock=True)
    if action == "submit" and report.state == Report.State.DRAFT and report.owner_id == request.user.pk:
        if not report.observations.exists() and not report.summary.strip():
            messages.error(request, "הוסיפו דיווח על אזור או סיכום לפני השליחה.")
            return redirect("edit", pk=pk)
        report.state = Report.State.REVIEW
    elif action == "publish" and can_publish_report(request.user, report):
        report.state = Report.State.PUBLIC
        report.published_at = timezone.now()
    elif action == "return" and can_review_report(request.user, report):
        report.state = Report.State.DRAFT
    else:
        raise PermissionDenied
    report.save(update_fields=["state", "published_at"])
    return redirect("edit", pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def delete_report(request, pk):
    if not request.user.is_superuser:
        raise PermissionDenied
    reports = Report.objects.select_related("owner")
    if request.method == "POST":
        reports = reports.select_for_update()
    report = get_object_or_404(reports, pk=pk)
    if request.method == "POST":
        report.delete()
        messages.success(request, "הדו״ח נמחק.")
        return redirect("desk")
    return render(request, "park/delete_report.html", {"report": report})
