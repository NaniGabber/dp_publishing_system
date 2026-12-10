from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.core.files.uploadedfile import UploadedFile
from django.db import models
from django.db.models import F, Q, Sum
from django.db.models.functions import Lower
from django.utils import timezone

from .storage import PrivateSubmissionStorage


MAX_SUBMISSION_SIZE_BYTES = 20 * 1024 * 1024
ALLOWED_SUBMISSION_EXTENSIONS = ("docx", "pdf", "zip")


class Journal(models.Model):
    name = models.CharField(max_length=200)
    acronym = models.CharField(max_length=30, unique=True)
    description = models.TextField(blank=True)
    issn = models.CharField(max_length=20, blank=True)
    contact_email = models.EmailField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.name


class JournalSection(models.Model):
    journal = models.ForeignKey(
        Journal,
        on_delete=models.PROTECT,
        related_name="sections",
    )
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=160)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("journal", "slug"),
                name="unique_journal_section_slug",
            ),
        ]
        ordering = ("name",)

    def __str__(self) -> str:
        return f"{self.journal.acronym}: {self.name}"


class EditorialMembership(models.Model):
    class Role(models.TextChoices):
        ASSOCIATE_EDITOR = "ASSOCIATE_EDITOR", "Associate Editor"
        EDITOR_IN_CHIEF = "EDITOR_IN_CHIEF", "Editor-in-Chief"
        MANAGING_EDITOR = "MANAGING_EDITOR", "Managing Editor"

    journal = models.ForeignKey(
        Journal,
        on_delete=models.PROTECT,
        related_name="editorial_memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="editorial_memberships",
    )
    section = models.ForeignKey(
        JournalSection,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="editorial_memberships",
    )
    role = models.CharField(max_length=24, choices=Role.choices)
    is_active = models.BooleanField(default=True)
    assigned_at = models.DateTimeField(auto_now_add=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="editorial_memberships_granted",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("journal", "user", "role"),
                condition=Q(section__isnull=True),
                name="unique_journal_editorial_role",
            ),
            models.UniqueConstraint(
                fields=("journal", "section", "user", "role"),
                condition=Q(section__isnull=False),
                name="unique_section_editorial_role",
            ),
            models.UniqueConstraint(
                fields=("journal",),
                condition=Q(role="EDITOR_IN_CHIEF", is_active=True),
                name="one_active_editor_in_chief_per_journal",
            ),
            models.CheckConstraint(
                condition=(
                    Q(role="ASSOCIATE_EDITOR", section__isnull=False)
                    | Q(
                        role__in=("EDITOR_IN_CHIEF", "MANAGING_EDITOR"),
                        section__isnull=True,
                    )
                ),
                name="editorial_role_section_scope",
            ),
        ]
        indexes = [
            models.Index(
                fields=("journal", "role", "is_active"),
                name="editorial_role_scope_idx",
            ),
            models.Index(
                fields=("user", "is_active"),
                name="editorial_user_active_idx",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.section and self.section.journal_id != self.journal_id:
            raise ValidationError(
                {"section": "The section must belong to the selected journal."}
            )

    def __str__(self) -> str:
        scope = self.section.name if self.section else self.journal.acronym
        return f"{self.user} — {self.get_role_display()} ({scope})"


class Volume(models.Model):
    journal = models.ForeignKey(
        Journal,
        on_delete=models.PROTECT,
        related_name="volumes",
    )
    number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    year = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("journal", "number"),
                name="unique_journal_volume_number",
            ),
            models.UniqueConstraint(
                fields=("journal", "year"),
                name="unique_journal_volume_year",
            ),
        ]
        ordering = ("-year", "number")

    def __str__(self) -> str:
        return f"{self.journal.acronym} Volume {self.number} ({self.year})"


