import os
from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from .models import (
    MAX_SUBMISSION_SIZE_BYTES,
    ConflictOfInterest,
    EditorialDecision,
    EditorialMembership,
    Issue,
    Journal,
    JournalSection,
    RetentionPolicy,
    Submission,
    SubmissionAuthor,
    SubmissionRevision,
    Volume,
)
from .permissions import (
    accessible_submissions,
    can_manage_issue,
    can_manage_submission,
    can_view_confidential_review,
    can_view_publication,
)
from .services import add_submission_file, assign_reviewer, move_submission_to_issue


User = get_user_model()


def make_docx_upload(
    name: str = "paper.docx", padding_bytes: int = 0
) -> SimpleUploadedFile:
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_STORED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            b'<Override PartName="/docProps/core.xml" '
            b'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            b"</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            b"</Relationships>",
        )
        archive.writestr("word/document.xml", b"<document/>")
        archive.writestr(
            "docProps/core.xml",
            b"<coreProperties>private-author@example.com</coreProperties>",
        )
        archive.writestr(
            "docProps/custom.xml",
            b"<properties>private-custom-value</properties>",
        )
        if padding_bytes:
            archive.writestr("word/media/padding.bin", os.urandom(padding_bytes))
    return SimpleUploadedFile(name, buffer.getvalue())


def make_pdf_upload(name: str = "paper.pdf") -> SimpleUploadedFile:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({"/Author": "private-author@example.com"})
    xmp = DecodedStreamObject()
    xmp.set_data(b"<xmp>private-xmp@example.com</xmp>")
    writer.root_object[NameObject("/Metadata")] = writer._add_object(xmp)
    buffer = BytesIO()
    writer.write(buffer)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="application/pdf")


