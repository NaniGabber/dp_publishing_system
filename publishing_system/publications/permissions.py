from django.contrib.auth.models import AnonymousUser, User
from django.db.models import Q
from django.db.models.query import QuerySet
from typing import cast

from .models import (
    EditorialMembership,
    Journal,
    JournalSection,
    ReviewAssignment,
    Submission,
)


UserLike = User | AnonymousUser


def has_editorial_role(
    user: UserLike,
    journal: Journal,
    roles: tuple[tuple[str, str], ...],
    section: JournalSection | None = None,
) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True

    memberships = EditorialMembership.objects.filter(
        user=user,
        journal=journal,
        is_active=True,
        role__in=roles,
    )
    if section is None:
        memberships = memberships.filter(section__isnull=True)
    else:
        # Journal-wide editors can manage submissions in any section.
        memberships = memberships.filter(Q(section__isnull=True) | Q(section=section))
    return bool(memberships.exists())


def can_manage_submission(user: UserLike, submission: Submission) -> bool:
    return has_editorial_role(
        user,
        submission.journal,
        (
            EditorialMembership.Role.ASSOCIATE_EDITOR,
            EditorialMembership.Role.EDITOR_IN_CHIEF,
        ),
        submission.section,
    )


def can_manage_issue(user: UserLike, journal: Journal) -> bool:
    return has_editorial_role(
        user,
        journal,
        (
            EditorialMembership.Role.EDITOR_IN_CHIEF,
            EditorialMembership.Role.MANAGING_EDITOR,
        ),
    )


def can_manage_intake(user: UserLike, journal: Journal) -> bool:
    return has_editorial_role(
        user,
        journal,
        (
            EditorialMembership.Role.EDITOR_IN_CHIEF,
            EditorialMembership.Role.MANAGING_EDITOR,
        ),
    )


def can_publish_issue(user: UserLike, journal: Journal) -> bool:
    return has_editorial_role(
        user,
        journal,
        (EditorialMembership.Role.EDITOR_IN_CHIEF,),
    )


def can_view_confidential_review(user: UserLike, submission: Submission) -> bool:
    return has_editorial_role(
        user,
        submission.journal,
        (
            EditorialMembership.Role.ASSOCIATE_EDITOR,
            EditorialMembership.Role.EDITOR_IN_CHIEF,
        ),
        submission.section,
    )


def accessible_submissions(user: UserLike) -> QuerySet[Submission]:
    if not getattr(user, "is_authenticated", False):
        return cast(QuerySet[Submission], Submission.objects.none())
    if getattr(user, "is_superuser", False):
        return cast(QuerySet[Submission], Submission.objects.all())

    visible = Q(submitted_by=user) | Q(authors__user=user)
    visible |= Q(
        revisions__review_assignments__reviewer=user,
        revisions__review_assignments__status__in=(
            ReviewAssignment.Status.ACCEPTED,
            ReviewAssignment.Status.COMPLETED,
        ),
    )
    visible |= Q(
        target_issue__volume__journal__editorial_memberships__user=user,
        target_issue__volume__journal__editorial_memberships__is_active=True,
        target_issue__volume__journal__editorial_memberships__role__in=(
            EditorialMembership.Role.EDITOR_IN_CHIEF,
            EditorialMembership.Role.MANAGING_EDITOR,
        ),
        target_issue__volume__journal__editorial_memberships__section__isnull=True,
    )
    visible |= Q(
        section__editorial_memberships__user=user,
        section__editorial_memberships__is_active=True,
        section__editorial_memberships__role=EditorialMembership.Role.ASSOCIATE_EDITOR,
    )
    return cast(QuerySet[Submission], Submission.objects.filter(visible).distinct())


def editorial_submissions(user: UserLike) -> QuerySet[Submission]:
    if not getattr(user, "is_authenticated", False):
        return cast(QuerySet[Submission], Submission.objects.none())
    if getattr(user, "is_superuser", False):
        return cast(QuerySet[Submission], Submission.objects.all())

    editorial_scope = Q(
        target_issue__volume__journal__editorial_memberships__user=user,
        target_issue__volume__journal__editorial_memberships__is_active=True,
        target_issue__volume__journal__editorial_memberships__role__in=(
            EditorialMembership.Role.EDITOR_IN_CHIEF,
            EditorialMembership.Role.MANAGING_EDITOR,
        ),
        target_issue__volume__journal__editorial_memberships__section__isnull=True,
    ) | Q(
        section__editorial_memberships__user=user,
        section__editorial_memberships__is_active=True,
        section__editorial_memberships__role=EditorialMembership.Role.ASSOCIATE_EDITOR,
    )
    return cast(
        QuerySet[Submission],
        Submission.objects.filter(editorial_scope).distinct(),
    )


def can_view_submission(user: UserLike, submission: Submission) -> bool:
    return bool(accessible_submissions(user).filter(pk=submission.pk).exists())


def can_view_publication(user: UserLike, submission: Submission) -> bool:
    if submission.issue_placements.filter(
        removed_at__isnull=True,
        issue__status="PUBLISHED",
    ).exists():
        return True
    return can_view_submission(user, submission)
