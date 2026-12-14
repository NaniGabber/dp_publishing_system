from __future__ import annotations

import logging
import smtplib
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, cast

from django.contrib.auth.models import User
from django.core.files.uploadedfile import UploadedFile

from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .file_metadata import sanitize_submission_file
from .models import (
    MAX_SUBMISSION_SIZE_BYTES,
    AuditEvent,
    ConflictOfInterest,
    EditorialDecision,
    Issue,
    IssueArticle,
    Journal,
    OutboundEmail,
    PrivacyRequest,
    ReviewAssignment,
    SubmissionAuthor,
    Submission,
    SubmissionFile,
    SubmissionRevision,
)

logger = logging.getLogger(__name__)


def record_event(
    *,
    journal: Journal,
    actor: User | None,
    event_type: str,
    submission: Submission | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    return cast(
        AuditEvent,
        AuditEvent.objects.create(
            journal=journal,
            actor=actor,
            submission=submission,
            event_type=event_type,
            details=details or {},
        ),
    )


@transaction.atomic
def create_erasure_request(
    *, user: User, request_text: str = ""
) -> tuple[PrivacyRequest, bool]:
    user_model = user.__class__
    user_model.objects.select_for_update().get(pk=user.pk)
    existing = PrivacyRequest.objects.filter(
        user=user,
        request_type=PrivacyRequest.RequestType.ERASURE,
        status__in=(PrivacyRequest.Status.OPEN, PrivacyRequest.Status.IN_REVIEW),
    ).first()
    if existing:
        return existing, False
    return (
        PrivacyRequest.objects.create(
            user=user,
            request_type=PrivacyRequest.RequestType.ERASURE,
            request_text=request_text,
        ),
        True,
    )


@transaction.atomic
def update_intake_status(
    *, submission: Submission, changed_by: User, status: str
) -> Submission:
    allowed_statuses = (
        str(Submission.Status.INITIAL_CHECK),
        str(Submission.Status.UNDER_REVIEW),
    )
    if status not in allowed_statuses:
        raise ValidationError("This intake action is not available.")
    if submission.status not in (
        str(Submission.Status.SUBMITTED),
        str(Submission.Status.INITIAL_CHECK),
        str(Submission.Status.UNDER_REVIEW),
    ):
        raise ValidationError("This submission is no longer in the intake stage.")
    submission.status = status
    submission.save(update_fields=("status", "updated_at"))
    record_event(
        journal=submission.journal,
        actor=changed_by,
        event_type="submission.intake_status_changed",
        submission=submission,
        details={"status": status},
    )
    return submission


def send_journal_email(
    *,
    journal: Journal,
    recipient_email: str,
    subject: str,
    body: str,
    template_name: str,
    submission: Submission | None = None,
    sent_by: User | None = None,
) -> OutboundEmail:
    archived_email = cast(
        OutboundEmail,
        OutboundEmail.objects.create(
            journal=journal,
            submission=submission,
            recipient_email=recipient_email,
            subject=subject,
            body=body,
            template_name=template_name,
            sent_by=sent_by,
        ),
    )
    try:
        sent_count = send_mail(
            subject,
            body,
            None,
            [recipient_email],
            fail_silently=False,
        )
    except (OSError, smtplib.SMTPException):
        archived_email.status = str(OutboundEmail.Status.FAILED)
        archived_email.save(update_fields=("status",))
        logger.exception("Could not send journal email %s", archived_email.pk)
        raise

    if sent_count != 1:
        archived_email.status = str(OutboundEmail.Status.FAILED)
        archived_email.save(update_fields=("status",))
        raise RuntimeError("The email backend did not confirm delivery.")

    archived_email.status = str(OutboundEmail.Status.SENT)
    archived_email.sent_at = timezone.now()
    archived_email.save(update_fields=("status", "sent_at"))
    return archived_email


@transaction.atomic
def create_submission(*, user: User, cleaned_data: Mapping[str, Any]) -> Submission:
    issue = cleaned_data["issue"]
    section = cleaned_data["section"]
    submission = cast(
        Submission,
        Submission.objects.create(
            target_issue=issue,
            section=section,
            submitted_by=user,
            title=cleaned_data["title"],
            abstract=cleaned_data["abstract"],
            status=str(Submission.Status.SUBMITTED),
            submitted_at=timezone.now(),
        ),
    )
    author_name = (
        " ".join(part for part in (user.first_name, user.last_name) if part)
        or user.username
    )
    SubmissionAuthor.objects.create(
        submission=submission,
        user=user,
        full_name=author_name,
        email=user.email,
        author_order=1,
        is_corresponding=True,
    )
    for order, name in enumerate(cleaned_data["coauthor_names"], start=2):
        SubmissionAuthor.objects.create(
            submission=submission,
            full_name=name,
            author_order=order,
        )

    revision = SubmissionRevision.objects.create(
        submission=submission,
        revision_number=1,
        submitted_by=user,
        status=SubmissionRevision.Status.SUBMITTED,
        submitted_at=timezone.now(),
    )
    add_submission_file(
        revision_id=revision.pk,
        uploaded_by=user,
        kind=str(SubmissionFile.Kind.MANUSCRIPT),
        uploaded_file=cleaned_data["manuscript"],
    )
    keywords = sorted(
        {
            keyword.strip().casefold()
            for keyword in cleaned_data["keywords"].split(",")
            if keyword.strip()
        }
    )
    for keyword in keywords:
        submission.keywords.create(value=keyword)

    record_event(
        journal=issue.volume.journal,
        actor=user,
        event_type="submission.created",
        submission=submission,
    )
    return submission


@transaction.atomic
def submit_revision(
    *,
    submission: Submission,
    submitted_by: User,
    response_to_reviewers: str,
    manuscript: UploadedFile[Any],
) -> SubmissionRevision:
    if submission.status != str(Submission.Status.REVISION_REQUESTED):
        raise ValidationError("This submission is not waiting for a revision.")
    if not (
        submission.submitted_by_id == submitted_by.pk
        or submission.authors.filter(user=submitted_by).exists()
    ):
        raise ValidationError("Only a submission author can upload a revision.")

    latest = submission.revisions.order_by("-revision_number").first()
    revision = cast(
        SubmissionRevision,
        SubmissionRevision.objects.create(
            submission=submission,
            revision_number=(latest.revision_number + 1 if latest else 1),
            submitted_by=submitted_by,
            status=str(SubmissionRevision.Status.SUBMITTED),
            response_to_reviewers=response_to_reviewers,
            submitted_at=timezone.now(),
        ),
    )
    add_submission_file(
        revision_id=revision.pk,
        uploaded_by=submitted_by,
        kind=str(SubmissionFile.Kind.MANUSCRIPT),
        uploaded_file=manuscript,
    )
    submission.status = str(Submission.Status.SUBMITTED)
    submission.save(update_fields=("status", "updated_at"))
    record_event(
        journal=submission.journal,
        actor=submitted_by,
        event_type="submission.revision_submitted",
        submission=submission,
        details={"revision_number": revision.revision_number},
    )
    return revision


@transaction.atomic
def assign_reviewer(
    *,
    revision_id: int,
    assigned_by: User,
    due_at: datetime,
    reviewer_email: str,
    reviewer: User | None = None,
) -> ReviewAssignment:
    revision = SubmissionRevision.objects.select_related("submission").get(
        pk=revision_id
    )
    submission = Submission.objects.select_for_update().get(pk=revision.submission_id)
    normalized_email = reviewer_email.strip().casefold()

    authors = SubmissionAuthor.objects.filter(submission=submission)
    author_conflict = authors.filter(email__iexact=normalized_email).exists()
    if reviewer:
        if not reviewer.email:
            raise ValidationError(
                "A reviewer account must have an email address for invitations."
            )
        if authors.filter(user=reviewer).exists():
            author_conflict = True
        if ConflictOfInterest.objects.filter(
            submission=submission,
            user=reviewer,
            status=ConflictOfInterest.Status.ACTIVE,
        ).exists():
            raise ValidationError(
                "A reviewer with an active conflict of interest cannot be assigned."
            )
    if author_conflict:
        raise ValidationError("An author of the submission cannot review it.")

    assignment = ReviewAssignment(
        revision=revision,
        reviewer=reviewer,
        reviewer_email=normalized_email,
        assigned_by=assigned_by,
        due_at=due_at,
        invitation_expires_at=due_at,
    )
    assignment.full_clean()
    assignment.save()
    if submission.status in (
        str(Submission.Status.SUBMITTED),
        str(Submission.Status.INITIAL_CHECK),
        str(Submission.Status.REVISION_REQUESTED),
    ):
        submission.status = str(Submission.Status.UNDER_REVIEW)
        submission.save(update_fields=("status", "updated_at"))
        record_event(
            journal=submission.journal,
            actor=assigned_by,
            event_type="submission.status_changed",
            submission=submission,
            details={"status": submission.status},
        )
    record_event(
        journal=submission.journal,
        actor=assigned_by,
        event_type="reviewer.invited",
        submission=submission,
        details={"reviewer_email": normalized_email},
    )
    return assignment


@transaction.atomic
def add_submission_file(
    *,
    revision_id: int,
    uploaded_by: User,
    kind: str,
    uploaded_file: UploadedFile[Any],
) -> SubmissionFile:
    uploaded_size = uploaded_file.size
    if uploaded_size is None or uploaded_size > MAX_SUBMISSION_SIZE_BYTES:
        raise ValidationError("A file cannot exceed the 20 MB submission limit.")
    original_filename = uploaded_file.name
    if original_filename is None:
        raise ValidationError("The uploaded file must have a filename.")
    sanitized_file = sanitize_submission_file(uploaded_file)
    if sanitized_file.size > MAX_SUBMISSION_SIZE_BYTES:
        raise ValidationError("A file cannot exceed the 20 MB submission limit.")

    revision = SubmissionRevision.objects.select_related("submission").get(
        pk=revision_id
    )
    # Lock the submission so two uploads cannot both pass the combined size check.
    Submission.objects.select_for_update().get(pk=revision.submission_id)
    current_size = (
        SubmissionFile.objects.filter(
            revision__submission_id=revision.submission_id
        ).aggregate(total=Sum("size_bytes"))["total"]
        or 0
    )
    if current_size + sanitized_file.size > MAX_SUBMISSION_SIZE_BYTES:
        raise ValidationError("The total submission file size cannot exceed 20 MB.")

    submission_file = SubmissionFile(
        revision=revision,
        uploaded_by=uploaded_by,
        kind=kind,
        file=sanitized_file,
        original_filename=Path(original_filename).name,
        size_bytes=sanitized_file.size,
    )
    submission_file.full_clean()
    submission_file.save()
    record_event(
        journal=revision.submission.journal,
        actor=uploaded_by,
        event_type="submission_file.uploaded",
        submission=revision.submission,
        details={"kind": kind, "filename": submission_file.original_filename},
    )
    return submission_file


@transaction.atomic
def decide_submission(
    *,
    submission: Submission,
    decided_by: User,
    outcome: str,
    comment: str = "",
) -> EditorialDecision:
    if submission.status in (
        str(Submission.Status.PUBLISHED),
        str(Submission.Status.WITHDRAWN),
    ):
        raise ValidationError("Published or withdrawn submissions cannot be decided.")
    revision = submission.revisions.order_by("-revision_number").first()
    if revision is None:
        raise ValidationError("A submission needs a revision before a decision.")
    previous = revision.editorial_decisions.order_by("-decision_number").first()
    decision = cast(
        EditorialDecision,
        EditorialDecision.objects.create(
            revision=revision,
            decision_number=(previous.decision_number + 1 if previous else 1),
            outcome=outcome,
            decided_by=decided_by,
            comment=comment,
            supersedes=previous,
        ),
    )
    status_by_outcome = {
        str(EditorialDecision.Outcome.ACCEPT): str(Submission.Status.ACCEPTED),
        str(EditorialDecision.Outcome.MINOR_REVISION): str(
            Submission.Status.REVISION_REQUESTED
        ),
        str(EditorialDecision.Outcome.MAJOR_REVISION): str(
            Submission.Status.REVISION_REQUESTED
        ),
        str(EditorialDecision.Outcome.REJECT): str(Submission.Status.REJECTED),
    }
    submission.status = status_by_outcome[outcome]
    submission.save(update_fields=("status", "updated_at"))
    if outcome == str(EditorialDecision.Outcome.ACCEPT):
        revision.status = str(SubmissionRevision.Status.ACCEPTED)
        revision.save(update_fields=("status",))
    record_event(
        journal=submission.journal,
        actor=decided_by,
        event_type="editorial_decision.created",
        submission=submission,
        details={"outcome": outcome},
    )
    return decision


@transaction.atomic
def publish_issue(
    *,
    issue: Issue,
    published_by: User,
    publication_at: datetime | None = None,
) -> Issue:
    if issue.status in (str(Issue.Status.PUBLISHED), str(Issue.Status.ARCHIVED)):
        raise ValidationError("This issue has already been published or archived.")
    current_contents = IssueArticle.objects.filter(
        issue=issue,
        removed_at__isnull=True,
    ).count()
    if current_contents == 0:
        raise ValidationError("An issue must contain at least one article to publish.")
    if (
        IssueArticle.objects.filter(
            issue=issue,
            removed_at__isnull=True,
        )
        .exclude(submission__status=str(Submission.Status.ACCEPTED))
        .exists()
    ):
        raise ValidationError("Only accepted submissions can be published.")
    issue.status = str(Issue.Status.PUBLISHED)
    issue.published_at = timezone.now()
    issue.publication_at = publication_at or issue.published_at
    issue.save(update_fields=("status", "published_at", "publication_at", "updated_at"))
    Submission.objects.filter(
        issue_placements__issue=issue,
        issue_placements__removed_at__isnull=True,
    ).update(status=str(Submission.Status.PUBLISHED), updated_at=timezone.now())
    for submission in Submission.objects.filter(
        issue_placements__issue=issue,
        issue_placements__removed_at__isnull=True,
    ):
        record_event(
            journal=issue.volume.journal,
            actor=published_by,
            event_type="submission.published",
            submission=submission,
            details={"issue_id": issue.pk},
        )
    record_event(
        journal=issue.volume.journal,
        actor=published_by,
        event_type="issue.published",
        details={"issue_id": issue.pk},
    )
    return issue


@transaction.atomic
def move_submission_to_issue(
    *,
    submission_id: int,
    issue_id: int,
    moved_by: User,
    sort_order: int,
) -> IssueArticle:
    submission = Submission.objects.select_for_update().get(pk=submission_id)
    destination = Issue.objects.select_for_update().get(pk=issue_id)

    if destination.status == str(Issue.Status.PUBLISHED):
        raise ValidationError("Articles cannot be moved into a published issue.")
    if destination.volume.journal_id != submission.journal.id:
        raise ValidationError("The issue and submission must belong to one journal.")

    current_placement = cast(
        IssueArticle | None,
        IssueArticle.objects.select_for_update()
        .filter(submission=submission, removed_at__isnull=True)
        .first(),
    )
    if current_placement and current_placement.issue.status == str(
        Issue.Status.PUBLISHED
    ):
        raise ValidationError("Articles cannot be moved out of a published issue.")
    if current_placement and current_placement.issue_id == destination.pk:
        old_sort_order = current_placement.sort_order
        current_placement.sort_order = sort_order
        current_placement.full_clean()
        current_placement.save(update_fields=("sort_order",))
        if old_sort_order != sort_order:
            record_event(
                journal=submission.journal,
                actor=moved_by,
                event_type="issue_article.reordered",
                submission=submission,
                details={"issue_id": destination.pk, "sort_order": sort_order},
            )
        if submission.target_issue_id != destination.pk:
            submission.target_issue = destination
            submission.save(update_fields=("target_issue", "updated_at"))
        return current_placement

    if current_placement:
        # Keep the old issue placement as history instead of deleting it.
        current_placement.removed_at = timezone.now()
        current_placement.removed_by = moved_by
        current_placement.save(update_fields=("removed_at", "removed_by"))

    placement = IssueArticle(
        issue=destination,
        submission=submission,
        sort_order=sort_order,
        placed_by=moved_by,
    )
    placement.full_clean()
    placement.save()
    if submission.target_issue_id != destination.pk:
        submission.target_issue = destination
        submission.save(update_fields=("target_issue", "updated_at"))
    record_event(
        journal=submission.journal,
        actor=moved_by,
        event_type="issue_article.moved",
        submission=submission,
        details={"issue_id": destination.pk, "sort_order": sort_order},
    )
    return placement