class Issue(models.Model):
    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        ACCEPTING = "ACCEPTING", "Accepting submissions"
        CLOSED = "CLOSED", "Submissions closed"
        PUBLISHED = "PUBLISHED", "Published"
        ARCHIVED = "ARCHIVED", "Archived"

    volume = models.ForeignKey(
        Volume,
        on_delete=models.PROTECT,
        related_name="issues",
    )
    number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PLANNED,
    )
    submission_opens_at = models.DateTimeField(null=True, blank=True)
    submission_deadline = models.DateTimeField(null=True, blank=True)
    acceptance_notification_at = models.DateTimeField(null=True, blank=True)
    publication_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    cover = models.ImageField(upload_to="issue-covers/", blank=True)
    call_for_papers_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("volume", "number"),
                name="unique_volume_issue_number",
            ),
            models.CheckConstraint(
                condition=(
                    Q(submission_opens_at__isnull=True)
                    | Q(submission_deadline__isnull=True)
                    | Q(submission_deadline__gte=F("submission_opens_at"))
                ),
                name="issue_deadline_after_open",
            ),
        ]
        indexes = [
            models.Index(
                fields=("status", "publication_at"), name="issue_publication_idx"
            ),
        ]
        ordering = ("-volume__year", "number")

    @property
    def journal(self) -> Journal:
        return self.volume.journal

    def __str__(self) -> str:
        return f"Volume {self.volume.number}, Issue {self.number}"


class Submission(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        INITIAL_CHECK = "INITIAL_CHECK", "Initial check"
        UNDER_REVIEW = "UNDER_REVIEW", "Under review"
        REVISION_REQUESTED = "REVISION_REQUESTED", "Revision requested"
        ACCEPTED = "ACCEPTED", "Accepted"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"
        IN_PRODUCTION = "IN_PRODUCTION", "In production"
        PUBLISHED = "PUBLISHED", "Published"

    target_issue = models.ForeignKey(
        Issue,
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    section = models.ForeignKey(
        JournalSection,
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_manuscripts",
    )
    title = models.CharField(max_length=300)
    abstract = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("target_issue", "status"), name="submission_issue_status_idx"
            ),
            models.Index(
                fields=("section", "status"), name="submission_section_status_idx"
            ),
            models.Index(
                fields=("status", "submitted_at"), name="submission_status_date_idx"
            ),
        ]
        ordering = ("-submitted_at", "-created_at")

    @property
    def journal(self) -> Journal:
        return self.target_issue.volume.journal

    def clean(self) -> None:
        super().clean()
        if (
            self.section_id
            and self.target_issue_id
            and self.section.journal_id != self.target_issue.volume.journal_id
        ):
            raise ValidationError(
                {"section": "The section must belong to the submission journal."}
            )

    def __str__(self) -> str:
        return self.title


class SubmissionAuthor(models.Model):
    submission = models.ForeignKey(
        Submission,
        on_delete=models.CASCADE,
        related_name="authors",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submission_authorships",
    )
    full_name = models.CharField(max_length=200)
    email = models.EmailField(blank=True)
    affiliation = models.CharField(max_length=250, blank=True)
    author_order = models.PositiveSmallIntegerField()
    is_corresponding = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("submission", "author_order"),
                name="unique_submission_author_order",
            ),
            models.UniqueConstraint(
                fields=("submission", "user"),
                condition=Q(user__isnull=False),
                name="unique_submission_author_user",
            ),
        ]
        ordering = ("author_order",)

    def __str__(self) -> str:
        return f"{self.author_order}. {self.full_name}"


class SubmissionKeyword(models.Model):
    submission = models.ForeignKey(
        Submission,
        on_delete=models.CASCADE,
        related_name="keywords",
    )
    value = models.CharField(max_length=80)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("submission", "value"),
                name="unique_submission_keyword",
            ),
        ]
        ordering = ("value",)

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.value = self.value.strip().casefold()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.value


class SubmissionRevision(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        ACCEPTED = "ACCEPTED", "Accepted"

    submission = models.ForeignKey(
        Submission,
        on_delete=models.PROTECT,
        related_name="revisions",
    )
    revision_number = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1)]
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_revisions",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    response_to_reviewers = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("submission", "revision_number"),
                name="unique_submission_revision_number",
            ),
        ]
        ordering = ("revision_number",)

    def __str__(self) -> str:
        return f"{self.submission_id} revision {self.revision_number}"


def validate_submission_file_size(uploaded_file: UploadedFile[Any]) -> None:
    if uploaded_file.size is None or uploaded_file.size > MAX_SUBMISSION_SIZE_BYTES:
        raise ValidationError("A file cannot exceed the 20 MB submission limit.")


def submission_file_path(instance: Any, filename: str) -> str:
    extension = Path(filename).suffix.lower()
    return (
        f"submissions/{instance.revision.submission_id}/"
        f"revision-{instance.revision.revision_number}/"
        f"{instance.kind.lower()}-{uuid4().hex}{extension}"
    )


