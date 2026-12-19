"""Pydantic schemas for the 11 required metadata fields."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

METADATA_FIELDS = [
    "Department Name",
    "Sub Department Name",
    "Folder Name",
    "FILE NAME",
    "File No",
    "Keyword",
    "Year",
    "additional key words",
    "Category Name",
    "Page No",
    "RECORD NO",
]

_NULLISH = {
    "",
    "none",
    "null",
    "n/a",
    "na",
    "unknown",
    "not available",
    "not found",
    "not specified",
    "-",
    "—",
    "nil",
}


def _clean_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    cleaned = " ".join(value.split()).strip()
    if not cleaned or cleaned.casefold() in _NULLISH:
        return None
    return cleaned


class MetadataRecord(BaseModel):
    """Exactly 11 metadata fields returned by the API."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    department_name: str | None = Field(default=None, alias="Department Name")
    sub_department_name: str | None = Field(default=None, alias="Sub Department Name")
    folder_name: str | None = Field(default=None, alias="Folder Name")
    file_name: str | None = Field(default=None, alias="FILE NAME")
    file_no: str | None = Field(default=None, alias="File No")
    keyword: str | None = Field(default=None, alias="Keyword")
    year: str | None = Field(default=None, alias="Year")
    additional_key_words: str | None = Field(default=None, alias="additional key words")
    category_name: str | None = Field(default=None, alias="Category Name")
    page_no: int | None = Field(default=None, alias="Page No")
    record_no: str | None = Field(default=None, alias="RECORD NO")

    @field_validator(
        "department_name",
        "sub_department_name",
        "folder_name",
        "file_name",
        "file_no",
        "keyword",
        "year",
        "additional_key_words",
        "category_name",
        "record_no",
        mode="before",
    )
    @classmethod
    def clean_strings(cls, value: Any) -> str | None:
        return _clean_optional_str(value)

    @field_validator("page_no", mode="before")
    @classmethod
    def clean_page_no(cls, value: Any) -> int | None:
        if value is None or value == "":
            return None
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    @model_validator(mode="after")
    def normalize_hierarchy(self) -> MetadataRecord:
        if (
            self.department_name
            and self.sub_department_name
            and self.department_name.casefold() == self.sub_department_name.casefold()
        ):
            self.sub_department_name = None
        return self

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "Department Name": self.department_name,
            "Sub Department Name": self.sub_department_name,
            "Folder Name": self.folder_name,
            "FILE NAME": self.file_name,
            "File No": self.file_no,
            "Keyword": self.keyword,
            "Year": self.year,
            "additional key words": self.additional_key_words,
            "Category Name": self.category_name,
            "Page No": self.page_no,
            "RECORD NO": self.record_no,
        }


class FieldReviewFlags(BaseModel):
    """Internal review flags — not exposed in the public API response."""

    conflicting_file_numbers: bool = False
    conflicting_years: bool = False
    weak_department_evidence: bool = False
    weak_category_evidence: bool = False
    unreadable_pages: list[int] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
