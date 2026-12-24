from pydantic import BaseModel, field_validator


class NonNullPatch(BaseModel):
    """PATCH schema for optional updates to non-nullable columns."""

    @field_validator("*")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Omit the field to leave its current value unchanged")
        return value