class SubmissionFile(models.Model):
    class Kind(models.TextChoices):
        MANUSCRIPT = "MANUSCRIPT", "Manuscript"
        LATEX_PACKAGE = "LATEX_PACKAGE", "LaTeX package"
        SUPPLEMENTARY = "SUPPLEMENTARY", "Supplementary file"
        RESPONSE = "RESPONSE", "Response to reviewers"

    revision = models.ForeignKey(
        SubmissionRevision,
        on_delete=models.CASCADE,
        related_name="files",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="uploaded_submission_files",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    file = models.FileField(
        upload_to=submission_file_path,
        storage=PrivateSubmissionStorage(),
        validators=[
            FileExtensionValidator(allowed_extensions=ALLOWED_SUBMISSION_EXTENSIONS),
            validate_submission_file_size,
        ],
    )
    original_filename = models.CharField(max_length=255)
    size_bytes = models.PositiveBigIntegerField(editable=False)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    checksum_sha256 = models.CharField(max_length=64, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("revision", "kind"), name="submission_file_revision_idx"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if not self.file or not self.revision_id:
            return
        existing_size = (
            SubmissionFile.objects.filter(
                revision__submission_id=self.revision.submission_id
            )
            .exclude(pk=self.pk)
            .aggregate(total=Sum("size_bytes"))["total"]
            or 0
        )
        if existing_size + self.file.size > MAX_SUBMISSION_SIZE_BYTES:
            raise ValidationError(
                {"file": "The total submission file size cannot exceed 20 MB."}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self.file:
            self.size_bytes = self.file.size
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.original_filename


class ReviewAssignment(models.Model):
    class Status(models.TextChoices):
        INVITED = "INVITED", "Invitation sent"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    revision = models.ForeignKey(
        SubmissionRevision,
        on_delete=models.PROTECT,
        related_name="review_assignments",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="review_assignments",
    )
    reviewer_email = models.EmailField()
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reviewer_assignments_created",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.INVITED,
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    due_at = models.DateTimeField()
    invitation_expires_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("revision", "reviewer"),
                condition=Q(
                    reviewer__isnull=False,
                    status__in=("INVITED", "ACCEPTED"),
                ),
                name="unique_active_reviewer_assignment",
            ),
            models.UniqueConstraint(
                Lower("reviewer_email"),
                "revision",
                condition=Q(status__in=("INVITED", "ACCEPTED")),
                name="unique_active_reviewer_email_assignment",
            ),
        ]
        indexes = [
            models.Index(fields=("status", "due_at"), name="review_due_status_idx"),
        ]

    def clean(self) -> None:
        super().clean()
        reviewer = self.reviewer
        if reviewer and reviewer.email:
            if reviewer.email.casefold() != self.reviewer_email.casefold():
                raise ValidationError(
                    {"reviewer_email": "The email must match the assigned account."}
                )
        if self.due_at and self.assigned_at and self.due_at < self.assigned_at:
            raise ValidationError({"due_at": "The due date cannot precede assignment."})

    def __str__(self) -> str:
        return f"Review of {self.revision.submission.title} for {self.reviewer_email}"


class Review(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"

    class Recommendation(models.TextChoices):
        ACCEPT = "ACCEPT", "Accept"
        MINOR_REVISION = "MINOR_REVISION", "Minor revision"
        MAJOR_REVISION = "MAJOR_REVISION", "Major revision"
        REJECT = "REJECT", "Reject"

    assignment = models.OneToOneField(
        ReviewAssignment,
        on_delete=models.PROTECT,
        related_name="review",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    recommendation = models.CharField(
        max_length=20,
        choices=Recommendation.choices,
        blank=True,
    )
    overall_score = models.PositiveSmallIntegerField(null=True, blank=True)
    comments_to_authors = models.TextField(blank=True)
    confidential_comments = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"Review for assignment {self.assignment_id}"


class ReviewCriterion(models.Model):
    journal = models.ForeignKey(
        Journal,
        on_delete=models.PROTECT,
        related_name="review_criteria",
    )
    code = models.SlugField(max_length=80)
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    max_score = models.PositiveSmallIntegerField(default=5)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_required = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("journal", "code"),
                name="unique_journal_review_criterion",
            ),
        ]
        ordering = ("sort_order", "name")

    def __str__(self) -> str:
        return self.name


class ReviewScore(models.Model):
    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="scores",
    )
    criterion = models.ForeignKey(
        ReviewCriterion,
        on_delete=models.PROTECT,
        related_name="scores",
    )
    score = models.PositiveSmallIntegerField()
    comment = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("review", "criterion"),
                name="unique_review_criterion_score",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if (
            self.review_id
            and self.criterion_id
            and self.review.assignment.revision.submission.journal.id
            != self.criterion.journal_id
        ):
            raise ValidationError(
                {"criterion": "The criterion must belong to the submission journal."}
            )
        if self.criterion_id and self.score > self.criterion.max_score:
            raise ValidationError(
                {"score": "The score cannot exceed the criterion maximum."}
            )