class JournalWorkflowTests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_superuser(
            username="platform-admin",
            email="admin@example.com",
            password="SecurePass123!",
        )
        self.author = User.objects.create_user(
            username="author",
            email="author@example.com",
            password="SecurePass123!",
        )
        self.associate_editor = User.objects.create_user(
            username="associate",
            email="associate@example.com",
            password="SecurePass123!",
        )
        self.editor_in_chief = User.objects.create_user(
            username="eic",
            email="eic@example.com",
            password="SecurePass123!",
        )
        self.managing_editor = User.objects.create_user(
            username="managing",
            email="managing@example.com",
            password="SecurePass123!",
        )
        self.reviewer = User.objects.create_user(
            username="reviewer",
            email="reviewer@example.com",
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
        self.other_section = JournalSection.objects.create(
            journal=self.journal,
            name="Energy Systems",
            slug="energy-systems",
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
        self.next_issue = Issue.objects.create(
            volume=self.volume,
            number=2,
            status=Issue.Status.PLANNED,
        )
        self.submission = Submission.objects.create(
            target_issue=self.issue,
            section=self.section,
            submitted_by=self.author,
            title="A Sample Research Paper",
            abstract="A short abstract for testing.",
            status=Submission.Status.ACCEPTED,
        )
        SubmissionAuthor.objects.create(
            submission=self.submission,
            user=self.author,
            full_name="Test Author",
            email=self.author.email,
            author_order=1,
        )
        self.revision = SubmissionRevision.objects.create(
            submission=self.submission,
            revision_number=1,
            submitted_by=self.author,
            status=SubmissionRevision.Status.SUBMITTED,
            submitted_at=timezone.now(),
        )
        EditorialMembership.objects.create(
            journal=self.journal,
            user=self.associate_editor,
            section=self.section,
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

    def test_journal_roles_are_scoped_and_platform_admin_is_global(self) -> None:
        other_submission = Submission.objects.create(
            target_issue=self.issue,
            section=self.other_section,
            submitted_by=self.author,
            title="A Paper in Another Section",
            abstract="Another abstract.",
        )

        self.assertTrue(can_manage_submission(self.associate_editor, self.submission))
        self.assertFalse(can_manage_submission(self.associate_editor, other_submission))
        self.assertTrue(can_manage_submission(self.editor_in_chief, other_submission))
        self.assertFalse(can_manage_submission(self.managing_editor, self.submission))
        self.assertTrue(can_manage_submission(self.admin, other_submission))
        self.assertTrue(can_manage_issue(self.managing_editor, self.journal))

        self.assertTrue(
            can_view_confidential_review(self.associate_editor, self.submission)
        )
        self.assertFalse(
            can_view_confidential_review(self.managing_editor, self.submission)
        )

    def test_users_access_only_authored_assigned_or_editorial_scope(self) -> None:
        self.assertQuerySetEqual(
            accessible_submissions(self.author),
            [self.submission],
            transform=lambda submission: submission,
        )
        self.assertFalse(accessible_submissions(self.reviewer).exists())
        self.assertQuerySetEqual(
            accessible_submissions(self.associate_editor),
            [self.submission],
            transform=lambda submission: submission,
        )

    def test_reviewer_assignment_rejects_authors_and_active_conflicts(self) -> None:
        due_at = timezone.now() + timedelta(days=14)
        with self.assertRaisesMessage(ValidationError, "author of the submission"):
            assign_reviewer(
                revision_id=self.revision.pk,
                assigned_by=self.editor_in_chief,
                due_at=due_at,
                reviewer_email=self.author.email,
            )

        assignment = assign_reviewer(
            revision_id=self.revision.pk,
            assigned_by=self.editor_in_chief,
            due_at=due_at,
            reviewer_email=self.reviewer.email,
            reviewer=self.reviewer,
        )
        self.assertEqual(assignment.status, "INVITED")

        assignment.status = "DECLINED"
        assignment.save(update_fields=("status",))
        ConflictOfInterest.objects.create(
            submission=self.submission,
            user=self.reviewer,
            conflict_type=ConflictOfInterest.Type.COLLABORATION,
            reported_by=self.reviewer,
        )
        with self.assertRaisesMessage(ValidationError, "active conflict"):
            assign_reviewer(
                revision_id=self.revision.pk,
                assigned_by=self.editor_in_chief,
                due_at=due_at,
                reviewer_email=self.reviewer.email,
                reviewer=self.reviewer,
            )

    def test_editorial_decisions_preserve_history_and_revisions(self) -> None:
        first = EditorialDecision.objects.create(
            revision=self.revision,
            decision_number=1,
            outcome=EditorialDecision.Outcome.MAJOR_REVISION,
            decided_by=self.associate_editor,
        )
        second = EditorialDecision.objects.create(
            revision=self.revision,
            decision_number=2,
            outcome=EditorialDecision.Outcome.ACCEPT,
            decided_by=self.editor_in_chief,
            supersedes=first,
        )

        self.assertEqual(self.revision.editorial_decisions.count(), 2)
        self.assertEqual(second.supersedes, first)

    def test_issue_transfer_is_recorded_and_published_issue_is_immutable(self) -> None:
        initial = move_submission_to_issue(
            submission_id=self.submission.pk,
            issue_id=self.issue.pk,
            moved_by=self.managing_editor,
            sort_order=1,
        )
        current = move_submission_to_issue(
            submission_id=self.submission.pk,
            issue_id=self.next_issue.pk,
            moved_by=self.managing_editor,
            sort_order=1,
        )

        initial.refresh_from_db()
        self.assertIsNotNone(initial.removed_at)
        self.assertEqual(current.issue_id, self.next_issue.pk)

        self.next_issue.status = Issue.Status.PUBLISHED
        self.next_issue.published_at = timezone.now()
        self.next_issue.save(update_fields=("status", "published_at"))
        with self.assertRaisesMessage(ValidationError, "published issue"):
            move_submission_to_issue(
                submission_id=self.submission.pk,
                issue_id=self.issue.pk,
                moved_by=self.managing_editor,
                sort_order=1,
            )

        self.assertTrue(can_view_publication(self.reviewer, self.submission))

    def test_submission_upload_enforces_total_limit_and_private_storage(self) -> None:
        with TemporaryDirectory() as upload_dir:
            with override_settings(MEDIA_ROOT=upload_dir):
                first = add_submission_file(
                    revision_id=self.revision.pk,
                    uploaded_by=self.author,
                    kind="MANUSCRIPT",
                    uploaded_file=make_docx_upload(padding_bytes=12 * 1024 * 1024),
                )
                self.assertGreater(first.size_bytes, 11 * 1024 * 1024)
                self.assertLess(first.size_bytes, 13 * 1024 * 1024)
                with self.assertRaisesMessage(ValueError, "no public URLs"):
                    first.file.url

                with self.assertRaisesMessage(ValidationError, "20 MB"):
                    add_submission_file(
                        revision_id=self.revision.pk,
                        uploaded_by=self.author,
                        kind="LATEX_PACKAGE",
                        uploaded_file=make_docx_upload(
                            "source.zip",
                            padding_bytes=9 * 1024 * 1024,
                        ),
                    )

        self.assertEqual(MAX_SUBMISSION_SIZE_BYTES, 20 * 1024 * 1024)

    def test_uploaded_docx_and_pdf_metadata_are_removed(self) -> None:
        docx_file = add_submission_file(
            revision_id=self.revision.pk,
            uploaded_by=self.author,
            kind="MANUSCRIPT",
            uploaded_file=make_docx_upload(),
        )
        with docx_file.file.open("rb") as stored:
            with ZipFile(stored) as archive:
                self.assertFalse(
                    any(name.startswith("docProps/") for name in archive.namelist())
                )
                self.assertNotIn(b"private-author", archive.read("_rels/.rels"))
                self.assertEqual(archive.read("word/document.xml"), b"<document/>")
                self.assertEqual(
                    archive.getinfo("word/document.xml").date_time,
                    (1980, 1, 1, 0, 0, 0),
                )

        pdf_file = add_submission_file(
            revision_id=self.revision.pk,
            uploaded_by=self.author,
            kind="SUPPLEMENTARY",
            uploaded_file=make_pdf_upload(),
        )
        with pdf_file.file.open("rb") as stored:
            reader = PdfReader(stored)
            self.assertFalse(reader.metadata)
            self.assertIsNone(reader.xmp_metadata)
            self.assertEqual(len(reader.pages), 1)

    def test_password_protected_pdf_is_rejected(self) -> None:
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.encrypt("document-password")
        buffer = BytesIO()
        writer.write(buffer)
        uploaded = SimpleUploadedFile("locked.pdf", buffer.getvalue())

        with self.assertRaisesMessage(ValidationError, "Password-protected PDF"):
            add_submission_file(
                revision_id=self.revision.pk,
                uploaded_by=self.author,
                kind="MANUSCRIPT",
                uploaded_file=uploaded,
            )

    def test_latex_zip_metadata_and_nested_pdf_metadata_are_removed(self) -> None:
        source = BytesIO()
        with ZipFile(source, "w") as archive:
            member = ZipInfo("paper.pdf", date_time=(2022, 5, 6, 7, 8, 10))
            member.comment = b"private-zip-comment"
            archive.writestr(member, make_pdf_upload().read())
            archive.comment = b"private-archive-comment"

        uploaded = SimpleUploadedFile("latex.zip", source.getvalue())
        submission_file = add_submission_file(
            revision_id=self.revision.pk,
            uploaded_by=self.author,
            kind="LATEX_PACKAGE",
            uploaded_file=uploaded,
        )
        with submission_file.file.open("rb") as stored:
            with ZipFile(stored) as archive:
                self.assertEqual(archive.comment, b"")
                member = archive.getinfo("paper.pdf")
                self.assertEqual(member.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(member.comment, b"")
                nested_pdf = PdfReader(BytesIO(archive.read("paper.pdf")))
                self.assertFalse(nested_pdf.metadata)
                self.assertIsNone(nested_pdf.xmp_metadata)
                self.assertEqual(len(nested_pdf.pages), 1)

    def test_retention_policies_can_be_drafted_without_enabling_enforcement(
        self,
    ) -> None:
        samples = [
            RetentionPolicy(
                data_category="DRAFT_SUBMISSION",
                retention_days=90,
                retention_start_event="LAST_ACTIVITY",
                action_after_expiry="DELETE",
                is_active=False,
                updated_by=self.admin,
            ),
            RetentionPolicy(
                data_category="REJECTED_SUBMISSION",
                retention_days=1095,
                retention_start_event="SUBMISSION_REJECTED",
                action_after_expiry="ANONYMIZE",
                is_active=False,
                legal_hold=True,
                updated_by=self.admin,
            ),
            RetentionPolicy(
                data_category="PUBLISHED_RECORD",
                retention_days=3650,
                retention_start_event="SUBMISSION_PUBLISHED",
                action_after_expiry="ARCHIVE",
                is_active=False,
                updated_by=self.admin,
            ),
        ]
        RetentionPolicy.objects.bulk_create(samples)

        self.assertEqual(RetentionPolicy.objects.count(), 3)
        self.assertFalse(RetentionPolicy.objects.filter(is_active=True).exists())
