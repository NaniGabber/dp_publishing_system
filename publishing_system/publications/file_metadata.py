from __future__ import annotations

from io import BytesIO
import posixpath
from typing import Any, cast
from xml.etree import ElementTree
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import UploadedFile
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import NameObject


MAX_ARCHIVE_CONTENT_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 2000
MAX_NESTED_ARCHIVE_DEPTH = 2
FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
RELATIONSHIPS_NAMESPACE = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES_NAMESPACE = "http://schemas.openxmlformats.org/package/2006/content-types"


def sanitize_submission_file(
    uploaded_file: UploadedFile[Any],
) -> ContentFile[bytes]:
    filename = uploaded_file.name
    if filename is None:
        raise ValidationError("The uploaded file must have a filename.")
    extension = filename.rsplit(".", 1)[-1].lower()
    content = uploaded_file.read()
    uploaded_file.seek(0)

    try:
        if extension == "pdf":
            content = _sanitize_pdf(content)
        elif extension == "docx":
            content = _sanitize_zip(content, remove_docx_metadata=True)
        elif extension == "zip":
            content = _sanitize_zip(content, remove_docx_metadata=False)
        else:
            raise ValidationError("This file type cannot be sanitized.")
    except (
        BadZipFile,
        ElementTree.ParseError,
        OSError,
        PdfReadError,
        RecursionError,
        RuntimeError,
        ValueError,
    ) as error:
        raise ValidationError(
            "The uploaded file is invalid or could not be sanitized."
        ) from error

    return ContentFile(content, name=filename)


def _sanitize_pdf(content: bytes) -> bytes:
    reader = PdfReader(BytesIO(content), strict=True)
    if reader.is_encrypted:
        raise ValidationError("Password-protected PDF files cannot be sanitized.")

    writer = PdfWriter(clone_from=reader)
    writer._info = None
    writer.root_object.pop(NameObject("/Metadata"), None)
    for page in writer.pages:
        page.pop(NameObject("/Metadata"), None)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def _sanitize_zip(
    content: bytes,
    *,
    remove_docx_metadata: bool,
    depth: int = 0,
) -> bytes:
    if depth > MAX_NESTED_ARCHIVE_DEPTH:
        raise ValidationError("The archive contains too many nested ZIP files.")

    output = BytesIO()
    with ZipFile(BytesIO(content), "r") as source:
        members = source.infolist()
        if remove_docx_metadata:
            required_parts = {"[Content_Types].xml", "word/document.xml"}
            if not required_parts.issubset({member.filename for member in members}):
                raise ValidationError("The uploaded DOCX file is invalid.")
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValidationError("The archive contains too many files.")
        if sum(member.file_size for member in members) > MAX_ARCHIVE_CONTENT_BYTES:
            raise ValidationError("The archive expands beyond the allowed size.")

        with ZipFile(output, "w", compression=ZIP_DEFLATED) as destination:
            for member in members:
                filename = member.filename
                normalized_name = filename.replace("\\", "/").lstrip("/")
                if remove_docx_metadata and normalized_name.lower().startswith(
                    "docprops/"
                ):
                    continue
                if member.is_dir():
                    data = b""
                else:
                    data = source.read(member)
                    if remove_docx_metadata and normalized_name == "_rels/.rels":
                        data = _remove_docx_metadata_relationships(data)
                    elif (
                        remove_docx_metadata
                        and normalized_name == "[Content_Types].xml"
                    ):
                        data = _remove_docx_metadata_content_types(data)
                    else:
                        data = _sanitize_archive_member(
                            filename,
                            data,
                            depth=depth,
                        )

                clean_member = ZipInfo(filename, date_time=FIXED_ZIP_TIMESTAMP)
                clean_member.compress_type = ZIP_DEFLATED
                clean_member.create_system = 0
                clean_member.external_attr = 0x10 if member.is_dir() else 0
                destination.writestr(clean_member, data)
            destination.comment = b""

    return output.getvalue()


def _sanitize_archive_member(filename: str, content: bytes, *, depth: int) -> bytes:
    extension = filename.rsplit(".", 1)[-1].lower()
    if extension == "pdf":
        return _sanitize_pdf(content)
    if extension == "docx":
        return _sanitize_zip(content, remove_docx_metadata=True, depth=depth + 1)
    if extension == "zip":
        return _sanitize_zip(content, remove_docx_metadata=False, depth=depth + 1)
    return content


def _remove_docx_metadata_relationships(content: bytes) -> bytes:
    ElementTree.register_namespace("", RELATIONSHIPS_NAMESPACE)
    root = ElementTree.fromstring(content)
    for relationship in list(root):
        target = relationship.attrib.get("Target", "").replace("\\", "/")
        target_path = posixpath.normpath(target).lstrip("/")
        relationship_type = relationship.attrib.get("Type", "").lower()
        if target_path.startswith("docprops/") or any(
            marker in relationship_type
            for marker in (
                "metadata/core-properties",
                "extended-properties",
                "custom-properties",
            )
        ):
            root.remove(relationship)
    return cast(
        bytes,
        ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
    )


def _remove_docx_metadata_content_types(content: bytes) -> bytes:
    namespace = f"{{{CONTENT_TYPES_NAMESPACE}}}"
    ElementTree.register_namespace("", CONTENT_TYPES_NAMESPACE)
    root = ElementTree.fromstring(content)
    for override in list(root.findall(f"{namespace}Override")):
        if override.attrib.get("PartName", "").lower().startswith("/docprops/"):
            root.remove(override)
    return cast(
        bytes,
        ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
    )
