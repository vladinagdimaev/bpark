from django.conf import settings
from django.db import models
from django.utils import timezone

AREAS = [
    "מתקני הכושר", "בין צמרות", "משחק לפעוטות", "מצללת מטפסים", "רחבת נורדאו",
    "המעיין הפועם", "אזור נדנדות", "דק הפרלמנט", "שביל נגיש",
    "פרגולות הזית והחורשה", "חצר כלבים",
]
AREA_CHOICES = list(enumerate(AREAS, 1))
GATE_CHOICES = [
    (1, "שער ירושלים"),
    (2, "שער נורדאו/ארלוזורוב"),
    (3, "שער פבזנר (רחבת התיאטרון)"),
    (4, "שער יהושוע"),
]
GATE_COMPONENTS = (
    ("sidewalk", "מדרכה", "נגישות", "בדקו את המדרכה ואת דרך הגישה לשער."),
    ("stairs", "מדרגות", "נגישות", "בדקו את השפעת המדרגות על הכניסה ואם יש דרך נגישה חלופית."),
    ("bollards", "מחסומי תנועה", "נגישות", "בדקו אם עמודי החסימה מונעים כניסת כלי רכב ומאפשרים מעבר לאנשים עם מוגבלויות."),
    ("bins", "פחי אשפה", "סוג הפחים", "תארו את מיקום הפחים ואת השפעתם על דרך הגישה."),
)
GATE_COMPONENT_FIELDS = tuple(
    f"{key}_{suffix}"
    for key, *_ in GATE_COMPONENTS
    for suffix in ("presence", "feature", "description")
)


class Report(models.Model):
    class Type(models.TextChoices):
        AREAS = "areas", "דו״ח מעקב תקופתי"
        GATES = "gates", "דו״ח נגישות שערי הכניסה"

    class State(models.TextChoices):
        DRAFT = "draft", "טיוטה"
        REVIEW = "review", "ממתין לאישור"
        PUBLIC = "public", "פורסם"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    report_type = models.CharField(max_length=5, choices=Type, default=Type.AREAS, db_default=Type.AREAS)
    visited_on = models.DateField(default=timezone.localdate, verbose_name="תאריך סיור")
    reviewers = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="visits", verbose_name="סוקרים")
    summary = models.TextField(blank=True, verbose_name="סיכום")
    next_visit = models.DateField(null=True, blank=True, verbose_name="הסיור הבא")
    state = models.CharField(max_length=8, choices=State, default=State.DRAFT)
    draft_key = models.UUIDField(null=True, unique=True, editable=False)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-visited_on", "-pk"]
        permissions = [("publish_report", "Can review and publish another user's report")]

    def __str__(self):
        return str(self.visited_on)

    @property
    def is_gate_report(self):
        return self.report_type == self.Type.GATES


class Observation(models.Model):
    class Status(models.TextChoices):
        TODO = "todo", "טרם החל"
        ACTIVE = "active", "בתהליך"
        DONE = "done", "הושלם"
        UNKNOWN = "unknown", "לא נבדק"

    class Answer(models.TextChoices):
        YES = "yes", "קיים"
        NO = "no", "לא קיים"
        UNKNOWN = "unknown", "לא נבדק"

    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="observations")
    area = models.PositiveSmallIntegerField(choices=AREA_CHOICES, verbose_name="אזור")
    status = models.CharField(max_length=7, choices=Status, default=Status.UNKNOWN, verbose_name="סטטוס")
    details = models.TextField(blank=True, verbose_name="מצב עבודות")
    follow_up = models.TextField(blank=True, verbose_name="נקודות למעקב")
    clear_path = models.CharField(max_length=7, choices=Answer, default=Answer.UNKNOWN, verbose_name="מעבר פנוי")
    continuous_access = models.CharField(max_length=7, choices=Answer, default=Answer.UNKNOWN, verbose_name="גישה רציפה")
    photo = models.BinaryField(blank=True, default=bytes)
    caption = models.CharField(max_length=240, blank=True, verbose_name="תיאור התמונה")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["report", "area"], name="one_observation_per_area")]


class MunicipalImage(models.Model):
    area = models.PositiveSmallIntegerField(unique=True, choices=[(0, "הדמיה כללית"), *AREA_CHOICES])
    image = models.BinaryField()
    caption = models.CharField(max_length=240, blank=True)


class Gate(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, choices=GATE_CHOICES, verbose_name="שער")
    image = models.BinaryField(blank=True, default=bytes)
    image_alt = models.CharField(max_length=240, blank=True, verbose_name="תיאור חלופי לתמונת הזיהוי")

    class Meta:
        ordering = ["pk"]
        verbose_name = "שער כניסה"
        verbose_name_plural = "שערי הכניסה"

    def __str__(self):
        return self.get_id_display()


class GateObservation(models.Model):
    class Presence(models.TextChoices):
        YES = "yes", "יש"
        NO = "no", "אין"

    class Access(models.TextChoices):
        ACCESSIBLE = "accessible", "נגיש"
        INACCESSIBLE = "inaccessible", "לא נגיש"

    class BinType(models.TextChoices):
        UNDERGROUND = "underground", "מוטמן"
        ABOVEGROUND = "aboveground", "עילי"

    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="gate_observations")
    gate = models.ForeignKey(Gate, on_delete=models.PROTECT, verbose_name="שער")
    sidewalk_presence = models.CharField(max_length=3, choices=Presence, blank=True)
    sidewalk_feature = models.CharField(max_length=12, choices=Access, blank=True)
    sidewalk_description = models.CharField(max_length=240, blank=True)
    stairs_presence = models.CharField(max_length=3, choices=Presence, blank=True)
    stairs_feature = models.CharField(max_length=12, choices=Access, blank=True)
    stairs_description = models.CharField(max_length=240, blank=True)
    bollards_presence = models.CharField(max_length=3, choices=Presence, blank=True)
    bollards_feature = models.CharField(max_length=12, choices=Access, blank=True)
    bollards_description = models.CharField(max_length=240, blank=True)
    bins_presence = models.CharField(max_length=3, choices=Presence, blank=True)
    bins_feature = models.CharField(max_length=12, choices=BinType, blank=True)
    bins_description = models.CharField(max_length=240, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["report", "gate"], name="one_observation_per_gate")]

    @property
    def components(self):
        return [
            {
                "label": label,
                "presence": getattr(self, f"get_{key}_presence_display")(),
                "has_feature": getattr(self, f"{key}_presence") != self.Presence.NO,
                "feature_label": feature_label,
                "feature": getattr(self, f"get_{key}_feature_display")(),
                "description": getattr(self, f"{key}_description"),
            }
            for key, label, feature_label, _ in GATE_COMPONENTS
        ]


class GateFieldPhoto(models.Model):
    observation = models.ForeignKey(GateObservation, on_delete=models.CASCADE, related_name="photos")
    image = models.BinaryField()
    digest = models.CharField(max_length=64, editable=False)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["observation", "digest"], name="one_copy_per_gate_photo"),
        ]
