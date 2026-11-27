from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1, description="Username or email")
    password: str = Field(..., min_length=1)


class UserOut(BaseModel):
    id: str
    username: str
    email: str
    full_name: str
    roles: list[str]


class LoginResponse(BaseModel):
    user: UserOut
    access_token: str
    token_type: str = "bearer"

