from pydantic import BaseModel, EmailStr, Field
from typing import Optional
from datetime import date, datetime
from ..models.user import EmployeeRole

class EmployeeResponse(BaseModel):
    id: int
    email: EmailStr
    username: str
    full_name: str
    role: EmployeeRole
    dashboard_target: Optional[str] = None
    employee_code: Optional[str] = None
    department: str
    designation: Optional[str] = None
    team: Optional[str] = None
    project: Optional[str] = None
    employment_status: Optional[str] = "Active"
    joining_date: Optional[date] = None
    phone: Optional[str] = None
    department_id: Optional[int] = None
    team_id: Optional[int] = None
    manager_id: Optional[int] = None
    attendance_status: Optional[str] = None
    last_activity: Optional[datetime] = None
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True

class EmployeeUpdate(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    employee_code: Optional[str] = Field(default=None, max_length=64)
    department: Optional[str] = Field(default=None, max_length=100)
    designation: Optional[str] = Field(default=None, max_length=120)
    team: Optional[str] = Field(default=None, max_length=120)
    project: Optional[str] = Field(default=None, max_length=150)
    employment_status: Optional[str] = Field(default=None, max_length=40)
    joining_date: Optional[date] = None
    phone: Optional[str] = Field(default=None, max_length=32)
    manager_id: Optional[int] = None
    attendance_status: Optional[str] = Field(default=None, max_length=40)
    role: Optional[EmployeeRole] = None
    is_active: Optional[bool] = None
