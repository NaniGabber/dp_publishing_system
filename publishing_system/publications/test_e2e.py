from io import BytesIO
import re
import tempfile
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfWriter

from .models import (
    EditorialDecision,
    EditorialMembership,
    Issue,
    IssueArticle,
    Journal,
    JournalSection,
    OutboundEmail,
    PrivacyRequest,
    Review,
    ReviewAssignment,
    ReviewCriterion,
    Submission,
    SubmissionAuthor,
    SubmissionRevision,
    Volume,
)


User = get_user_model()


def make_pdf_upload(name: str = "paper.pdf") -> SimpleUploadedFile:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    buffer = BytesIO()
    writer.write(buffer)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="application/pdf")


class JournalHttpWorkflowTests(TestCase):
    def setUp(self) -> None:
        self.temp_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_media.cleanup)
        self.media_settings = override_settings(MEDIA_ROOT=self.temp_media.name)
        self.media_settings.enable()
        self.addCleanup(self.media_settings.disable)
        self.client = Client(enforce_csrf_checks=True)

        self.author = User.objects.create_user(
            username="author",
            email="author@example.com",
            password="SecurePass123!",
        )
        self.editor = User.objects.create_user(
            username="editor",
            email="editor@example.com",
            password="SecurePass123!",
        )
        self.editor_in_chief = User.objects.create_user(
            username="eic",
            email="eic@example.com",
            password="SecurePass123!",
        )
        self.managing_editor = User.objects.create_user(
            username="managing-editor",
            email="managing@example.com",
            password="SecurePass123!",
        )
        self.outsider = User.objects.create_user(
            username="outsider",
            email="outsider@example.com",
            password="SecurePass123!",
        )
        self.journal = Journal.objects.create(
            name="Journal of Applied Research",
            acronym="JAR",
        )
        self.section = JournalSection.objects.create(
            journal=self.journal,
            name="Applied Computing",
            slug="applied-computing",
        )
        self.volume = Volume.objects.create(
            journal=self.journal,
            number=1,
            year=2027,
        )
        self.issue = Issue.objects.create(
            volume=self.volume,
            number=1,
            status=Issue.Status.ACCEPTING,
            submission_opens_at=timezone.now(),
            submission_deadline=timezone.now() + timedelta(days=30),
        )
        EditorialMembership.objects.create(
            journal=self.journal,
            section=self.section,
            user=self.editor,
            role=EditorialMembership.Role.ASSOCIATE_EDITOR,
        )
        EditorialMembership.objects.create(
            journal=self.journal,
            user=self.editor_in_chief,
            role=EditorialMembership.Role.EDITOR_IN_CHIEF,
        )
        EditorialMembership.objects.create(
            journal=self.journal,
            user=self.managing_editor,
            role=EditorialMembership.Role.MANAGING_EDITOR,
        )
        ReviewCriterion.objects.create(
            journal=self.journal,
            code="methodology",
            name="Methodology",
            max_score=5,
        )

    def csrf_post(self, url: str, data: dict[str, Any]) -> Any:
        self.client.get(url)
        token = self.client.cookies["csrftoken"].value
        return self.client.post(url, data, HTTP_X_CSRFTOKEN=token)

    def create_submission(
        self, status: str = str(Submission.Status.SUBMITTED)
    ) -> tuple[Submission, SubmissionRevision]:
        submission = Submission.objects.create(
            target_issue=self.issue,
            section=self.section,
            submitted_by=self.author,
            title="A Sample Research Paper",
            abstract="An abstract used in the workflow test.",
            status=status,
            submitted_at=timezone.now(),
        )
        SubmissionAuthor.objects.create(
            submission=submission,
            user=self.author,
            full_name="Author Name",
            email=self.author.email,
            author_order=1,
            is_corresponding=True,
        )
        revision = SubmissionRevision.objects.create(
            submission=submission,
            revision_number=1,
            submitted_by=self.author,
            status=SubmissionRevision.Status.SUBMITTED,
            submitted_at=timezone.now(),
        )
        return submission, revision

    def test_author_submission_is_saved_and_file_is_private(self) -> None:
        self.client.force_login(self.author)
        response = self.client.get(reverse("submission_create"))
        self.assertEqual(response.status_code, 200)

        response = self.csrf_post(
            reverse("submission_create"),
            {
                "issue": self.issue.pk,
                "section": self.section.pk,
                "title": "Submitted through the portal",
                "abstract": "The submitted abstract.",
                "keywords": "systems, testing",
                "coauthors": "Second Author\nThird Author",
                "manuscript": make_pdf_upload("manuscript.pdf"),
            },
        )

        self.assertEqual(response.status_code, 302)
        submission = Submission.objects.get(title="Submitted through the portal")
        self.assertEqual(submission.authors.count(), 3)
        self.assertEqual(submission.keywords.count(), 2)
        self.assertEqual(submission.revisions.count(), 1)
        file_record = submission.revisions.first().files.get()
        self.assertTrue(file_record.file.storage.exists(file_record.file.name))
        self.assertTrue(
            submission.audit_events.filter(event_type="submission.created").exists()
        )

    def test_invalid_manuscript_is_rejected_with_a_form_error(self) -> None:
        self.client.force_login(self.author)
        response = self.csrf_post(
            reverse("submission_create"),
            {
                "issue": self.issue.pk,
                "section": self.section.pk,
                "title": "Invalid manuscript upload",
                "abstract": "The submitted abstract.",
                "keywords": "systems",
                "coauthors": "",
                "manuscript": SimpleUploadedFile("manuscript.docx", b"not a DOCX"),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "could not be sanitized.")
        self.assertFalse(
            Submission.objects.filter(title="Invalid manuscript upload").exists()
        )

    def test_external_reviewer_accepts_invitation_and_submits_blind_review(
        self,
    ) -> None:
        submission, revision = self.create_submission()
        self.client.force_login(self.editor)
        invite_url = reverse("assign_reviewer", args=(submission.pk,))
        due_at = (timezone.now() + timedelta(days=4)).strftime("%Y-%m-%dT%H:%M")
        response = self.csrf_post(
            invite_url,
            {"reviewer_email": "reviewer@example.com", "due_at": due_at},
        )
        self.assertEqual(response.status_code, 302)
        assignment = ReviewAssignment.objects.get(revision=revision)
        self.assertEqual(assignment.status, ReviewAssignment.Status.INVITED)
        self.assertIsNone(assignment.reviewer_id)
        self.assertEqual(OutboundEmail.objects.get().status, OutboundEmail.Status.SENT)

        invitation_body = OutboundEmail.objects.get().body
        invitation_match = re.search(r"https?://[^\s]+", invitation_body)
        if invitation_match is None:
            self.fail("Reviewer invitation email does not contain a link.")
        invitation_url = invitation_match.group(0)
        self.reviewer = User.objects.create_user(
            username="reviewer",
            email="reviewer@example.com",
            password="SecurePass123!",
        )
        self.client.force_login(self.reviewer)
        invitation_path = urlsplit(invitation_url).path
        response = self.client.get(invitation_path)
        self.assertEqual(response.status_code, 200)
        response = self.csrf_post(
            invitation_path,
            {"decision": "accept"},
        )
        self.assertEqual(response.status_code, 302)
        assignment.refresh_from_db()
        self.assertEqual(assignment.reviewer_id, self.reviewer.pk)
        self.assertEqual(assignment.status, ReviewAssignment.Status.ACCEPTED)
        self.assertEqual(
            assignment.revision.submission.status,
            Submission.Status.UNDER_REVIEW,
        )

        review_url = reverse("review_submit", args=(assignment.pk,))
        response = self.client.get(review_url)
        self.assertEqual(response.status_code, 200)
        criterion = ReviewCriterion.objects.get(code="methodology")
        response = self.csrf_post(
            review_url,
            {
                "recommendation": Review.Recommendation.MINOR_REVISION,
                "overall_score": "4",
                "comments_to_authors": "Please clarify the methods.",
                "confidential_comments": "The approach is promising.",
                f"criterion_{criterion.pk}": "4",
                f"criterion_comment_{criterion.pk}": "Sound approach.",
            },
        )
        self.assertEqual(response.status_code, 302)
        review = Review.objects.get(assignment=assignment)
        self.assertEqual(review.status, Review.Status.SUBMITTED)
        self.assertEqual(review.scores.get().score, 4)
        self.assertEqual(
            assignment.revision.submission.audit_events.latest(
                "occurred_at"
            ).event_type,
            "review.submitted",
        )

        self.client.force_login(self.author)
        response = self.client.get(reverse("submission_detail", args=(submission.pk,)))
        self.assertNotContains(response, "Reviewer: reviewer@example.com")
        self.assertNotContains(response, "The approach is promising.")

    def test_editor_decision_notifies_author_and_unpublished_issue_is_private(
        self,
    ) -> None:
        submission, revision = self.create_submission(str(Submission.Status.ACCEPTED))
        self.client.force_login(self.editor)
        decision_url = reverse("editorial_decision", args=(submission.pk,))
        response = self.csrf_post(
            decision_url,
            {
                "outcome": EditorialDecision.Outcome.MINOR_REVISION,
                "comment": "Please revise the presentation.",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            EditorialDecision.objects.get(revision=revision).outcome,
            EditorialDecision.Outcome.MINOR_REVISION,
        )
        self.assertEqual(OutboundEmail.objects.count(), 1)
        self.client.force_login(self.author)
        response = self.client.get(reverse("submission_detail", args=(submission.pk,)))
        self.assertContains(response, "Upload a revised manuscript")
        response = self.csrf_post(
            reverse("revision_submit", args=(submission.pk,)),
            {
                "response_to_reviewers": "We clarified the methods.",
                "manuscript": make_pdf_upload("revision.pdf"),
            },
        )
        self.assertEqual(response.status_code, 302)
        submission.refresh_from_db()
        self.assertEqual(submission.status, Submission.Status.SUBMITTED)
        self.assertEqual(submission.revisions.count(), 2)

        public_url = reverse("public_issues_api")
        response = self.client.get(public_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["issues"], [])

    def test_editor_in_chief_publishes_issue_and_public_api_returns_contents(
        self,
    ) -> None:
        submission, _ = self.create_submission(str(Submission.Status.ACCEPTED))
        self.client.force_login(self.editor_in_chief)
        response = self.csrf_post(
            reverse("issue_contents", args=(self.issue.pk,)),
            {"submission": submission.pk, "sort_order": 1},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            IssueArticle.objects.filter(
                issue=self.issue,
                submission=submission,
                removed_at__isnull=True,
            ).exists()
        )
        response = self.csrf_post(
            reverse("publish_issue", args=(self.issue.pk,)),
            {},
        )
        self.assertEqual(response.status_code, 302)
        submission.refresh_from_db()
        self.assertEqual(submission.status, Submission.Status.PUBLISHED)

        second_journal = Journal.objects.create(
            name="Second Journal of Research",
            acronym="SJR",
        )
        second_volume = Volume.objects.create(
            journal=second_journal,
            number=1,
            year=2026,
        )
        second_issue = Issue.objects.create(
            volume=second_volume,
            number=1,
            status=Issue.Status.PUBLISHED,
            published_at=timezone.now(),
        )
        response = self.client.get(reverse("public_issues_api"))
        self.assertEqual(response.status_code, 200)
        published_issues = response.json()["issues"]
        self.assertEqual(len(published_issues), 2)
        issue_data = next(
            item for item in published_issues if item["id"] == self.issue.pk
        )
        self.assertEqual(
            issue_data["contents"][0]["title"],
            submission.title,
        )
        self.assertEqual(issue_data["journal"]["acronym"], self.journal.acronym)
        second_issue_data = next(
            item for item in published_issues if item["id"] == second_issue.pk
        )
        self.assertEqual(
            second_issue_data["journal"]["acronym"], second_journal.acronym
        )
        self.assertEqual(
            response["Access-Control-Allow-Origin"],
            "https://jieas.org",
        )

    def test_editor_in_chief_can_create_and_manage_issue_dates(self) -> None:
        self.client.force_login(self.editor_in_chief)
        response = self.client.get(reverse("issue_list"))
        self.assertEqual(response.status_code, 200)
        response = self.csrf_post(
            reverse("issue_create"),
            {
                "volume": self.volume.pk,
                "number": 2,
                "status": Issue.Status.PLANNED,
            },
        )
        self.assertEqual(response.status_code, 302)
        issue = Issue.objects.get(volume=self.volume, number=2)
        self.assertEqual(issue.status, Issue.Status.PLANNED)
        self.assertTrue(
            issue.volume.journal.audit_events.filter(
                event_type="issue.created",
                details__issue_id=issue.pk,
            ).exists()
        )

    def test_published_issues_are_public_but_management_stays_restricted(
        self,
    ) -> None:
        published_issue = Issue.objects.create(
            volume=self.volume,
            number=2,
            status=Issue.Status.PUBLISHED,
            published_at=timezone.now(),
        )
        Issue.objects.create(
            volume=self.volume,
            number=3,
            status=Issue.Status.PLANNED,
        )

        url = reverse("published_issues")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"Volume 1, Issue {published_issue.number}")
        self.assertNotContains(response, "Issue 3")

        self.client.force_login(self.author)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Manage issues")

        self.client.force_login(self.managing_editor)
        response = self.client.get(url)
        self.assertContains(response, "Manage issues")
        self.assertContains(response, reverse("issue_list"))

    def test_managing_editor_can_update_initial_check_status(self) -> None:
        submission, _ = self.create_submission()
        self.client.force_login(self.managing_editor)
        response = self.csrf_post(
            reverse("submission_intake_status", args=(submission.pk,)),
            {"status": Submission.Status.INITIAL_CHECK},
        )
        self.assertEqual(response.status_code, 302)
        submission.refresh_from_db()
        self.assertEqual(submission.status, Submission.Status.INITIAL_CHECK)
        self.assertTrue(
            submission.audit_events.filter(
                event_type="submission.intake_status_changed"
            ).exists()
        )

    def test_editorial_access_does_not_cross_journal_boundaries(self) -> None:
        second_journal = Journal.objects.create(
            name="Second Journal of Research",
            acronym="SJR",
        )
        second_section = JournalSection.objects.create(
            journal=second_journal,
            name="Materials",
            slug="materials",
        )
        second_volume = Volume.objects.create(
            journal=second_journal,
            number=1,
            year=2026,
        )
        second_issue = Issue.objects.create(
            volume=second_volume,
            number=1,
            status=Issue.Status.ACCEPTING,
        )
        foreign_submission = Submission.objects.create(
            target_issue=second_issue,
            section=second_section,
            submitted_by=self.outsider,
            title="Confidential Second Journal Paper",
            abstract="Private abstract.",
        )

        self.client.force_login(self.editor)
        response = self.client.get(
            reverse("submission_detail", args=(foreign_submission.pk,))
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.get(reverse("submission_export"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Confidential Second Journal Paper", response.content)

    def test_private_file_download_and_csv_export_are_scoped(self) -> None:
        submission, revision = self.create_submission()
        from .services import add_submission_file

        uploaded = add_submission_file(
            revision_id=revision.pk,
            uploaded_by=self.author,
            kind="MANUSCRIPT",
            uploaded_file=make_pdf_upload(),
        )
        self.client.force_login(self.outsider)
        response = self.client.get(
            reverse("submission_file_download", args=(uploaded.pk,))
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.get(reverse("submission_export"))
        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.editor)
        response = self.client.get(reverse("submission_export"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"A Sample Research Paper", response.content)
        response = self.client.get(
            reverse("submission_file_download", args=(uploaded.pk,))
        )
        self.assertEqual(response.status_code, 200)

    def test_personal_data_export_and_erasure_request_do_not_delete_data(
        self,
    ) -> None:
        submission, _ = self.create_submission()
        self.client.force_login(self.author)
        response = self.client.get(reverse("personal_data_export"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["account"]["email"], self.author.email)
        self.assertEqual(response.json()["submissions"][0]["id"], submission.pk)

        request_url = reverse("privacy_erasure_request")
        response = self.csrf_post(
            request_url,
            {"request_text": "Please review my account data."},
        )
        self.assertEqual(response.status_code, 302)
        self.author.refresh_from_db()
        self.assertTrue(self.author.is_active)
        self.assertEqual(PrivacyRequest.objects.filter(user=self.author).count(), 1)

        response = self.csrf_post(request_url, {"request_text": "Duplicate request"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PrivacyRequest.objects.filter(user=self.author).count(), 1)
