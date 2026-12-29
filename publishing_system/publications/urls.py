from django.urls import path

from . import views

urlpatterns = [
    path("submissions/", views.submission_list, name="submission_list"),
    path("submissions/new/", views.submission_create, name="submission_create"),
    path(
        "submissions/<int:submission_id>/",
        views.submission_detail,
        name="submission_detail",
    ),
    path(
        "submissions/<int:submission_id>/revisions/new/",
        views.revision_submit,
        name="revision_submit",
    ),
    path(
        "submissions/<int:submission_id>/reviewers/invite/",
        views.assign_reviewer_view,
        name="assign_reviewer",
    ),
    path(
        "submissions/<int:submission_id>/decision/",
        views.editorial_decision,
        name="editorial_decision",
    ),
    path(
        "submissions/<int:submission_id>/intake-status/",
        views.submission_intake_status,
        name="submission_intake_status",
    ),
    path(
        "submission-files/<int:file_id>/download/",
        views.submission_file_download,
        name="submission_file_download",
    ),
    path(
        "review-assignments/",
        views.review_assignments,
        name="review_assignments",
    ),
    path(
        "review-assignments/<int:assignment_id>/review/",
        views.review_submit,
        name="review_submit",
    ),
    path(
        "review-assignments/<int:assignment_id>/<str:token>/",
        views.review_invitation,
        name="review_invitation",
    ),
    path(
        "issues/<int:issue_id>/publish/",
        views.publish_issue_view,
        name="publish_issue",
    ),
    path("issues/", views.published_issues, name="published_issues"),
    path("editor/issues/", views.issue_list, name="issue_list"),
    path("editor/issues/new/", views.issue_create, name="issue_create"),
    path(
        "editor/issues/<int:issue_id>/edit/",
        views.issue_edit,
        name="issue_edit",
    ),
    path(
        "editor/issues/<int:issue_id>/contents/",
        views.issue_contents,
        name="issue_contents",
    ),
    path(
        "submissions/export.csv", views.export_submissions_csv, name="submission_export"
    ),
    path("api/public/issues/", views.public_issues_api, name="public_issues_api"),
    path(
        "api/public/issues/<int:issue_id>/",
        views.public_issue_api,
        name="public_issue_api",
    ),
    path(
        "privacy/data-export.json",
        views.personal_data_export,
        name="personal_data_export",
    ),
    path(
        "privacy/erasure-request/",
        views.privacy_erasure_request,
        name="privacy_erasure_request",
    ),
]
