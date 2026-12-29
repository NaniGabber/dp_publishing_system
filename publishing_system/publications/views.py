import csv
import smtplib
from typing import Any

from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.db.models.query import QuerySet
from django.http import (
    FileResponse,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.http.response import HttpResponseBase
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_GET

from .forms import (
    EditorialDecisionForm,
    IntakeStatusForm,
    IssueForm,
    IssuePlacementForm,
    IssuePublicationForm,
    PrivacyRequestForm,
    RevisionForm,
    ReviewerInvitationForm,
    ReviewForm,
    SubmissionForm,
    SubmissionSearchForm,
    reviewer_for_email,
)
from .models import (
    AuditEvent,
    EditorialDecision,
    EditorialMembership,
    Issue,
    IssueArticle,
    PrivacyRequest,
    Review,
    ReviewAssignment,
    ReviewCriterion,
    ReviewScore,
    Submission,
    SubmissionFile,
)
from .permissions import (
    accessible_submissions,
    can_manage_intake,
    can_manage_submission,
    can_publish_issue,
    can_view_confidential_review,
    editorial_submissions,
)
from .services import (
    assign_reviewer,
    create_erasure_request,
    create_submission,
    decide_submission,
    publish_issue,
    record_event,
    send_journal_email,
    submit_revision,
    move_submission_to_issue,
    update_intake_status,
)

INVITATION_SALT = "publications.review-invitation"


class AuthenticatedRequest(HttpRequest):
    user: User


@login_required
def submission_list(request: AuthenticatedRequest) -> HttpResponse:
    submissions = accessible_submissions(request.user).select_related(
        "target_issue__volume__journal",
        "section",
    )
    form = SubmissionSearchForm(
        request.GET or None,
        queryset=submissions,
    )
    submissions = _filter_submissions(submissions, form)

    page = Paginator(submissions.distinct(), 25).get_page(request.GET.get("page"))
    can_export = (
        request.user.is_superuser
        or EditorialMembership.objects.filter(
            user=request.user,
            is_active=True,
        ).exists()
    )
    return render(
        request,
        "publications/submission_list.html",
        {"form": form, "page": page, "can_export": can_export},
    )


def _filter_submissions(
    submissions: QuerySet[Submission],
    form: SubmissionSearchForm,
) -> QuerySet[Submission]:
    if not form.is_valid():
        return submissions
    query = form.cleaned_data["query"]
    if query:
        submissions = submissions.filter(
            Q(title__icontains=query)
            | Q(abstract__icontains=query)
            | Q(keywords__value__icontains=query)
        )
    if form.cleaned_data["status"]:
        submissions = submissions.filter(status=form.cleaned_data["status"])
    if form.cleaned_data["section"]:
        submissions = submissions.filter(section=form.cleaned_data["section"])
    return submissions


@login_required
def submission_create(request: AuthenticatedRequest) -> HttpResponse:
    if request.method == "POST":
        form = SubmissionForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                submission = create_submission(
                    user=request.user,
                    cleaned_data=form.cleaned_data,
                )
            except ValidationError as exc:
                form.add_error("manuscript", exc)
            else:
                messages.success(request, "Your manuscript has been submitted.")
                return redirect("submission_detail", submission_id=submission.pk)
    else:
        form = SubmissionForm()
    return render(request, "publications/submission_form.html", {"form": form})


@login_required
def submission_detail(
    request: AuthenticatedRequest, submission_id: int
) -> HttpResponse:
    submission = get_object_or_404(
        accessible_submissions(request.user)
        .select_related("target_issue__volume__journal", "section")
        .prefetch_related("authors", "revisions__files"),
        pk=submission_id,
    )
    user = request.user
    is_author = (
        submission.submitted_by_id == user.pk
        or submission.authors.filter(user=user).exists()
    )
    my_assignments = submission.revisions.filter(
        review_assignments__reviewer=user
    ).values_list("review_assignments__pk", flat=True)
    is_reviewer = bool(my_assignments)
    review_assignment = (
        ReviewAssignment.objects.filter(
            pk__in=my_assignments,
            status=ReviewAssignment.Status.ACCEPTED,
        ).first()
        if is_reviewer
        else None
    )
    is_editor = can_manage_submission(user, submission) or can_manage_intake(
        user, submission.journal
    )
    can_read_confidential = can_view_confidential_review(user, submission)

    reviews = Review.objects.none()
    if can_read_confidential:
        reviews = Review.objects.filter(
            assignment__revision__submission=submission,
            status=Review.Status.SUBMITTED,
        ).select_related("assignment__reviewer")
    elif is_author and submission.status in (
        Submission.Status.REVISION_REQUESTED,
        Submission.Status.ACCEPTED,
        Submission.Status.REJECTED,
        Submission.Status.PUBLISHED,
    ):
        reviews = Review.objects.filter(
            assignment__revision__submission=submission,
            status=Review.Status.SUBMITTED,
        ).select_related("assignment")
    elif is_reviewer:
        reviews = Review.objects.filter(
            assignment__pk__in=my_assignments
        ).select_related("assignment")

    assignments = (
        ReviewAssignment.objects.filter(revision__submission=submission).select_related(
            "reviewer"
        )
        if is_editor
        else ReviewAssignment.objects.none()
    )
    decisions = (
        EditorialDecision.objects.filter(
            revision__submission=submission,
        ).order_by("decided_at")
        if is_author or is_editor
        else EditorialDecision.objects.none()
    )
    status_history = (
        AuditEvent.objects.filter(
            submission=submission,
            event_type__in=(
                "submission.created",
                "submission.intake_status_changed",
                "submission.revision_submitted",
                "submission.status_changed",
                "submission.published",
                "editorial_decision.created",
            ),
        ).order_by("occurred_at")
        if is_author or is_editor
        else AuditEvent.objects.none()
    )
    return render(
        request,
        "publications/submission_detail.html",
        {
            "submission": submission,
            "is_author": is_author,
            "is_editor": is_editor,
            "is_reviewer": is_reviewer,
            "review_assignment": review_assignment,
            "can_manage_submission": can_manage_submission(user, submission),
            "can_manage_intake": can_manage_intake(user, submission.journal),
            "can_read_confidential": can_read_confidential,
            "reviews": reviews,
            "assignments": assignments,
            "decisions": decisions,
            "status_history": status_history,
        },
    )


@login_required
def submission_file_download(
    request: AuthenticatedRequest, file_id: int
) -> HttpResponseBase:
    submission_file = get_object_or_404(
        SubmissionFile.objects.select_related("revision__submission"),
        pk=file_id,
    )
    if (
        not accessible_submissions(request.user)
        .filter(pk=submission_file.revision.submission_id)
        .exists()
    ):
        raise PermissionDenied
    return FileResponse(
        submission_file.file.open("rb"),
        as_attachment=True,
        filename=submission_file.original_filename,
    )


@login_required
def revision_submit(request: AuthenticatedRequest, submission_id: int) -> HttpResponse:
    submission = get_object_or_404(
        Submission.objects.select_related("target_issue__volume__journal"),
        pk=submission_id,
        status=Submission.Status.REVISION_REQUESTED,
    )
    is_author = (
        submission.submitted_by_id == request.user.pk
        or submission.authors.filter(user=request.user).exists()
    )
    if not is_author:
        raise PermissionDenied

    if request.method == "POST":
        form = RevisionForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                submit_revision(
                    submission=submission,
                    submitted_by=request.user,
                    response_to_reviewers=form.cleaned_data["response_to_reviewers"],
                    manuscript=form.cleaned_data["manuscript"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Your revised manuscript was submitted.")
                return redirect("submission_detail", submission_id=submission.pk)
    else:
        form = RevisionForm()
    return render(
        request,
        "publications/revision_form.html",
        {"form": form, "submission": submission},
    )


@login_required
def submission_intake_status(
    request: AuthenticatedRequest, submission_id: int
) -> HttpResponse:
    submission = get_object_or_404(
        accessible_submissions(request.user).select_related(
            "target_issue__volume__journal"
        ),
        pk=submission_id,
    )
    if not can_manage_intake(request.user, submission.journal):
        raise PermissionDenied

    if request.method == "POST":
        form = IntakeStatusForm(request.POST)
        if form.is_valid():
            try:
                update_intake_status(
                    submission=submission,
                    changed_by=request.user,
                    status=form.cleaned_data["status"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "The intake status was updated.")
                return redirect("submission_detail", submission_id=submission.pk)
    else:
        initial_status = (
            submission.status
            if submission.status
            in (
                Submission.Status.INITIAL_CHECK,
                Submission.Status.UNDER_REVIEW,
            )
            else Submission.Status.INITIAL_CHECK
        )
        form = IntakeStatusForm(initial={"status": initial_status})
    return render(
        request,
        "publications/intake_status_form.html",
        {"form": form, "submission": submission},
    )


@login_required
def assign_reviewer_view(
    request: AuthenticatedRequest, submission_id: int
) -> HttpResponse:
    submission = get_object_or_404(
        Submission.objects.select_related("section", "target_issue__volume__journal"),
        pk=submission_id,
    )
    if not can_manage_submission(request.user, submission):
        raise PermissionDenied

    if request.method == "POST":
        form = ReviewerInvitationForm(request.POST)
        if form.is_valid():
            revision = submission.revisions.order_by("-revision_number").first()
            if revision is None:
                raise ValidationError("The submission does not have a revision.")
            email = form.cleaned_data["reviewer_email"]
            reviewer = reviewer_for_email(email)
            assignment = assign_reviewer(
                revision_id=revision.pk,
                assigned_by=request.user,
                due_at=form.cleaned_data["due_at"],
                reviewer_email=email,
                reviewer=reviewer,
            )
            token = signing.dumps(
                {"assignment": assignment.pk, "email": assignment.reviewer_email},
                salt=INVITATION_SALT,
            )
            invitation_url = request.build_absolute_uri(
                reverse(
                    "review_invitation",
                    kwargs={"assignment_id": assignment.pk, "token": token},
                )
            )
            body = render_to_string(
                "publications/emails/reviewer_invitation.txt",
                {
                    "journal": submission.journal,
                    "invitation_url": invitation_url,
                    "due_at": assignment.due_at,
                },
            )
            try:
                send_journal_email(
                    journal=submission.journal,
                    submission=submission,
                    recipient_email=assignment.reviewer_email,
                    subject=f"Review invitation — {submission.journal.acronym}",
                    body=body,
                    template_name="reviewer_invitation",
                    sent_by=request.user,
                )
            except (OSError, RuntimeError, smtplib.SMTPException):
                messages.error(
                    request,
                    "The assignment was saved, but the invitation email could not be sent.",
                )
            else:
                messages.success(request, "The reviewer invitation was sent.")
            return redirect("submission_detail", submission_id=submission.pk)
    else:
        form = ReviewerInvitationForm()
    return render(
        request,
        "publications/reviewer_invite_form.html",
        {"form": form, "submission": submission},
    )


@login_required
def review_assignments(request: AuthenticatedRequest) -> HttpResponse:
    assignments = ReviewAssignment.objects.filter(
        Q(reviewer=request.user)
        | Q(
            reviewer__isnull=True,
            reviewer_email__iexact=request.user.email,
        )
    ).select_related("revision__submission__target_issue__volume__journal")
    return render(
        request,
        "publications/review_assignments.html",
        {"assignments": assignments},
    )


@login_required
def review_invitation(
    request: AuthenticatedRequest, assignment_id: int, token: str
) -> HttpResponse:
    try:
        payload = signing.loads(token, salt=INVITATION_SALT)
    except signing.BadSignature as exc:
        raise PermissionDenied("The invitation link is invalid.") from exc

    assignment = get_object_or_404(
        ReviewAssignment.objects.select_related(
            "revision__submission__target_issue__volume__journal",
            "revision__submission",
        ),
        pk=assignment_id,
    )
    if (
        payload.get("assignment") != assignment.pk
        or payload.get("email", "").casefold() != assignment.reviewer_email.casefold()
        or request.user.email.casefold() != assignment.reviewer_email.casefold()
        or assignment.status != ReviewAssignment.Status.INVITED
        or (
            assignment.invitation_expires_at
            and assignment.invitation_expires_at < timezone.now()
        )
    ):
        raise PermissionDenied("This invitation is not available for this account.")

    if request.method == "POST":
        decision = request.POST.get("decision")
        if decision not in ("accept", "decline"):
            raise PermissionDenied("Choose accept or decline.")
        if decision == "accept":
            assignment.reviewer = request.user
            assignment.status = ReviewAssignment.Status.ACCEPTED
            assignment.accepted_at = timezone.now()
            assignment.full_clean()
        else:
            assignment.status = ReviewAssignment.Status.DECLINED
        assignment.save()
        record_event(
            journal=assignment.revision.submission.journal,
            actor=request.user,
            event_type=(
                "review_invitation.accepted"
                if decision == "accept"
                else "review_invitation.declined"
            ),
            submission=assignment.revision.submission,
        )
        decision_label = "accepted" if decision == "accept" else "declined"
        messages.success(request, f"You {decision_label} the review invitation.")
        return redirect("review_assignments")

    return render(
        request,
        "publications/review_invitation.html",
        {"assignment": assignment, "token": token},
    )


@login_required
def review_submit(request: AuthenticatedRequest, assignment_id: int) -> HttpResponse:
    assignment = get_object_or_404(
        ReviewAssignment.objects.select_related(
            "revision__submission__target_issue__volume__journal",
            "review",
        ),
        pk=assignment_id,
        reviewer=request.user,
        status=ReviewAssignment.Status.ACCEPTED,
    )
    submission = assignment.revision.submission
    criteria = list(
        ReviewCriterion.objects.filter(
            journal=submission.journal,
            is_active=True,
        )
    )
    review = Review.objects.filter(assignment=assignment).first()
    if review and review.status == Review.Status.SUBMITTED:
        raise PermissionDenied("Submitted reviews cannot be edited.")
    if review is None:
        review = Review(assignment=assignment)

    if request.method == "POST":
        form = ReviewForm(request.POST, criteria=criteria)
        if form.is_valid():
            review.recommendation = form.cleaned_data["recommendation"]
            review.overall_score = form.cleaned_data["overall_score"]
            review.comments_to_authors = form.cleaned_data["comments_to_authors"]
            review.confidential_comments = form.cleaned_data["confidential_comments"]
            review.status = Review.Status.SUBMITTED
            review.submitted_at = timezone.now()
            review.save()
            for criterion in criteria:
                score_value = form.cleaned_data.get(f"criterion_{criterion.pk}")
                if score_value is None:
                    ReviewScore.objects.filter(
                        review=review,
                        criterion=criterion,
                    ).delete()
                    continue
                ReviewScore.objects.update_or_create(
                    review=review,
                    criterion=criterion,
                    defaults={
                        "score": score_value,
                        "comment": form.cleaned_data.get(
                            f"criterion_comment_{criterion.pk}", ""
                        ),
                    },
                )
            assignment.status = ReviewAssignment.Status.COMPLETED
            assignment.completed_at = timezone.now()
            assignment.save(update_fields=("status", "completed_at"))
            record_event(
                journal=submission.journal,
                actor=request.user,
                event_type="review.submitted",
                submission=submission,
            )
            messages.success(request, "Your review was submitted.")
            return redirect("submission_detail", submission_id=submission.pk)
    else:
        form = ReviewForm(
            criteria=criteria,
            initial={
                "recommendation": review.recommendation,
                "overall_score": review.overall_score,
                "comments_to_authors": review.comments_to_authors,
                "confidential_comments": review.confidential_comments,
            },
        )
        if review.pk:
            form.set_initial_scores(review.scores.select_related("criterion"))
    return render(
        request,
        "publications/review_form.html",
        {"form": form, "assignment": assignment, "submission": submission},
    )


@login_required
def editorial_decision(
    request: AuthenticatedRequest, submission_id: int
) -> HttpResponse:
    submission = get_object_or_404(
        accessible_submissions(request.user).select_related(
            "target_issue__volume__journal"
        ),
        pk=submission_id,
    )
    if not can_manage_submission(request.user, submission):
        raise PermissionDenied

    if request.method == "POST":
        form = EditorialDecisionForm(request.POST)
        if form.is_valid():
            decision = decide_submission(
                submission=submission,
                decided_by=request.user,
                outcome=form.cleaned_data["outcome"],
                comment=form.cleaned_data["comment"],
            )
            corresponding_author = (
                submission.authors.filter(is_corresponding=True)
                .exclude(email="")
                .first()
            )
            if corresponding_author is None and submission.submitted_by.email:
                recipient_email = submission.submitted_by.email
            else:
                recipient_email = (
                    corresponding_author.email if corresponding_author else ""
                )
            if recipient_email:
                try:
                    send_journal_email(
                        journal=submission.journal,
                        submission=submission,
                        recipient_email=recipient_email,
                        subject=f"Editorial decision — {submission.journal.acronym}",
                        body=render_to_string(
                            "publications/emails/editorial_decision.txt",
                            {
                                "journal": submission.journal,
                                "decision": decision,
                            },
                        ),
                        template_name="editorial_decision",
                        sent_by=request.user,
                    )
                except (OSError, RuntimeError, smtplib.SMTPException):
                    messages.error(
                        request,
                        "The decision was saved, but the author email could not be sent.",
                    )
                else:
                    messages.success(
                        request, "The decision and author email were sent."
                    )
            else:
                messages.warning(
                    request,
                    "The decision was saved, but no corresponding author email is available.",
                )
            return redirect("submission_detail", submission_id=submission.pk)
    else:
        form = EditorialDecisionForm()
    return render(
        request,
        "publications/editorial_decision_form.html",
        {"form": form, "submission": submission},
    )


@login_required
def publish_issue_view(request: AuthenticatedRequest, issue_id: int) -> HttpResponse:
    issue = get_object_or_404(
        Issue.objects.select_related("volume__journal"),
        pk=issue_id,
    )
    if not can_publish_issue(request.user, issue.journal):
        raise PermissionDenied
    if request.method == "POST":
        form = IssuePublicationForm(request.POST)
        if form.is_valid():
            try:
                publish_issue(
                    issue=issue,
                    published_by=request.user,
                    publication_at=form.cleaned_data["publication_at"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "The issue is now published.")
                return redirect("submission_list")
    else:
        form = IssuePublicationForm(initial={"publication_at": issue.publication_at})
    return render(
        request,
        "publications/issue_publish_form.html",
        {"form": form, "issue": issue},
    )


@login_required
def issue_list(request: AuthenticatedRequest) -> HttpResponse:
    if not _can_manage_any_issue(request.user):
        raise PermissionDenied
    issues = Issue.objects.select_related("volume__journal")
    if not request.user.is_superuser:
        issues = issues.filter(
            volume__journal__editorial_memberships__user=request.user,
            volume__journal__editorial_memberships__is_active=True,
            volume__journal__editorial_memberships__role__in=(
                EditorialMembership.Role.EDITOR_IN_CHIEF,
                EditorialMembership.Role.MANAGING_EDITOR,
            ),
            volume__journal__editorial_memberships__section__isnull=True,
        )
    can_publish = (
        request.user.is_superuser
        or EditorialMembership.objects.filter(
            user=request.user,
            is_active=True,
            role=EditorialMembership.Role.EDITOR_IN_CHIEF,
            section__isnull=True,
        ).exists()
    )
    return render(
        request,
        "publications/issue_list.html",
        {"issues": issues.distinct(), "can_publish": can_publish},
    )


def published_issues(request: HttpRequest) -> HttpResponse:
    issues = (
        Issue.objects.filter(status=Issue.Status.PUBLISHED)
        .select_related("volume__journal")
        .prefetch_related(
            Prefetch(
                "contents",
                queryset=IssueArticle.objects.filter(removed_at__isnull=True)
                .select_related("submission__section")
                .prefetch_related("submission__authors"),
            )
        )
        .order_by("-volume__year", "volume__number", "number")
    )
    can_manage_issues = request.user.is_authenticated and _can_manage_any_issue(
        request.user
    )
    return render(
        request,
        "publications/published_issues.html",
        {"issues": issues, "can_manage_issues": can_manage_issues},
    )


def _can_manage_any_issue(user: User) -> bool:
    return (
        user.is_superuser
        or EditorialMembership.objects.filter(
            user=user,
            is_active=True,
            role__in=(
                EditorialMembership.Role.EDITOR_IN_CHIEF,
                EditorialMembership.Role.MANAGING_EDITOR,
            ),
            section__isnull=True,
        ).exists()
    )


@login_required
def issue_create(request: AuthenticatedRequest) -> HttpResponse:
    if not _can_manage_any_issue(request.user):
        raise PermissionDenied
    if request.method == "POST":
        form = IssueForm(request.POST, user=request.user)
        if form.is_valid():
            issue = form.save()
            record_event(
                journal=issue.journal,
                actor=request.user,
                event_type="issue.created",
                details={"issue_id": issue.pk},
            )
            messages.success(request, "The issue was saved.")
            return redirect("issue_contents", issue_id=issue.pk)
    else:
        form = IssueForm(user=request.user)
    return render(
        request,
        "publications/issue_form.html",
        {"form": form, "title": "Create issue"},
    )


@login_required
def issue_edit(request: AuthenticatedRequest, issue_id: int) -> HttpResponse:
    issue = get_object_or_404(
        Issue.objects.select_related("volume__journal"),
        pk=issue_id,
    )
    if not can_manage_intake(request.user, issue.journal):
        raise PermissionDenied
    if issue.status in (Issue.Status.PUBLISHED, Issue.Status.ARCHIVED):
        raise PermissionDenied("Published issues cannot be edited.")

    if request.method == "POST":
        form = IssueForm(request.POST, instance=issue, user=request.user)
        if form.is_valid():
            issue = form.save()
            record_event(
                journal=issue.journal,
                actor=request.user,
                event_type="issue.updated",
                details={"issue_id": issue.pk},
            )
            messages.success(request, "The issue was updated.")
            return redirect("issue_contents", issue_id=issue.pk)
    else:
        form = IssueForm(instance=issue, user=request.user)
    return render(
        request,
        "publications/issue_form.html",
        {"form": form, "title": "Edit issue", "issue": issue},
    )


@login_required
def issue_contents(request: AuthenticatedRequest, issue_id: int) -> HttpResponse:
    issue = get_object_or_404(
        Issue.objects.select_related("volume__journal"),
        pk=issue_id,
    )
    if not can_manage_intake(request.user, issue.journal):
        raise PermissionDenied
    if issue.status in (Issue.Status.PUBLISHED, Issue.Status.ARCHIVED):
        raise PermissionDenied("Published issue contents cannot be changed.")

    placements = issue.contents.filter(removed_at__isnull=True).select_related(
        "submission"
    )
    if request.method == "POST":
        form = IssuePlacementForm(request.POST, issue=issue)
        if form.is_valid():
            try:
                move_submission_to_issue(
                    submission_id=form.cleaned_data["submission"].pk,
                    issue_id=issue.pk,
                    moved_by=request.user,
                    sort_order=form.cleaned_data["sort_order"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "The issue contents were updated.")
                return redirect("issue_contents", issue_id=issue.pk)
    else:
        form = IssuePlacementForm(issue=issue)
    return render(
        request,
        "publications/issue_contents.html",
        {"form": form, "issue": issue, "placements": placements},
    )


@login_required
def export_submissions_csv(request: AuthenticatedRequest) -> HttpResponse:
    if (
        not request.user.is_superuser
        and not EditorialMembership.objects.filter(
            user=request.user,
            is_active=True,
        ).exists()
    ):
        raise PermissionDenied

    submissions = (
        editorial_submissions(request.user)
        .select_related(
            "section",
            "target_issue__volume",
        )
        .prefetch_related("authors")
    )
    form = SubmissionSearchForm(request.GET, queryset=submissions)
    if not form.is_valid():
        return HttpResponseBadRequest("Invalid submission filters.")
    submissions = _filter_submissions(submissions, form)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="submissions.csv"'
    writer = csv.writer(response)
    writer.writerow(("Title", "Section", "Issue", "Status", "Authors", "Submitted"))
    for submission in submissions:
        writer.writerow(
            (
                submission.title,
                submission.section.name,
                f"{submission.target_issue.volume.number}.{submission.target_issue.number}",
                submission.get_status_display(),
                "; ".join(author.full_name for author in submission.authors.all()),
                submission.submitted_at.isoformat() if submission.submitted_at else "",
            )
        )
    return response


@login_required
@require_GET
def personal_data_export(request: AuthenticatedRequest) -> HttpResponse:
    user = request.user
    profile = getattr(user, "profile", None)
    submissions = Submission.objects.filter(
        Q(submitted_by=user) | Q(authors__user=user)
    ).distinct()
    reviews = Review.objects.filter(
        assignment__reviewer=user,
        status=Review.Status.SUBMITTED,
    ).select_related("assignment__revision__submission")
    review_assignments = ReviewAssignment.objects.filter(
        Q(reviewer=user) | Q(reviewer_email__iexact=user.email)
    ).select_related("revision__submission")
    audit_events = user.journal_audit_events.order_by("occurred_at")
    decision_rows = user.editorial_decisions.select_related(
        "revision__submission"
    ).order_by("decided_at")
    email_rows = user.outbound_emails_sent.order_by("created_at")
    data = {
        "account": {
            "username": user.username,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "date_joined": user.date_joined.isoformat(),
            "is_active": user.is_active,
        },
        "profile": (
            {
                "bio": profile.bio,
                "birth_date": profile.birth_date.isoformat()
                if profile.birth_date
                else None,
                "gender": profile.gender,
                "location": profile.location,
                "email_notifications": profile.email_notifications,
                "is_verified": profile.is_verified,
                "avatar_filename": profile.avatar.name if profile.avatar else "",
            }
            if profile
            else None
        ),
        "submissions": [
            {
                "id": submission.pk,
                "title": submission.title,
                "status": submission.status,
                "submitted_at": submission.submitted_at.isoformat()
                if submission.submitted_at
                else None,
            }
            for submission in submissions
        ],
        "reviews": [
            {
                "submission": review.assignment.revision.submission.title,
                "recommendation": review.recommendation,
                "overall_score": review.overall_score,
                "comments_to_authors": review.comments_to_authors,
                "confidential_comments": review.confidential_comments,
                "submitted_at": review.submitted_at.isoformat()
                if review.submitted_at
                else None,
            }
            for review in reviews
        ],
        "review_assignments": [
            {
                "submission": assignment.revision.submission.title,
                "status": assignment.status,
                "due_at": assignment.due_at.isoformat(),
            }
            for assignment in review_assignments
        ],
        "editorial_decisions": [
            {
                "submission": decision.revision.submission.title,
                "outcome": decision.outcome,
                "comment": decision.comment,
                "decided_at": decision.decided_at.isoformat(),
            }
            for decision in decision_rows
        ],
        "sent_emails": [
            {
                "recipient": email.recipient_email,
                "subject": email.subject,
                "body": email.body,
                "status": email.status,
                "created_at": email.created_at.isoformat(),
            }
            for email in email_rows
        ],
        "audit_events": [
            {
                "event_type": event.event_type,
                "occurred_at": event.occurred_at.isoformat(),
            }
            for event in audit_events
        ],
    }
    response = JsonResponse(data)
    response["Content-Disposition"] = 'attachment; filename="personal-data.json"'
    return response


@login_required
def privacy_erasure_request(request: AuthenticatedRequest) -> HttpResponse:
    open_request = PrivacyRequest.objects.filter(
        user=request.user,
        request_type=PrivacyRequest.RequestType.ERASURE,
        status__in=(PrivacyRequest.Status.OPEN, PrivacyRequest.Status.IN_REVIEW),
    ).first()
    if request.method == "POST":
        form = PrivacyRequestForm(request.POST)
        if form.is_valid():
            privacy_request, created = create_erasure_request(
                user=request.user,
                request_text=form.cleaned_data["request_text"],
            )
            if created:
                messages.success(
                    request,
                    "Your erasure request was recorded for manual review. "
                    "No account data has been changed automatically.",
                )
            else:
                messages.info(
                    request,
                    "You already have an open erasure request.",
                )
            return redirect("privacy_erasure_request")
    else:
        form = PrivacyRequestForm()
    return render(
        request,
        "publications/privacy_erasure_request.html",
        {"form": form, "open_request": open_request},
    )


def _published_issue_data(issue: Issue) -> dict[str, Any]:
    articles = []
    for placement in issue.contents.all():
        articles.append(
            {
                "order": placement.sort_order,
                "title": placement.submission.title,
                "section": placement.submission.section.name,
                "authors": [
                    author.full_name for author in placement.submission.authors.all()
                ],
            }
        )
    publication_date = issue.publication_at or issue.published_at
    return {
        "id": issue.pk,
        "journal": {
            "id": issue.volume.journal_id,
            "name": issue.volume.journal.name,
            "acronym": issue.volume.journal.acronym,
        },
        "volume": issue.volume.number,
        "year": issue.volume.year,
        "number": issue.number,
        "publication_date": publication_date.date().isoformat()
        if publication_date
        else None,
        "contents": articles,
    }


def _public_json_response(data: Any) -> JsonResponse:
    response = JsonResponse(data)
    origin = settings.PUBLIC_ISSUES_ALLOWED_ORIGIN
    if origin:
        response["Access-Control-Allow-Origin"] = origin
        response["Access-Control-Allow-Methods"] = "GET"
        patch_vary_headers(response, ("Origin",))
    response["Cache-Control"] = "public, max-age=60"
    return response


@require_GET
def public_issues_api(request: HttpRequest) -> JsonResponse:
    issues = (
        Issue.objects.filter(status=Issue.Status.PUBLISHED)
        .select_related("volume__journal")
        .prefetch_related(
            Prefetch(
                "contents",
                queryset=IssueArticle.objects.filter(removed_at__isnull=True)
                .select_related("submission__section")
                .prefetch_related("submission__authors"),
            )
        )
        .order_by("-volume__year", "volume__number", "number")
    )
    return _public_json_response(
        {"issues": [_published_issue_data(issue) for issue in issues]}
    )


@require_GET
def public_issue_api(request: HttpRequest, issue_id: int) -> JsonResponse:
    issue = get_object_or_404(
        Issue.objects.select_related("volume__journal").prefetch_related(
            Prefetch(
                "contents",
                queryset=IssueArticle.objects.filter(removed_at__isnull=True)
                .select_related("submission__section")
                .prefetch_related("submission__authors"),
            )
        ),
        pk=issue_id,
        status=Issue.Status.PUBLISHED,
    )
    return _public_json_response(_published_issue_data(issue))
