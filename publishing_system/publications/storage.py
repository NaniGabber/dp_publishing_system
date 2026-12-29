from typing import Any

from django.core.files.storage import FileSystemStorage


class PrivateSubmissionStorage(FileSystemStorage):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    def url(self, name: str | None) -> str:
        raise ValueError("Private submission files have no public URLs.")
