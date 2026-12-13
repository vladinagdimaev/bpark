from datetime import date
from io import BytesIO
from uuid import uuid4

from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .models import AREA_CHOICES, GATE_CHOICES, Gate, Report


def photo(color):
    data = BytesIO()
    Image.new("RGB", (16, 10), color).save(data, "PNG")
    return SimpleUploadedFile(f"{color}.png", data.getvalue(), content_type="image/png")


class GateReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user("volunteer")
        cls.coordinator = User.objects.create_user("coordinator")
        permission = Permission.objects.get(codename="publish_report")
        cls.author.user_permissions.add(permission)
        cls.coordinator.user_permissions.add(permission)
        cls.admin = User.objects.create_superuser("manager")

    def make_report(self, day, report_type=Report.Type.GATES, state=Report.State.PUBLIC):
        return Report.objects.create(
            owner=self.author, visited_on=date(2026, 12, day), report_type=report_type, state=state,
        )

    def gate_data(self, **changes):
        return {
            "visited_on": "2026-12-05", "reviewers": [self.author.pk],
            "areas-TOTAL_FORMS": 1, "areas-INITIAL_FORMS": 0, "areas-0-gate": 2,
            **changes,
        }

    def test_partial_report_autosaves_and_uses_existing_publication_roles(self):
        self.client.force_login(self.author)
        choose = self.client.get(reverse("new"))
        self.assertContains(choose, "הוספת אזור")
        self.assertContains(choose, "הוספת שער")
        start = reverse("new_gates")
        self.assertContains(self.client.get(start), "הוספת שער")

        key = str(uuid4())
        data = self.gate_data(**{
            "draft_key": key, "areas-0-stairs_presence": "no", "areas-0-stairs_feature": "accessible",
            "areas-0-stairs_description": "גישה ממפלס הרחוב", "areas-0-bins_feature": "underground",
        })
        result = self.client.post(start, data, HTTP_ACCEPT="application/json").json()
        self.assertTrue(result["saved"])
        report = Report.objects.get(pk=result["pk"])
        self.assertEqual(report.report_type, Report.Type.GATES)
        self.assertEqual(report.reviewers.get(), self.author)
        row = report.gate_observations.get()
        self.assertEqual(row.stairs_presence, "no")
        self.assertEqual(row.stairs_feature, "")
        self.assertEqual(row.stairs_description, "גישה ממפלס הרחוב")
        self.assertEqual(row.sidewalk_presence, "")
        self.assertEqual(row.bins_presence, "")
        self.assertEqual(row.bins_feature, "underground")
        self.assertEqual(self.client.post(start, data, HTTP_ACCEPT="application/json").json()["areas"], {"2": row.pk})
        self.assertEqual(self.client.post(reverse("new"), data, HTTP_ACCEPT="application/json").status_code, 409)

        data.update({"areas-INITIAL_FORMS": 1, "areas-0-id": row.pk, "areas-0-bollards_presence": "yes"})
        self.assertRedirects(self.client.post(result["url"], data), result["url"])
        row.refresh_from_db()
        self.assertEqual(row.bollards_presence, "yes")
        self.assertEqual(self.client.get(reverse("new_area", args=[report.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("report", args=[report.pk])).status_code, 404)
        self.client.post(reverse("transition", args=[report.pk, "submit"]))
        publish = reverse("transition", args=[report.pk, "publish"])
        self.assertContains(self.client.get(result["url"]), "פרסום דו״ח")
        self.client.force_login(self.coordinator)
        review = self.client.get(result["url"], {"gate": 2})
        self.assertContains(review, "גישה ממפלס הרחוב")
        self.assertContains(review, "פרסום דו״ח")
        self.assertNotContains(review, "תצוגת קריאה")
        self.assertRedirects(self.client.post(publish), result["url"])

        self.client.logout()
        page = self.client.get(reverse("report", args=[report.pk]), {"gate": 2})
        self.assertContains(page, "ממצאי הסקירה")
        self.assertContains(page, "לא נבדק")
        self.assertContains(page, "מוטמן")
        self.assertNotContains(page, "<dd>נגיש</dd>")

    def test_fixed_gate_images_are_shared_and_replaceable_in_admin(self):
        self.assertEqual([(gate.pk, str(gate)) for gate in Gate.objects.all()], GATE_CHOICES)
        self.client.force_login(self.admin)
        change = reverse("admin:park_gate_change", args=[1])
        invalid = self.client.post(change, {"upload": photo("red"), "image_alt": ""})
        self.assertContains(invalid, "הזינו תיאור חלופי")
        self.assertFalse(Gate.objects.get(pk=1).image)
        response = self.client.post(change, {"upload": photo("red"), "image_alt": "הכניסה מכיוון ירושלים"})
        self.assertEqual(response.status_code, 302)
        permanent = reverse("gate_photo", args=[1])
        first_image = self.client.get(permanent).content
        self.assertTrue(first_image.startswith(b"\xff\xd8"))
        reports = [self.make_report(day) for day in (2, 3)]
        for report in reports:
            page = self.client.get(reverse("report", args=[report.pk]))
            self.assertContains(page, f'src="{permanent}" alt="הכניסה מכיוון ירושלים"')
        self.assertEqual(self.client.post(change, {
            "upload": photo("blue"), "image_alt": "הכניסה מרחוב ירושלים",
        }).status_code, 302)
        self.assertNotEqual(self.client.get(permanent).content, first_image)
        old_report = reverse("report", args=[reports[0].pk])
        self.assertContains(self.client.get(old_report), 'alt="הכניסה מרחוב ירושלים"')
        no_image = reverse("gate_photo", args=[4])
        self.assertEqual(self.client.get(no_image).status_code, 404)
        self.assertNotContains(self.client.get(old_report, {"gate": 4}), no_image)

    def test_field_photos_can_be_added_retried_and_removed(self):
        self.client.force_login(self.author)
        first = self.client.post(reverse("new_gates"), self.gate_data(**{
            "areas-0-camera": photo("red"), "areas-0-upload": [photo("green"), photo("blue")],
        }), HTTP_ACCEPT="application/json").json()
        photos = first["photos"][0]
        self.assertEqual(len(photos), 3)
        for item in photos:
            self.assertEqual(self.client.get(item["url"]).headers["Content-Type"], "image/jpeg")
            self.assertContains(self.client.get(first["url"]), item["url"])

        saved = self.gate_data(**{"areas-INITIAL_FORMS": 1, "areas-0-id": first["rows"][0]})
        retry = self.client.post(first["url"], {
            **saved, "areas-0-upload": [photo("green"), photo("blue")],
        }, HTTP_ACCEPT="application/json").json()
        self.assertEqual(retry["photos"][0], photos)
        removed = self.client.post(first["url"], {
            **saved, "areas-0-remove_photos": [photos[0]["id"], photos[1]["id"]],
        }, HTTP_ACCEPT="application/json").json()
        self.assertEqual(removed["photos"][0], photos[2:])
        self.assertEqual(self.client.get(photos[0]["url"]).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(photos[2]["url"]).status_code, 404)
        self.client.force_login(self.author)
        self.client.post(reverse("transition", args=[first["pk"], "submit"]))
        self.client.force_login(self.coordinator)
        self.client.post(reverse("transition", args=[first["pk"], "publish"]))
        self.client.logout()
        self.assertEqual(self.client.get(photos[2]["url"]).status_code, 200)
        report = reverse("report", args=[first["pk"]])
        self.assertContains(self.client.get(report, {"gate": 2}), photos[2]["url"])
        self.assertNotContains(self.client.get(report, {"gate": 1}), photos[2]["url"])

    def test_home_cards_find_each_latest_public_report_and_open_one_panel(self):
        home = reverse("home")
        self.assertContains(self.client.get(home), "טרם פורסם דיווח.", count=12)
        first = self.make_report(1, Report.Type.AREAS)
        for number, _ in AREA_CHOICES:
            first.observations.create(area=number, details=f"ממצא באזור {number}")
        newest = self.make_report(2, Report.Type.AREAS)
        newest.observations.create(area=1, details="ממצא עדכני")
        gates = self.make_report(3)
        gates.gate_observations.create(gate_id=2, stairs_presence="yes")
        self.make_report(4, state=Report.State.REVIEW)
        draft = self.make_report(5, Report.Type.AREAS, Report.State.DRAFT)
        draft.observations.create(area=2)
        response = self.client.get(home)
        self.assertEqual(response.context["latest"], gates)
        self.assertEqual(response.context["latest_gate"].report, gates)
        self.assertContains(response, "אזורי הגן ושערי הכניסה")
        self.assertContains(response, gates.get_report_type_display())
        self.assertNotContains(response, reverse("report", args=[draft.pk]))
        self.assertContains(response, f'class="card" href="{reverse("report", args=[gates.pk])}?gate=2#gate-2"')
        for number, name in AREA_CHOICES:
            report = newest if number == 1 else first
            url = reverse("report", args=[report.pk])
            self.assertContains(response, f'class="card" href="{url}?area={number}#area-{number}"')
            panel = self.client.get(url, {"area": number})
            self.assertContains(panel, f'id="area-{number}" data-report-panel')
            self.assertContains(panel, f">{name}</h3>")
            self.assertContains(panel, "data-report-panel", count=1)

    def test_gate_history_only_loads_selected_findings_and_ignores_drafts(self):
        first = self.make_report(1)
        old = first.gate_observations.create(gate_id=2, sidewalk_description="דיווח קודם")
        second = self.make_report(2)
        recent = second.gate_observations.create(gate_id=2, sidewalk_description="דיווח עדכני")
        draft = self.make_report(3, state=Report.State.DRAFT)
        private = draft.gate_observations.create(gate_id=2, sidewalk_description="ממצא פרטי")
        latest = self.make_report(4)
        latest.gate_observations.create(gate_id=2)
        latest.gate_observations.create(gate_id=3, sidewalk_description="ממצא בשער אחר")
        url = reverse("report", args=[latest.pk])
        content = self.client.get(url, {"gate": 2})
        cursor = 0
        for _, name in GATE_CHOICES:
            cursor = content.content.decode().index(name, cursor) + len(name)
        self.assertContains(content, "מוצג דיווח מסיור קודם")
        self.assertContains(content, "דיווח עדכני")
        self.assertNotContains(content, "דיווח קודם")
        self.assertNotContains(content, "ממצא פרטי")
        self.assertNotContains(content, "ממצא בשער אחר")
        self.assertContains(content, f'value="{recent.pk}" selected')
        self.assertContains(content, f'value="{old.pk}"')
        self.assertNotContains(content, f'value="{private.pk}"')
        older = self.client.get(url, {"gate": 2, "history": old.pk}, HTTP_X_REPORT_PANEL="1")
        self.assertContains(older, "דיווח קודם")
        self.assertNotContains(older, "<html")
        self.assertContains(self.client.get(url, {"gate": 2, "history": private.pk}), "דיווח עדכני")

    def test_no_script_gate_editor_and_admin_draft_deletion(self):
        report = self.make_report(1, state=Report.State.DRAFT)
        new_gate = reverse("new_gate", args=[report.pk])
        submit = reverse("transition", args=[report.pk, "submit"])
        self.client.force_login(self.author)
        self.assertContains(self.client.get(new_gate), "שמירת שער")
        edit = reverse("edit", args=[report.pk])
        self.assertRedirects(self.client.post(new_gate, {"gate": 1}), edit)
        self.assertContains(self.client.post(submit, follow=True), "הוסיפו דיווח על אזור, שער")
        report.refresh_from_db()
        self.assertEqual(report.state, Report.State.DRAFT)
        self.client.force_login(self.coordinator)
        self.assertEqual(self.client.post(reverse("delete_report", args=[report.pk])).status_code, 403)
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.post(reverse("delete_report", args=[report.pk])), reverse("desk"))
        self.assertFalse(Report.objects.filter(pk=report.pk).exists())
        self.assertEqual(Gate.objects.count(), 4)

    def test_unified_survey_self_approval_and_live_edit(self):
        self.client.force_login(self.author)
        long_text = "תיאור מפורט " * 100
        data = {
            "visited_on": "2026-12-05", "reviewers": [self.author.pk],
            "areas-TOTAL_FORMS": 1, "areas-INITIAL_FORMS": 0,
            "areas-0-area": 2, "areas-0-status": "active", "areas-0-clear_path": "yes",
            "areas-0-continuous_access": "unknown", "areas-0-caption": long_text,
            "areas-0-details": "אזור בסיור משולב", "areas-0-camera": photo("red"),
            "gates-TOTAL_FORMS": 1, "gates-INITIAL_FORMS": 0,
            "gates-0-gate": 2, "gates-0-stairs_description": long_text, "gates-0-camera": photo("blue"),
        }
        result = self.client.post(reverse("new"), data, HTTP_ACCEPT="application/json").json()
        report = Report.objects.get()
        self.assertEqual(result["rows"], [report.observations.get().pk, report.gate_observations.get().pk])
        self.assertEqual(report.observations.get().caption, long_text.strip())
        self.assertEqual(len(result["photos"][1]), 1)
        for index, prefix in enumerate(["areas", "gates"]):
            data.pop(prefix + "-0-camera")
            data[prefix + "-INITIAL_FORMS"] = 1
            data[prefix + "-0-id"] = result["rows"][index]
        for action in ["submit", "approve", "publish"]:
            self.assertRedirects(self.client.post(reverse("transition", args=[report.pk, action])), result["url"])
            if action == "approve":
                self.assertRedirects(self.client.post(result["url"], data), result["url"])
                report.refresh_from_db()
                self.assertEqual(report.state, Report.State.APPROVED)
                self.assertEqual(self.client.get(reverse("report", args=[report.pk])).status_code, 404)
        report.refresh_from_db()
        published_at = report.published_at
        self.client.force_login(self.coordinator)
        data["summary"] = "עדכון לאחר פרסום"
        self.assertRedirects(self.client.post(result["url"], data), result["url"])
        report.refresh_from_db()
        self.assertEqual(report.state, Report.State.PUBLIC)
        self.assertEqual(report.published_at, published_at)
        self.client.logout()
        url = reverse("report", args=[report.pk])
        self.assertContains(self.client.get(url, {"area": 2}), "אזור בסיור משולב")
        page = self.client.get(url, {"gate": 2})
        self.assertContains(page, long_text.strip())
        self.assertContains(page, "עדכון לאחר פרסום")
        self.client.force_login(self.author)
        self.assertRedirects(self.client.post(reverse("delete_report", args=[report.pk])), reverse("desk"))

    def test_volunteer_cannot_edit_own_approved_or_published_report(self):
        volunteer = User.objects.create_user("regular")
        self.client.force_login(volunteer)
        for state in [Report.State.APPROVED, Report.State.PUBLIC]:
            report = Report.objects.create(owner=volunteer, state=state)
            for route in ["edit", "new_area", "new_gate", "delete_report"]:
                self.assertEqual(self.client.post(reverse(route, args=[report.pk])).status_code, 403)