class ConflictOfInterest(models.Model):
    class Type(models.TextChoices):
        COAUTHORSHIP = "COAUTHORSHIP", "Prior co-authorship"
        AFFILIATION = "AFFILIATION", "Shared affiliation"
        COLLABORATION = "COLLABORATION", "Prior collaboration"
        PERSONAL = "PERSONAL", "Personal conflict"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        RESOLVED = "RESOLVED", "Resolved"

    submission = models.ForeignKey(
        Submission,
        on_delete=models.PROTECT,
        related_name="conflicts_of_interest",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submission_conflicts",
    )
    conflict_type = models.CharField(max_length=16, choices=Type.choices)
    description = models.TextField(blank=True)
    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conflicts_reported",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("submission", "user", "conflict_type"),
                name="unique_submission_user_conflict",
            ),
        ]
        indexes = [
            models.Index(
                fields=("submission", "user", "status"),
                name="submission_conflict_active_idx",
            ),
        ]


class EditorialDecision(models.Model):
    class Outcome(models.TextChoices):
        ACCEPT = "ACCEPT", "Accept"
        MINOR_REVISION = "MINOR_REVISION", "Minor revision"
        MAJOR_REVISION = "MAJOR_REVISION", "Major revision"
        REJECT = "REJECT", "Reject"

    revision = models.ForeignKey(
        SubmissionRevision,
        on_delete=models.PROTECT,
        related_name="editorial_decisions",
    )
    decision_number = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1)]
    )
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="editorial_decisions",
    )
    comment = models.TextField(blank=True)
    supersedes = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="superseded_by",
    )
    decided_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("revision", "decision_number"),
                name="unique_revision_decision_number",
            ),
        ]
        ordering = ("revision", "decision_number")

    def clean(self) -> None:
        super().clean()
        supersedes = self.supersedes
        if supersedes and supersedes.revision_id != self.revision_id:
            raise ValidationError(
                {
                    "supersedes": "A decision can only supersede one for the same revision."
                }
            )

    def __str__(self) -> str:
        return f"{self.get_outcome_display()} — {self.revision.submission.title}"


class IssueArticle(models.Model):
    issue = models.ForeignKey(
        Issue,
        on_delete=models.PROTECT,
        related_name="contents",
    )
    submission = models.ForeignKey(
        Submission,
        on_delete=models.PROTECT,
        related_name="issue_placements",
    )
    sort_order = models.PositiveSmallIntegerField()
    placed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="issue_articles_placed",
    )
    placed_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issue_articles_removed",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("submission",),
                condition=Q(removed_at__isnull=True),
                name="unique_current_issue_per_submission",
            ),
            models.UniqueConstraint(
                fields=("issue", "sort_order"),
                condition=Q(removed_at__isnull=True),
                name="unique_current_issue_contents_order",
            ),
        ]
        ordering = ("sort_order",)

    def clean(self) -> None:
        super().clean()
        if self.issue_id and self.issue.status == str(Issue.Status.PUBLISHED):
            raise ValidationError({"issue": "Published issues cannot be changed."})
        if self.pk:
            original_issue_id = (
                IssueArticle.objects.filter(pk=self.pk)
                .values_list("issue_id", flat=True)
                .first()
            )
            if original_issue_id and original_issue_id != self.issue_id:
                original_issue = Issue.objects.get(pk=original_issue_id)
                if original_issue.status == Issue.Status.PUBLISHED:
                    raise ValidationError(
                        {"issue": "Articles cannot be moved out of a published issue."}
                    )
        if (
            self.issue_id
            and self.submission_id
            and self.issue.volume.journal_id != self.submission.journal.id
        ):
            raise ValidationError(
                {"issue": "The issue and submission must belong to the same journal."}
            )
        if self.submission_id and self.submission.status != str(
            Submission.Status.ACCEPTED
        ):
            raise ValidationError(
                {"submission": "Only accepted submissions can be added to an issue."}
            )


