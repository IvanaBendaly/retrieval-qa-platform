from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.schemas.extraction import SourceLocationValue


class ChunkingConfig(BaseModel):
    tokenizer_model_name: str = "text-embedding-3-small"
    target_token_count: int = Field(default=700, ge=1)
    max_token_count: int = Field(default=8191, ge=1)
    overlap_token_count: int = Field(default=100, ge=0)
    strategy: str = "structure_aware_token"
    strategy_version: str = "1.0"
    semantic_min_token_count: int = Field(default=120, ge=1)
    semantic_similarity_drop_threshold: float = Field(default=0.2, ge=0, le=2)

    @model_validator(mode="after")
    def validate_token_window(self):
        if self.target_token_count > self.max_token_count:
            raise ValueError("target_token_count cannot exceed max_token_count.")
        if self.overlap_token_count >= self.max_token_count:
            raise ValueError("overlap_token_count must be less than max_token_count.")
        return self


class TextChunk(BaseModel):
    text: str = Field(min_length=1)
    chunk_index: int = Field(ge=0)
    token_count: int = Field(ge=1)
    source_unit_ids: list[int] = Field(min_length=1)
    page_numbers: list[int] = Field(default_factory=list)
    section_titles: list[str] = Field(default_factory=list)
    section_path: list[str] = Field(default_factory=list)
    source_locations: list[dict[str, SourceLocationValue]] = Field(default_factory=list)
    unit_type: str = "chunk"
    document_category: str = "general"
    parent_id: str | None = None
    question: str | None = None
    original_text: str | None = None
    embedding_text: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    chunking_strategy: str
    chunking_strategy_version: str
    tokenizer_model_name: str
