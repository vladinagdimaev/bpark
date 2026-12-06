from hashlib import sha256
from io import BytesIO

from django import forms
from django.contrib.auth import get_user_model
from PIL import Image, ImageOps

from .models import (
    AREAS, GATE_CHOICES, GATE_COMPONENT_FIELDS, GATE_COMPONENTS,
    Gate, GateFieldPhoto, GateObservation, MunicipalImage, Observation, Report,
)


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self):
        super().__init__(format="%Y-%m-%d")


class ReportForm(forms.ModelForm):
    class Meta:
        model = Report
        fields = ["visited_on", "reviewers", "summary", "next_visit"]
        widgets = {
            "visited_on": DateInput(), "next_visit": DateInput(),
            "reviewers": forms.CheckboxSelectMultiple(), "summary": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reviewers"].queryset = get_user_model().objects.filter(is_active=True)
        self.fields["reviewers"].label_from_instance = lambda user: user.get_full_name() or user.username

    def clean_reviewers(self):
        reviewers = self.cleaned_data["reviewers"]
        if not 1 <= len(reviewers) <= 2:
            raise forms.ValidationError("בחרו סוקר אחד או שניים.")
        return reviewers


def normalize_image(file):
    if file.size > 12 * 1024 * 1024:
        raise forms.ValidationError("התמונה גדולה מ־12 מגה־בייט.")
    try:
        with Image.open(file) as image:
            if image.width * image.height > 32_000_000:
                raise ValueError
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((1600, 1600))
            output = BytesIO()
            image.save(output, "JPEG", quality=78, optimize=True)
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise forms.ValidationError("לא ניתן לקרוא את התמונה.") from error
    return output.getvalue()


class SurveyPhotoForm(forms.ModelForm):
    camera = forms.FileField(label="צילום מהשטח", required=False, widget=forms.ClearableFileInput(
        attrs={"accept": "image/*", "capture": "environment"}
    ))
    upload = forms.FileField(label="בחירה מהגלריה", required=False, widget=forms.ClearableFileInput(
        attrs={"accept": "image/*"}
    ))


class ObservationForm(SurveyPhotoForm):
    class Meta:
        model = Observation
        widgets = {name: forms.Textarea(attrs={"rows": 2}) for name in ("details", "follow_up")}
        fields = ["area", "status", "details", "follow_up", "clear_path", "continuous_access", "camera", "upload", "caption"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["area"].widget.attrs["data-report-location"] = True
        if self.instance.pk:
            self.fields["area"].disabled = True

    def clean(self):
        data = super().clean()
        if data.get("camera") and data.get("upload"):
            raise forms.ValidationError("בחרו תמונה אחת.")
        file = data.get("camera") or data.get("upload")
        if file:
            self.instance.photo = normalize_image(file)
        return data


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class GalleryField(forms.FileField):
    def clean(self, data, initial=None):
        if not data:
            return []
        clean_file = super().clean
        return [clean_file(file, initial) for file in data]


class GateObservationForm(SurveyPhotoForm):
    upload = GalleryField(label="בחירת תמונות מהגלריה", required=False, widget=MultipleFileInput(
        attrs={"accept": "image/*"}
    ))
    remove_photos = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = GateObservation
        fields = ["gate", *GATE_COMPONENT_FIELDS, "camera", "upload", "remove_photos"]
        widgets = {
            f"{key}_description": forms.Textarea(attrs={"rows": 2})
            for key, *_ in GATE_COMPONENTS
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        gate = self.fields["gate"]
        gate.widget.attrs["data-report-location"] = True
        gate.disabled = bool(self.instance.pk)
        if self.instance.pk:
            self.fields["remove_photos"].choices = [
                (photo.pk, f"הסרת צילום שטח {number}")
                for number, photo in enumerate(self.instance.photos.all(), 1)
            ]
        for key, _, feature_label, _ in GATE_COMPONENTS:
            self.fields[f"{key}_presence"].label = "קיום"
            self.fields[f"{key}_feature"].label = feature_label
            self.fields[f"{key}_description"].label = "תיאור"

    @property
    def components(self):
        return [
            {
                "label": label,
                "instructions": instructions,
                "presence": self[f"{key}_presence"],
                "feature": self[f"{key}_feature"],
                "description": self[f"{key}_description"],
            }
            for key, label, _, instructions in GATE_COMPONENTS
        ]

    def clean(self):
        data = super().clean()
        for key, *_ in GATE_COMPONENTS:
            if data.get(f"{key}_presence") == GateObservation.Presence.NO:
                data[f"{key}_feature"] = ""
        self.images = []
        for field, files in (("camera", [data.get("camera")]), ("upload", data.get("upload", []))):
            try:
                self.images.extend(normalize_image(file) for file in files if file)
            except forms.ValidationError as error:
                self.add_error(field, error)
        return data

    def _save_m2m(self):
        super()._save_m2m()
        if self.cleaned_data["remove_photos"]:
            self.instance.photos.filter(pk__in=self.cleaned_data["remove_photos"]).delete()
        if self.images:
            GateFieldPhoto.objects.bulk_create([
                GateFieldPhoto(observation=self.instance, image=image, digest=sha256(image).hexdigest())
                for image in self.images
            ], ignore_conflicts=True)


class MunicipalImageForm(forms.ModelForm):
    upload = forms.FileField(label="קובץ תמונה", required=False)

    class Meta:
        model = MunicipalImage
        fields = ["area", "caption", "upload"]

    def clean_upload(self):
        file = self.cleaned_data["upload"]
        if file:
            self.instance.image = normalize_image(file)
        elif not self.instance.image:
            raise forms.ValidationError("בחרו תמונה.")
        return file


class GateImageForm(forms.ModelForm):
    upload = forms.FileField(label="תמונת זיהוי", required=False, widget=forms.ClearableFileInput(
        attrs={"accept": "image/*"}
    ))

    class Meta:
        model = Gate
        fields = ["upload", "image_alt"]

    def clean(self):
        data = super().clean()
        if data.get("upload"):
            try:
                self.instance.image = normalize_image(data["upload"])
            except forms.ValidationError as error:
                self.add_error("upload", error)
        if self.instance.image and not data.get("image_alt"):
            self.add_error("image_alt", "הזינו תיאור חלופי קצר לתמונת הזיהוי.")
        return data


ObservationFormSet = forms.inlineformset_factory(
    Report, Observation, form=ObservationForm, extra=0,
    max_num=len(AREAS), validate_max=True, can_delete=True,
)

GateObservationFormSet = forms.inlineformset_factory(
    Report, GateObservation, form=GateObservationForm, extra=0,
    max_num=len(GATE_CHOICES), validate_max=True, can_delete=True,
)
