from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from .models import (
    AuditEvent,
    ConflictOfInterest,
    EditorialDecision,
    EditorialMembership,
    Issue,
    IssueArticle,
    Journal,
    JournalSection,
    OutboundEmail,
    PrivacyRequest,
    RetentionPolicy,
    Review,
    ReviewAssignment,
    ReviewCriterion,
    ReviewScore,
    Submission,
    SubmissionAuthor,
    SubmissionFile,
    SubmissionKeyword,
    SubmissionRevision,
    Volume,
)


class SuperuserOnlyAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    def has_module_permission(self, request: HttpRequest) -> bool:
        return request.user.is_superuser

    def has_view_permission(
        self,
        request: HttpRequest,
        obj: Any | None = None,
    ) -> bool:
        return request.user.is_superuser

    def has_add_permission(self, request: HttpRequest) -> bool:
        return request.user.is_superuser

    def has_change_permission(
        self,
        request: HttpRequest,
        obj: Any | None = None,
    ) -> bool:
        return request.user.is_superuser

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: Any | None = None,
    ) -> bool:
        return request.user.is_superuser


for model in (
    AuditEvent,
    ConflictOfInterest,
    EditorialDecision,
    EditorialMembership,
    Issue,
    IssueArticle,
    Journal,
    JournalSection,
    OutboundEmail,
    PrivacyRequest,
    RetentionPolicy,
    Review,
    ReviewAssignment,
    ReviewCriterion,
    ReviewScore,
    Submission,
    SubmissionAuthor,
    SubmissionFile,
    SubmissionKeyword,
    SubmissionRevision,
    Volume,
):
    admin.site.register(model, SuperuserOnlyAdmin)
