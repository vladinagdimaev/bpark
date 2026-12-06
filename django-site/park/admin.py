from django.contrib import admin

from .forms import GateImageForm, MunicipalImageForm
from .models import Gate, MunicipalImage


@admin.register(MunicipalImage)
class MunicipalImageAdmin(admin.ModelAdmin):
    form = MunicipalImageForm
    list_display = ("area", "caption")


@admin.register(Gate)
class GateAdmin(admin.ModelAdmin):
    form = GateImageForm
    fields = ("id", "upload", "image_alt")
    readonly_fields = ("id",)
    list_display = ("id", "image_alt")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
