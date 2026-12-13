from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import BooleanField, Case, Exists, OuterRef, Prefetch, Q, Value, When
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from .forms import GateObservationForm, GateObservationFormSet, ObservationForm, ObservationFormSet, ReportForm
from .models import (
    AREA_CHOICES, GATE_CHOICES, GATE_COMPONENT_FIELDS,
    Gate, GateFieldPhoto, GateObservation, MunicipalImage, Observation, Report,
)


def public_reports():
    return Report.objects.filter(state=Report.State.PUBLIC)


def observation_rows(queryset):
    return queryset.defer("photo").annotate(has_photo=Case(
        When(photo=b"", then=Value(False)), default=Value(True), output_field=BooleanField(),
    ))


def public_observations():
    return observation_rows(Observation.objects.filter(
        report__state=Report.State.PUBLIC,
    ))


def gate_findings(queryset):
    empty_fields = Q(**dict.fromkeys(GATE_COMPONENT_FIELDS, ""))
    photos = GateFieldPhoto.objects.filter(observation_id=OuterRef("pk"))
    return queryset.filter(~empty_fields | Exists(photos))


def home(request):
    reports = list(public_reports())
    latest_gate = gate_findings(GateObservation.objects.filter(
        report__state=Report.State.PUBLIC,
    )).order_by("-report__visited_on", "-report_id", "gate_id").first()
    latest_by_area = {}
    for area, report_id in public_observations().order_by(
        "-report__visited_on", "-report_id"
    ).values_list("area", "report_id"):
        latest_by_area.setdefault(area, report_id)
    return render(request, "park/home.html", {
        "reports": reports,
        "latest": reports[0] if reports else None,
        "latest_gate": latest_gate,
        "areas": [
            (area, name, latest_by_area.get(area))
            for area, name in AREA_CHOICES
        ],
    })


def coordinator(user):
    return user.has_perm("park.publish_report")


def can_review_report(user, report):
    return report.state == Report.State.REVIEW and coordinator(user)


def can_publish_report(user, report):
    return coordinator(user) and report.state in (Report.State.REVIEW, Report.State.APPROVED)


def can_edit(user, report):
    if report.state == Report.State.DRAFT:
        return report.owner_id == user.pk
    return coordinator(user) and report.state in (Report.State.APPROVED, Report.State.PUBLIC)


def can_delete(user, report):
    return user.is_superuser or (report.owner_id == user.pk and coordinator(user))


def accessible_report(user, pk, lock=False):
    reports = Report.objects.select_for_update() if lock else Report.objects
    report = get_object_or_404(reports, pk=pk)
    if report.owner_id != user.pk and not coordinator(user):
        raise Http404
    return report


def report_panel_context(request, report):
    gates = "gate" in request.GET or ("area" not in request.GET and (
        report.is_gate_report or (not report.observations.exists() and report.gate_observations.exists())
    ))
    scope, choices = ("gate", GATE_CHOICES) if gates else ("area", AREA_CHOICES)
    selection = request.GET.get(scope)
    if not selection:
        current = gate_findings(report.gate_observations) if gates else report.observations
        selection = str(current.order_by(scope).values_list(scope, flat=True).first())
    selected, name = next((pair for pair in choices if str(pair[0]) == selection), choices[0])
    older = Q(report__visited_on__lt=report.visited_on) | Q(
        report__visited_on=report.visited_on, report_id__lt=report.pk,
    )
    model = GateObservation if gates else Observation
    rows = model.objects.filter(
        Q(report_id=report.pk) | (Q(report__state=Report.State.PUBLIC) & older),
        **{scope: selected},
    )
    if gates:
        rows = gate_findings(rows)
    dates = list(rows.order_by("-report__visited_on", "-report_id").values(
        "pk", "report_id", "report__visited_on",
    ))
    history_id = request.GET.get("history")
    chosen = next((entry for entry in dates if str(entry["pk"]) == history_id), dates[0] if dates else None)
    context = {
        "report": report,
        "scope": scope,
        "tabs": [("area", *pair) for pair in AREA_CHOICES] + [("gate", *pair) for pair in GATE_CHOICES],
        "selected": selected,
        "selected_name": name,
        "dates": dates,
        "item": None,
        "has_current": bool(dates and dates[0]["report_id"] == report.pk),
    }
    if gates:
        context["gate"] = Gate.objects.defer("image").annotate(has_image=Case(
            When(image=b"", then=Value(False)), default=Value(True), output_field=BooleanField(),
        )).get(pk=selected)
        if chosen:
            context["item"] = rows.select_related("report").filter(pk=chosen["pk"]).first()
            if context["item"]:
                context["photos"] = context["item"].photos.values_list("pk", flat=True)
    else:
        context["plan"] = MunicipalImage.objects.defer("image").filter(area=selected).first()
        if chosen:
            context["item"] = observation_rows(rows).select_related("report").filter(pk=chosen["pk"]).first()
    return context


