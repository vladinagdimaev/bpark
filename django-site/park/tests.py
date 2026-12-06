from datetime import date
from io import BytesIO

from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .models import Report


class PublicationTests(TestCase):
    def test_partial_report_with_photo_and_independent_approval(self):
        author = User.objects.create_user("vladi")
        reviewer = User.objects.create_user("ariel")
        permission = Permission.objects.get(codename="publish_report")
        author.user_permissions.add(permission)
        reviewer.user_permissions.add(permission)
        self.client.force_login(author)
        image = BytesIO()
        Image.new("RGB", (12, 10)).save(image, "PNG")
        response = self.client.post(reverse("new"), {
            "visited_on": "2026-11-10", "reviewers": [author.pk], "summary": "סיור בדיקה",
            "areas-TOTAL_FORMS": "1", "areas-INITIAL_FORMS": "0",
            "areas-0-area": "4", "areas-0-status": "active",
            "areas-0-clear_path": "yes", "areas-0-continuous_access": "unknown",
            "areas-0-camera": SimpleUploadedFile("capture.png", image.getvalue(), content_type="image/png"),
        })
        self.assertEqual(response.status_code, 302)
        report = Report.objects.get()
        self.assertContains(self.client.get(response.url), "הוספת אזור")
        item = report.observations.get()
        photo_url = reverse("observation_photo", args=[item.pk])
        public_url = reverse("report", args=[report.pk])
        self.assertEqual(self.client.get(photo_url).status_code, 200)
        self.assertContains(self.client.get(reverse("preview", args=[report.pk]), {"area": 4}), photo_url)
        self.assertEqual(self.client.post(reverse("transition", args=[report.pk, "submit"])).status_code, 302)
        self.assertEqual(self.client.post(reverse("transition", args=[report.pk, "publish"])).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(photo_url).status_code, 404)
        self.assertEqual(self.client.get(public_url).status_code, 404)
        self.client.force_login(reviewer)
        self.assertContains(self.client.get(reverse("edit", args=[report.pk])), "פרסום דו״ח")
        self.assertEqual(self.client.post(reverse("transition", args=[report.pk, "publish"])).status_code, 302)
        self.client.logout()
        self.assertEqual(self.client.get(photo_url).status_code, 200)
        self.assertContains(self.client.get(public_url), "מצללת מטפסים")
        self.assertContains(self.client.get(reverse("home")), f"{public_url}?area=4#area-4")

        newest = Report.objects.create(owner=author, visited_on=date(2026, 11, 20), state=Report.State.PUBLIC)
        home = self.client.get(reverse("home"))
        self.assertEqual(home.context["latest"], newest)
        self.assertContains(home, f"{public_url}?area=4#area-4")
        self.assertContains(self.client.get(reverse("report", args=[newest.pk]), {"area": 4}), "מוצג דיווח מסיור קודם")

    def test_superuser_can_publish_own_submitted_report(self):
        author = User.objects.create_superuser("admin")
        report = Report.objects.create(owner=author, summary="סיור בדיקה")
        edit_url = reverse("edit", args=[report.pk])
        publish_url = reverse("transition", args=[report.pk, "publish"])
        self.client.force_login(author)
        self.assertEqual(self.client.post(publish_url).status_code, 403)
        self.assertEqual(self.client.post(reverse("transition", args=[report.pk, "submit"])).status_code, 302)
        self.assertContains(self.client.get(edit_url), "פרסום דו״ח")
        self.assertEqual(self.client.post(publish_url).status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.state, Report.State.PUBLIC)
        self.assertIsNotNone(report.published_at)

    def test_autosave_reuses_draft_and_keeps_photo(self):
        author = User.objects.create_user("field-reviewer")
        self.client.force_login(author)
        image = BytesIO()
        Image.new("RGB", (12, 10)).save(image, "PNG")
        data = {
            "draft_key": "4c70bddc-6faf-4008-a2cd-76fe361fc61e",
            "visited_on": "2026-11-10", "reviewers": [author.pk],
            "areas-TOTAL_FORMS": "2", "areas-INITIAL_FORMS": "0",
            "areas-0-area": "4", "areas-0-status": "active",
            "areas-0-clear_path": "yes", "areas-0-continuous_access": "unknown",
            "areas-1-area": "", "areas-1-status": "unknown",
            "areas-1-clear_path": "unknown", "areas-1-continuous_access": "unknown",
        }
        response = self.client.post(reverse("new"), {
            **data, "areas-0-camera": SimpleUploadedFile("capture.png", image.getvalue()),
        }, HTTP_ACCEPT="application/json")
        result = response.json()
        self.assertTrue(result["saved"])
        item_id, empty_id = result["rows"]
        self.assertIsNone(empty_id)
        retry = self.client.post(reverse("new"), data, HTTP_ACCEPT="application/json").json()
        self.assertEqual(retry["areas"], {"4": item_id})
        self.assertEqual(Report.objects.count(), 1)

        data.update({
            "summary": "עודכן בשמירה אוטומטית", "areas-INITIAL_FORMS": "1",
            "areas-0-id": str(item_id), "areas-1-area": "5",
        })
        followup = self.client.post(result["url"], data, HTTP_ACCEPT="application/json").json()
        self.assertTrue(followup["saved"])
        report = Report.objects.get()
        self.assertEqual(report.state, Report.State.DRAFT)
        self.assertEqual(report.summary, data["summary"])
        self.assertEqual(report.observations.count(), 2)
        self.assertTrue(report.observations.get(pk=item_id).photo)

    def test_only_superuser_can_delete_after_confirmation(self):
        author = User.objects.create_user("report-author")
        author.user_permissions.add(Permission.objects.get(codename="publish_report"))
        admin = User.objects.create_superuser("report-admin")
        report = Report.objects.create(owner=author, state=Report.State.PUBLIC)
        observation = report.observations.create(area=1, photo=b"test photo")
        delete_url = reverse("delete_report", args=[report.pk])
        edit_url = reverse("edit", args=[report.pk])

        self.client.force_login(author)
        self.assertNotContains(self.client.get(edit_url), "מחיקת דו״ח")
        self.assertEqual(self.client.post(delete_url).status_code, 403)

        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("desk")), edit_url)
        self.assertContains(self.client.get(edit_url), delete_url)
        self.assertContains(self.client.get(delete_url), "אישור מחיקה לצמיתות")
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())
        self.assertRedirects(self.client.post(delete_url), reverse("desk"))
        self.assertEqual(self.client.get(reverse("report", args=[report.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("observation_photo", args=[observation.pk])).status_code, 404)
