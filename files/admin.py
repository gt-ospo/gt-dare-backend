from django import forms
from django.contrib import admin, messages

from core.services.document_embedding_profiles import GRANITE
from core.services.index_health import check_index_health

from .models import File, FileShare, Tag, VectorIndexAttempt

HEALTH_MESSAGE_LEVELS = {
    "verified": messages.SUCCESS,
    "processing": messages.WARNING,
    "not_indexed": messages.WARNING,
    "unverifiable": messages.WARNING,
}


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ("label", "user")
    search_fields = ("label", "user__email")
    list_filter = ("user",)


class FileAdminForm(forms.ModelForm):
    class Meta:
        model = File
        fields = "__all__"

    def clean(self):
        cleaned_data = super().clean()
        user = cleaned_data.get("user")
        if user is not None and not self.instance._state.adding:
            db = self.instance._state.db or "default"
            original = (
                File._base_manager.using(db)
                .filter(pk=self.instance.pk)
                .values_list("user_id", "embedding_model")
                .first()
            )
            if original is not None and original[0] != user.pk:
                has_personal_history = (
                    VectorIndexAttempt.objects.using(db)
                    .filter(file_id=self.instance.pk)
                    .exclude(embedding_model=GRANITE)
                    .exists()
                )
                target_model = cleaned_data.get("embedding_model", self.instance.embedding_model)
                if (original[1] != GRANITE or target_model != GRANITE
                        or has_personal_history):
                    self.add_error("user",
                        "This file uses a non-Granite embedding model or has "
                        "non-Granite embedding history. Its owner cannot be "
                        "changed here; contact "
                        "support for assistance."
                    )
        return cleaned_data


@admin.register(File)
class FileAdmin(admin.ModelAdmin):
    form = FileAdminForm
    list_display = (
        "name",
        "user",
        "file_type",
        "status",
        "processing_stage",
        "parser_name",
        "parser_fallback_details",
        "size",
        "syftbox_etag",
        "display_tags",
        "storage_backend",
        "source_file",
        "created_at",
        "vector_db_source",
    )
    search_fields = ("name", "user__email", "file_type", "syftbox_etag")
    list_filter = (
        "file_type",
        "status",
        "processing_stage",
        "parser_name",
        "created_at",
        "vector_db_source",
        "storage_backend",
    )
    ordering = ("-created_at",)
    raw_id_fields = ("source_file",)
    readonly_fields = ("parser_fallback_details",)
    actions = ("check_index_health",)

    @admin.action(description="Check search index health now")
    def check_index_health(self, request, queryset):
        for file in queryset:
            health = check_index_health(file)
            detail = (
                f"{health.present}/{health.expected}"
                if health.expected is not None
                else f"{health.present} present"
            )
            self.message_user(
                request,
                f"{file.name} (#{file.pk}): {health.state} — {detail}"
                + (f" — {health.error}" if health.error else ""),
                level=HEALTH_MESSAGE_LEVELS.get(health.state, messages.ERROR),
            )

    @admin.display(description="Parser fallback")
    def parser_fallback_details(self, obj):
        fallback = (obj.document_model or {}).get("parser_fallback") or {}
        source = fallback.get("from")
        if not source:
            return "—"
        reason = fallback.get("reason") or "Unknown parser failure"
        return f"{source} → {obj.parser_name or 'unknown'}: {reason}"

    def display_tags(self, obj):
        """Helper method to display tags as a comma-separated string"""
        return ", ".join([tag.label for tag in obj.tags.all()])

    display_tags.short_description = "Tags"


@admin.register(FileShare)
class FileShareAdmin(admin.ModelAdmin):
    list_display = ("file", "shared_by", "shared_with", "created_at")
    search_fields = ("file__name", "shared_by__email", "shared_with__email")
    list_filter = ("created_at",)
    raw_id_fields = ("file", "shared_by", "shared_with")


@admin.register(VectorIndexAttempt)
class VectorIndexAttemptAdmin(admin.ModelAdmin):
    list_display = (
        "file_id",
        "generation",
        "owner_id",
        "status",
        "expected_count",
        "generated_count",
        "acknowledged_count",
        "verified_count",
        "verified_at",
        "created_at",
        "finished_at",
    )
    list_filter = ("status", "backend", "created_at", "finished_at")
    search_fields = ("generation", "file__name")
    readonly_fields = tuple(field.name for field in VectorIndexAttempt._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