def report_page(request, report, preview=False):
    context = report_panel_context(request, report)
    if request.headers.get("X-Report-Panel"):
        return render(request, "park/report_panel.html", context)
    if not report.is_gate_report:
        context["overview"] = MunicipalImage.objects.defer("image").filter(area=0).first()
    context["preview"] = preview
    return render(request, "park/report.html", context)


@vary_on_headers("X-Report-Panel")
def report_detail(request, pk):
    return report_page(request, get_object_or_404(public_reports(), pk=pk))


@login_required
@vary_on_headers("X-Report-Panel")
def preview(request, pk):
    report = accessible_report(request.user, pk)
    return report_page(request, report, preview=True)


def photo_response(data):
    if not data:
        raise Http404
    response = HttpResponse(bytes(data), content_type="image/jpeg")
    response["Cache-Control"] = "private, no-store"
    return response


def check_field_photo_access(user, report):
    if report.state != Report.State.PUBLIC and not (
        user.is_authenticated and (report.owner_id == user.pk or coordinator(user))
    ):
        raise Http404


def observation_photo(request, pk):
    item = get_object_or_404(Observation.objects.select_related("report").defer("photo"), pk=pk)
    check_field_photo_access(request.user, item.report)
    return photo_response(item.photo)


def municipal_photo(request, area):
    return photo_response(get_object_or_404(MunicipalImage, area=area).image)


def gate_photo(request, gate):
    return photo_response(get_object_or_404(Gate, pk=gate).image)


def gate_field_photo(request, pk):
    photo = get_object_or_404(GateFieldPhoto.objects.select_related("observation__report").defer("image"), pk=pk)
    check_field_photo_access(request.user, photo.observation.report)
    return photo_response(photo.image)


@login_required
def desk(request):
    others = Report.objects.exclude(owner=request.user).select_related("owner")
    return render(request, "park/desk.html", {
        "mine": Report.objects.filter(owner=request.user),
        "other_reports": others if request.user.is_superuser else others.filter(
            state__in=[Report.State.APPROVED, Report.State.PUBLIC]
        ) if coordinator(request.user) else [],
        "queue": Report.objects.filter(state=Report.State.REVIEW) if coordinator(request.user) else [],
    })


@login_required
@require_http_methods(["GET"])
def draft_ping(request):
    return HttpResponse(status=204, headers={"Cache-Control": "no-store"})


def resume_draft(report):
    areas = dict(report.observations.values_list("area", "pk"))
    gates = dict(report.gate_observations.values_list("gate_id", "pk"))
    return JsonResponse({
        "saved": True, "url": reverse("edit", args=[report.pk]), "reopen": True,
        "areas": gates if report.is_gate_report else areas,
        "area_rows": areas, "gate_rows": gates,
    })


def saved_draft(report, sections):
    rows = []
    photos = {}
    for section in sections:
        for form in section["forms"]:
            pk = form.instance.pk if form.cleaned_data and not form.cleaned_data.get("DELETE") else None
            if pk and section["is_gate"]:
                photos[len(rows)] = [
                    {"id": key, "url": reverse("gate_field_photo", args=[key])}
                    for key in GateFieldPhoto.objects.filter(observation_id=pk).values_list("pk", flat=True)
                ]
            rows.append(pk)
    return JsonResponse({"saved": True, "url": reverse("edit", args=[report.pk]),
                         "pk": report.pk, "rows": rows, "photos": [photos.get(i, []) for i in range(len(rows))]})


def survey_section(request, report, is_gate, prefix):
    bound = request.method == "POST" and (prefix == "areas" or f"{prefix}-TOTAL_FORMS" in request.POST)
    if is_gate:
        factory = GateObservationFormSet
        rows = GateObservation.objects.select_related("gate").prefetch_related(
            Prefetch("photos", queryset=GateFieldPhoto.objects.defer("image")),
        )
        earlier = gate_findings(GateObservation.objects.filter(report__state=Report.State.PUBLIC))
    else:
        factory = ObservationFormSet
        rows = observation_rows(Observation.objects.all())
        earlier = public_observations()
    forms = factory(request.POST if bound else None, request.FILES if bound else None,
                    instance=report, queryset=rows, prefix=prefix)
    previous = {}
    earlier = earlier.exclude(report=report.pk).filter(report__visited_on__lte=report.visited_on)
    for item in earlier.select_related("report").order_by("-report__visited_on", "-report_id"):
        previous.setdefault(item.gate_id if is_gate else item.area, item)
    return {"forms": forms, "is_gate": is_gate, "previous": previous.items(),
            "template": "park/gate_form.html" if is_gate else "park/area_form.html"}


