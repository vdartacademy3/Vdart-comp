from pydantic import BaseModel, EmailStr, Field
from typing import Optional
from datetime import date
from ..models.user import EmployeeRole


class RegisterRequest(BaseModel):
    email: EmailStr
    username: str = Field(min_length=2, max_length=100)
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    employee_code: Optional[str] = Field(default=None, max_length=64)
    department: Optional[str] = "Engineering"
    designation: Optional[str] = Field(default=None, max_length=120)
    team: Optional[str] = Field(default=None, max_length=120)
    project: Optional[str] = Field(default=None, max_length=150)
    employment_status: Optional[str] = Field(default="Active", max_length=40)
    joining_date: Optional[date] = None
    phone: Optional[str] = Field(default=None, max_length=32)
    manager_id: Optional[int] = None
    attendance_status: Optional[str] = Field(default="Active", max_length=40)


class AdminCreateEmployeeRequest(RegisterRequest):
    role: Optional[EmployeeRole] = EmployeeRole.EMPLOYEE


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=128)
    expected_role: Optional[str] = Field(default=None, max_length=32)


class PasswordResetRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


class AdminResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=8, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    session_uuid: Optional[str] = None
    dashboard_target: str = "employee"
    employee_id: int
    employee_code: Optional[str] = None
    email: str
    username: str
    full_name: str
    role: EmployeeRole
    department: str
    team: Optional[str] = None
    project: Optional[str] = None
