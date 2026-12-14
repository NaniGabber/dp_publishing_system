from datetime import datetime
from typing import Any, Iterable, cast

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.core.validators import FileExtensionValidator
from django.db.models import QuerySet
from django.utils import timezone

from .models import (
    ALLOWED_SUBMISSION_EXTENSIONS,
    EditorialMembership,
    Issue,
    JournalSection,
    Review,
    ReviewCriterion,
    ReviewScore,
    Submission,
    Volume,
    validate_submission_file_size,
)


class SubmissionForm(forms.Form):
    issue = forms.ModelChoiceField(queryset=Issue.objects.none())
    section = forms.ModelChoiceField(queryset=JournalSection.objects.none())
    title = forms.CharField(max_length=300)
    abstract = forms.CharField(widget=forms.Textarea)
    keywords = forms.CharField(
        required=False,
        help_text="Separate keywords with commas.",
    )
    coauthors = forms.CharField(
        required=False,
        widget=forms.Textarea,
        help_text="Add one co-author name per line.",
    )
    manuscript = forms.FileField(
        validators=[
            FileExtensionValidator(allowed_extensions=ALLOWED_SUBMISSION_EXTENSIONS),
            validate_submission_file_size,
        ]
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        issue_field = cast("forms.ModelChoiceField[Issue]", self.fields["issue"])
        section_field = cast(
            "forms.ModelChoiceField[JournalSection]", self.fields["section"]
        )
        issue_field.queryset = Issue.objects.filter(
            status=Issue.Status.ACCEPTING
        ).select_related("volume__journal")
        section_field.queryset = JournalSection.objects.filter(
            is_active=True
        ).select_related("journal")

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        if cleaned_data is None:
            return {}
        issue = cleaned_data.get("issue")
        section = cleaned_data.get("section")
        if issue and section and issue.volume.journal_id != section.journal_id:
            raise forms.ValidationError(
                "Choose a section belonging to the selected journal."
            )
        coauthors = cleaned_data.get("coauthors", "")
        names = [name.strip() for name in coauthors.splitlines() if name.strip()]
        if any(len(name) > 200 for name in names):
            self.add_error(
                "coauthors", "Each co-author name must be 200 characters or fewer."
            )
        cleaned_data["coauthor_names"] = names
        return cleaned_data


class IssueForm(forms.ModelForm):  # type: ignore[type-arg]
    class Meta:
        model = Issue
        fields = (
            "volume",
            "number",
            "status",
            "submission_opens_at",
            "submission_deadline",
            "acceptance_notification_at",
            "publication_at",
        )
        widgets = {
            "submission_opens_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}
            ),
            "submission_deadline": forms.DateTimeInput(
                attrs={"type": "datetime-local"}
            ),
            "acceptance_notification_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}
            ),
            "publication_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }

    def __init__(self, *args: Any, user: User, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if user.is_superuser:
            volume_field = cast("forms.ModelChoiceField[Volume]", self.fields["volume"])
            volume_field.queryset = Volume.objects.select_related("journal")
        else:
            memberships = EditorialMembership.objects.filter(
                user=user,
                is_active=True,
                role__in=(
                    EditorialMembership.Role.EDITOR_IN_CHIEF,
                    EditorialMembership.Role.MANAGING_EDITOR,
                ),
                section__isnull=True,
            )
            volume_field = cast("forms.ModelChoiceField[Volume]", self.fields["volume"])
            volume_field.queryset = Volume.objects.filter(
                journal__editorial_memberships__in=memberships
            ).distinct()
        status_field = cast(forms.ChoiceField, self.fields["status"])
        status_field.choices = (
            (Issue.Status.PLANNED, "Planned"),
            (Issue.Status.ACCEPTING, "Accepting submissions"),
            (Issue.Status.CLOSED, "Submissions closed"),
        )

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        if cleaned_data is None:
            return {}
        opens_at = cleaned_data.get("submission_opens_at")
        deadline = cleaned_data.get("submission_deadline")
        if opens_at and deadline and deadline < opens_at:
            self.add_error(
                "submission_deadline", "The deadline must follow the opening date."
            )
        return cleaned_data


class IssuePlacementForm(forms.Form):
    submission = forms.ModelChoiceField(queryset=Submission.objects.none())
    sort_order = forms.IntegerField(min_value=1)

    def __init__(self, *args: Any, issue: Issue, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        submission_field = cast(
            "forms.ModelChoiceField[Submission]",
            self.fields["submission"],
        )
        submission_field.queryset = Submission.objects.filter(
            target_issue__volume__journal=issue.journal,
            status=Submission.Status.ACCEPTED,
        ).order_by("title")


class IntakeStatusForm(forms.Form):
    status = forms.ChoiceField(
        choices=(
            (Submission.Status.INITIAL_CHECK, "Initial check"),
            (Submission.Status.UNDER_REVIEW, "Under review"),
        )
    )


class PrivacyRequestForm(forms.Form):
    request_text = forms.CharField(
        required=False,
        max_length=2000,
        widget=forms.Textarea,
        label="Additional information",
        help_text="Do not include passwords or sensitive information about other people.",
    )


class ReviewerInvitationForm(forms.Form):
    reviewer_email = forms.EmailField()
    due_at = forms.DateTimeField(
        input_formats=("%Y-%m-%dT%H:%M",),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )

    def clean_due_at(self) -> datetime:
        due_at = cast(datetime, self.cleaned_data["due_at"])
        if due_at <= timezone.now():
            raise forms.ValidationError("The review deadline must be in the future.")
        return due_at


class RevisionForm(forms.Form):
    response_to_reviewers = forms.CharField(widget=forms.Textarea)
    manuscript = forms.FileField(
        validators=[
            FileExtensionValidator(allowed_extensions=ALLOWED_SUBMISSION_EXTENSIONS),
            validate_submission_file_size,
        ]
    )


class ReviewForm(forms.Form):
    recommendation = forms.ChoiceField(choices=Review.Recommendation.choices)
    overall_score = forms.IntegerField(min_value=1, max_value=5)
    comments_to_authors = forms.CharField(widget=forms.Textarea)
    confidential_comments = forms.CharField(required=False, widget=forms.Textarea)

    def __init__(
        self,
        *args: Any,
        criteria: Iterable[ReviewCriterion] = (),
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.criteria = list(criteria)
        for criterion in self.criteria:
            self.fields[f"criterion_{criterion.pk}"] = forms.IntegerField(
                label=criterion.name,
                min_value=1,
                max_value=criterion.max_score,
                required=criterion.is_required,
                help_text=criterion.description,
            )
            self.fields[f"criterion_comment_{criterion.pk}"] = forms.CharField(
                label=f"{criterion.name} comment",
                required=False,
                widget=forms.Textarea(attrs={"rows": 2}),
            )

    def set_initial_scores(self, scores: Iterable[ReviewScore]) -> None:
        for score in scores:
            self.initial[f"criterion_{score.criterion_id}"] = score.score
            self.initial[f"criterion_comment_{score.criterion_id}"] = score.comment


class EditorialDecisionForm(forms.Form):
    outcome = forms.ChoiceField(choices=Review.Recommendation.choices)
    comment = forms.CharField(required=False, widget=forms.Textarea)


class IssuePublicationForm(forms.Form):
    publication_at = forms.DateTimeField(
        required=False,
        input_formats=("%Y-%m-%dT%H:%M",),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )


def reviewer_for_email(email: str) -> User | None:
    user_model = get_user_model()
    return cast(User | None, user_model.objects.filter(email__iexact=email).first())


class SubmissionSearchForm(forms.Form):
    query = forms.CharField(required=False)
    status = forms.ChoiceField(
        required=False,
        choices=(("", "All statuses"), *Submission.Status.choices),
    )
    section = forms.ModelChoiceField(
        required=False,
        queryset=JournalSection.objects.none(),
    )

    def __init__(
        self,
        *args: Any,
        queryset: QuerySet[Submission] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        section_field = cast(
            "forms.ModelChoiceField[JournalSection]", self.fields["section"]
        )
        section_field.queryset = (
            JournalSection.objects.filter(submissions__in=queryset).distinct()
            if queryset is not None
            else JournalSection.objects.none()
        )