@login_required
@require_http_methods(["GET", "POST"])
@vary_on_headers("X-Report-Panel")
@transaction.atomic
def edit(request, pk=None, report_type=Report.Type.AREAS):
    async_save = request.method == "POST" and request.headers.get("Accept") == "application/json"
    draft_key = None
    if async_save and not pk and request.POST.get("draft_key"):
        try:
            draft_key = UUID(request.POST["draft_key"])
        except ValueError:
            return JsonResponse({"error": "מזהה הטיוטה שגוי."}, status=400)
        existing = Report.objects.filter(owner=request.user, draft_key=draft_key).first()
        if existing:
            if existing.report_type != report_type:
                return JsonResponse({"error": "סוג הדו״ח אינו תואם לטיוטה."}, status=409)
            return resume_draft(existing)
    report = accessible_report(request.user, pk, lock=request.method == "POST") if pk else Report(
        owner=request.user, draft_key=draft_key, report_type=report_type,
    )
    editable = can_edit(request.user, report)
    if request.method == "POST" and not editable:
        raise PermissionDenied
    bound = request.method == "POST"
    form = ReportForm(
        request.POST if bound else None, instance=report,
        initial={"reviewers": [request.user.pk]} if not report.pk else None,
    )
    # Keep the primary prefix for drafts saved by older clients.
    sections = [
        survey_section(request, report, report.is_gate_report, "areas"),
        survey_section(request, report, not report.is_gate_report, "zones" if report.is_gate_report else "gates"),
    ] if editable else []
    if bound:
        submitted = [section for section in sections if section["forms"].is_bound]
        valid = [section["forms"].is_valid() for section in submitted]
        if form.is_valid() and all(valid):
            try:
                with transaction.atomic():
                    form.save()
                    for section in submitted:
                        section["forms"].instance = report
                        section["forms"].save()
            except IntegrityError:
                if not draft_key:
                    raise
                existing = Report.objects.filter(owner=request.user, draft_key=draft_key).first()
                if not existing or existing.report_type != report.report_type:
                    raise
                return resume_draft(existing)
            if async_save:
                return saved_draft(report, submitted)
            messages.success(request, "הדו״ח נשמר.")
            return redirect("edit", pk=report.pk)
        if request.headers.get("Accept") == "application/json":
            errors = list(form.errors.values())
            for section in submitted:
                forms = section["forms"]
                errors.append(forms.non_form_errors())
                errors.extend(group for fields in forms.errors for group in fields.values())
            return JsonResponse({"error": " ".join(str(message) for group in errors for message in group)}, status=400)
    context = {
        "report": report, "form": form, "editable": editable, "sections": sections,
        "can_delete": can_delete(request.user, report),
        "can_review": can_review_report(request.user, report),
        "can_publish": can_publish_report(request.user, report),
    }
    if not editable:
        context.update(report_panel_context(request, report))
        if request.headers.get("X-Report-Panel"):
            return render(request, "park/report_panel.html", context)
    return render(request, "park/edit.html", context)


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def observation_edit(request, pk, area=None, report_type=Report.Type.AREAS):
    report = accessible_report(request.user, pk, lock=request.method == "POST")
    if not can_edit(request.user, report):
        raise PermissionDenied
    gates = report_type == Report.Type.GATES
    rows = report.gate_observations if gates else report.observations
    location, form_class = ("gate", GateObservationForm) if gates else ("area", ObservationForm)
    row = get_object_or_404(rows, **{location: area}) if area is not None else rows.model(report=report)
    form = form_class(request.POST or None, request.FILES or None, instance=row)
    used = rows.exclude(pk=row.pk).values_list(location, flat=True)
    if gates:
        form.fields["gate"].queryset = Gate.objects.exclude(pk__in=used)
    else:
        form.fields["area"].choices = [(key, name) for key, name in AREA_CHOICES if key not in used]
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("edit", pk=pk)
    return render(request, "park/observation.html", {"form": form, "report": report, "observation": row, "is_gate": gates})


@login_required
@require_POST
@transaction.atomic
def transition(request, pk, action):
    report = accessible_report(request.user, pk, lock=True)
    if action == "submit" and report.state == Report.State.DRAFT and report.owner_id == request.user.pk:
        if not (report.observations.exists() or gate_findings(report.gate_observations).exists() or report.summary.strip()):
            messages.error(request, "הוסיפו דיווח על אזור, שער או סיכום לפני השליחה.")
            return redirect("edit", pk=pk)
        report.state = Report.State.REVIEW
    elif action == "approve" and can_review_report(request.user, report):
        report.state = Report.State.APPROVED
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
    if not coordinator(request.user):
        raise PermissionDenied
    reports = Report.objects.select_related("owner")
    if request.method == "POST":
        reports = reports.select_for_update()
    report = get_object_or_404(reports, pk=pk)
    if not can_delete(request.user, report):
        raise PermissionDenied
    if request.method == "POST":
        report.delete()
        messages.success(request, "הדו״ח נמחק.")
        return redirect("desk")
    return render(request, "park/delete_report.html", {"report": report})
