from pydantic import BaseModel, Field

SourceLocationValue = str | int | float | bool | None


class ExtractedTextUnit(BaseModel):

    text: str = Field(min_length=1)
    unit_index: int = Field(ge=0)
    page_number: int | None = Field(default=None, ge=1)
    section_title: str | None = None
    unit_type: str = "paragraph"
    source_location: dict[str, SourceLocationValue] = Field(default_factory=dict)


class ExtractionResult(BaseModel):

    document_type: str
    units: list[ExtractedTextUnit] = Field(min_length=1)
    title: str | None = None
    author: str | None = None
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n\n".join(unit.text for unit in self.units)