class OutboundEmail(models.Model):
    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    journal = models.ForeignKey(
        Journal,
        on_delete=models.PROTECT,
        related_name="outbound_emails",
    )
    submission = models.ForeignKey(
        Submission,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="outbound_emails",
    )
    recipient_email = models.EmailField()
    subject = models.CharField(max_length=255)
    body = models.TextField()
    template_name = models.CharField(max_length=120)
    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="outbound_emails_sent",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("journal", "created_at"), name="outbound_email_journal_idx"
            ),
        ]


class AuditEvent(models.Model):
    journal = models.ForeignKey(
        Journal,
        on_delete=models.PROTECT,
        related_name="audit_events",
    )
    submission = models.ForeignKey(
        Submission,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="journal_audit_events",
    )
    event_type = models.CharField(max_length=80)
    details = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("journal", "occurred_at"), name="audit_journal_time_idx"
            ),
            models.Index(
                fields=("submission", "occurred_at"), name="audit_submission_time_idx"
            ),
        ]
        ordering = ("-occurred_at",)


class RetentionPolicy(models.Model):
    class DataCategory(models.TextChoices):
        ACCOUNT = "ACCOUNT", "Account"
        DRAFT_SUBMISSION = "DRAFT_SUBMISSION", "Draft submission"
        REJECTED_SUBMISSION = "REJECTED_SUBMISSION", "Rejected submission"
        PUBLISHED_RECORD = "PUBLISHED_RECORD", "Published scholarly record"
        REVIEW = "REVIEW", "Review and decision"
        EMAIL_ARCHIVE = "EMAIL_ARCHIVE", "Email archive"
        AUDIT_EVENT = "AUDIT_EVENT", "Audit event"
        BACKUP = "BACKUP", "Backup"

    class StartEvent(models.TextChoices):
        LAST_ACTIVITY = "LAST_ACTIVITY", "Last account activity"
        SUBMISSION_REJECTED = "SUBMISSION_REJECTED", "Submission rejection"
        SUBMISSION_WITHDRAWN = "SUBMISSION_WITHDRAWN", "Submission withdrawal"
        SUBMISSION_PUBLISHED = "SUBMISSION_PUBLISHED", "Publication"
        REVIEW_COMPLETED = "REVIEW_COMPLETED", "Review completion"
        EMAIL_SENT = "EMAIL_SENT", "Email sent"
        EVENT_OCCURRED = "EVENT_OCCURRED", "Event occurrence"
        BACKUP_CREATED = "BACKUP_CREATED", "Backup creation"

    class ExpiryAction(models.TextChoices):
        DELETE = "DELETE", "Delete"
        ANONYMIZE = "ANONYMIZE", "Anonymize"
        ARCHIVE = "ARCHIVE", "Archive"

    data_category = models.CharField(
        max_length=24,
        choices=DataCategory.choices,
    )
    retention_days = models.PositiveIntegerField(null=True, blank=True)
    retention_start_event = models.CharField(
        max_length=24,
        choices=StartEvent.choices,
    )
    action_after_expiry = models.CharField(
        max_length=12,
        choices=ExpiryAction.choices,
    )
    legal_hold = models.BooleanField(default=False)
    is_active = models.BooleanField(default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="retention_policies_updated",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("data_category",),
                condition=Q(is_active=True),
                name="one_active_retention_policy_per_category",
            ),
            models.CheckConstraint(
                condition=Q(is_active=False) | Q(retention_days__gt=0),
                name="active_retention_policy_has_days",
            ),
        ]
        ordering = ("data_category", "-updated_at")

    def __str__(self) -> str:
        days = self.retention_days if self.retention_days is not None else "pending"
        return f"{self.get_data_category_display()}: {days} days"


class PrivacyRequest(models.Model):
    class RequestType(models.TextChoices):
        ACCESS = "ACCESS", "Data access"
        ERASURE = "ERASURE", "Erasure"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        IN_REVIEW = "IN_REVIEW", "In review"
        COMPLETED = "COMPLETED", "Completed"
        REJECTED = "REJECTED", "Rejected"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="privacy_requests",
    )
    request_type = models.CharField(
        max_length=16,
        choices=RequestType.choices,
        default=RequestType.ERASURE,
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.OPEN,
    )
    request_text = models.TextField(blank=True)
    response_note = models.TextField(blank=True)
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="privacy_requests_handled",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "request_type"),
                condition=Q(status__in=("OPEN", "IN_REVIEW")),
                name="one_open_privacy_request_per_user",
            ),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.get_request_type_display()} request from {self.user}"
