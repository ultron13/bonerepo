from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class LoginRequest(BaseModel):
    email: EmailStr
    # Bounded because hashing it is the expensive step.
    password: str = Field(min_length=1, max_length=1024)
    # Only with a temporary password, which is refused without it: PASSWORD_CHANGE_REQUIRED.
    new_password: str | None = Field(default=None, max_length=1024, alias="newPassword")

    # The slug, for somebody whose address and password are the same in two. CONFLICT lists them.
    organization: str | None = Field(default=None, max_length=255)

    model_config = ConfigDict(populate_by_name=True)


class PasswordChange(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    current_password: str = Field(min_length=1, max_length=1024, alias="currentPassword")
    new_password: str = Field(max_length=1024, alias="newPassword")


# What somebody signs in with. PROVIDER is for whom the organisation's identity provider is the
# only way in.
SignsInWith = Literal["PASSWORD", "PROVIDER"]


class TokenResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    access_token: str = Field(serialization_alias="accessToken")
    token_type: str = Field(default="bearer", serialization_alias="tokenType")
    expires_in: int = Field(serialization_alias="expiresIn")


class MeResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: str
    email: str
    name: str
    org_role: str = Field(serialization_alias="orgRole")
    organization_id: str = Field(serialization_alias="organizationId")
    signs_in_with: SignsInWith = Field(serialization_alias="signsInWith")
