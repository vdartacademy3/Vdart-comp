import React, { useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';
import { useAuthStore } from '../stores/authStore';
import {
  Users,
  UserPlus,
  Shield,
  Key,
  AlertCircle,
  CheckCircle2,
  RefreshCw,
  Search,
  BadgeCheck,
  Briefcase,
  FolderKanban,
  Clock,
  Pencil,
  Download,
  Eye,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  X,
} from 'lucide-react';

interface EmployeeRecord {
  id: number;
  employee_code?: string | null;
  email: string;
  username: string;
  full_name: string;
  role: 'SUPER_ADMIN' | 'ADMIN' | 'HR' | 'EMPLOYEE';
  department?: string | null;
  designation?: string | null;
  team?: string | null;
  project?: string | null;
  attendance_status?: string | null;
  employment_status?: string | null;
  joining_date?: string | null;
  phone?: string | null;
  department_id?: number | null;
  team_id?: number | null;
  manager_id?: number | null;
  last_activity?: string | null;
  is_active: boolean;
  created_at: string;
}

const ATTENDANCE_OPTIONS = ['Present', 'Remote', 'In Meeting', 'On Leave', 'Active', 'Late', 'Absent'];
const EMPLOYMENT_STATUS_OPTIONS = ['Active', 'Inactive', 'On Leave', 'Probation', 'Terminated'];

function formatLastActivity(iso?: string | null): string {
  if (!iso) return 'No activity recorded';
  try {
    return new Date(iso).toLocaleString([], {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return 'No activity recorded';
  }
}

export const EmployeeManagementModule: React.FC = () => {
  const { employee: currentUser } = useAuthStore();
  const isSuperAdmin = currentUser?.role === 'SUPER_ADMIN';
  const isAdminOnly = currentUser?.role === 'ADMIN' || isSuperAdmin;
  const isAdmin =
    currentUser?.role === 'HR' ||
    currentUser?.role === 'ADMIN' ||
    isSuperAdmin;

  const [employees, setEmployees] = useState<EmployeeRecord[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(15);
  const [facets, setFacets] = useState<{
    departments: string[];
    designations: string[];
    teams: string[];
    projects: string[];
    employment_statuses: string[];
  }>({
    departments: [],
    designations: [],
    teams: [],
    projects: [],
    employment_statuses: [],
  });
  const [loading, setLoading] = useState(false);
  const requestSeqRef = React.useRef(0);
  const [error, setError] = useState<string | null>(null);
  const [modalError, setModalError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [searchTerm, setSearchTerm] = useState('');
  const [employeeCodeFilter, setEmployeeCodeFilter] = useState('');
  const [departmentFilter, setDepartmentFilter] = useState<string>('all');
  const [designationFilter, setDesignationFilter] = useState<string>('all');
  const [teamFilter, setTeamFilter] = useState<string>('all');
  const [projectFilter, setProjectFilter] = useState<string>('all');
  const [roleFilter, setRoleFilter] = useState<string>('all');
  const [employmentStatusFilter, setEmploymentStatusFilter] = useState<string>('all');
  const [attendanceFilter, setAttendanceFilter] = useState<string>('all');
  const [joiningFrom, setJoiningFrom] = useState('');
  const [joiningTo, setJoiningTo] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [sortBy, setSortBy] = useState('created_at');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');

  const [profileTarget, setProfileTarget] = useState<any | null>(null);
  const [profileLoading, setProfileLoading] = useState(false);

  const [showAddModal, setShowAddModal] = useState(false);
  const [newForm, setNewForm] = useState({
    email: '',
    username: '',
    full_name: '',
    password: '',
    role: 'EMPLOYEE',
    employee_code: '',
    department: '',
    designation: '',
    team: '',
    project: '',
    employment_status: 'Active',
    joining_date: '',
    phone: '',
    attendance_status: 'Present',
  });

  const [editTarget, setEditTarget] = useState<EmployeeRecord | null>(null);
  const [editForm, setEditForm] = useState({
    full_name: '',
    employee_code: '',
    department: '',
    designation: '',
    team: '',
    project: '',
    employment_status: 'Active',
    joining_date: '',
    phone: '',
    attendance_status: 'Present',
  });

  const [resetTargetId, setResetTargetId] = useState<number | null>(null);
  const [newPassword, setNewPassword] = useState('');

  const buildFilterQuery = (includePagination = true) => {
    const params = new URLSearchParams();
    if (searchTerm.trim()) params.set('search', searchTerm.trim());
    if (employeeCodeFilter.trim()) params.set('employee_code', employeeCodeFilter.trim());
    if (departmentFilter !== 'all') params.set('department', departmentFilter);
    if (designationFilter !== 'all') params.set('designation', designationFilter);
    if (teamFilter !== 'all') params.set('team', teamFilter);
    if (projectFilter !== 'all') params.set('project', projectFilter);
    if (roleFilter !== 'all') params.set('role', roleFilter);
    if (employmentStatusFilter !== 'all') params.set('employment_status', employmentStatusFilter);
    if (attendanceFilter !== 'all') params.set('attendance_status', attendanceFilter);
    if (joiningFrom) params.set('joining_from', joiningFrom);
    if (joiningTo) params.set('joining_to', joiningTo);
    if (dateFrom) params.set('date_from', dateFrom);
    if (dateTo) params.set('date_to', dateTo);
    params.set('sort_by', sortBy);
    params.set('sort_dir', sortDir);
    if (includePagination) {
      params.set('page', String(page));
      params.set('page_size', String(pageSize));
    }
    return params.toString();
  };

  const fetchEmployees = async () => {
    if (!isAdmin) return;
    const seq = ++requestSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const qs = buildFilterQuery(true);
      const data = await apiClient.get(`/employees/directory?${qs}`);
      if (seq !== requestSeqRef.current) return;
      setEmployees(Array.isArray(data?.items) ? data.items : []);
      setTotalCount(Number(data?.pagination?.total_items ?? data?.total ?? 0));
      setTotalPages(Math.max(1, Number(data?.pagination?.total_pages ?? data?.total_pages ?? 1)));
      if (data?.facets) {
        setFacets({
          departments: data.facets.departments || [],
          designations: data.facets.designations || [],
          teams: data.facets.teams || [],
          projects: data.facets.projects || [],
          employment_statuses: data.facets.employment_statuses || [],
        });
      }
    } catch (err: any) {
      if (seq === requestSeqRef.current) {
        setError(err.message || 'Failed to fetch employees');
      }
    } finally {
      if (seq === requestSeqRef.current) {
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    if (isAdmin) {
      fetchEmployees();
    }
  }, [
    isAdmin,
    page,
    sortBy,
    sortDir,
    searchTerm,
    employeeCodeFilter,
    departmentFilter,
    designationFilter,
    teamFilter,
    projectFilter,
    roleFilter,
    employmentStatusFilter,
    attendanceFilter,
    joiningFrom,
    joiningTo,
    dateFrom,
    dateTo,
  ]);

  const handleExportCsv = async () => {
    setError(null);
    try {
      const qs = buildFilterQuery(false);
      await apiClient.downloadFile(`/employees/export?${qs}`, 'employees-export.csv');
      setSuccess('Authorized employee directory exported to CSV.');
      setTimeout(() => setSuccess(null), 2500);
    } catch (err: any) {
      setError(err.message || 'Failed to export employee CSV');
    }
  };

  const handleViewProfile = async (empId: number) => {
    setProfileLoading(true);
    setError(null);
    try {
      const data = await apiClient.get(`/employees/${empId}/profile`);
      setProfileTarget(data);
    } catch (err: any) {
      setError(err.message || 'Failed to load employee profile');
    } finally {
      setProfileLoading(false);
    }
  };

  const handleCreateEmployee = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setModalError(null);
    try {
      await apiClient.post('/employees', {
        ...newForm,
        employee_code: newForm.employee_code.trim() || null,
        department: newForm.department.trim() || null,
        designation: newForm.designation.trim() || null,
        team: newForm.team.trim() || null,
        project: newForm.project.trim() || null,
        joining_date: newForm.joining_date || null,
        phone: newForm.phone.trim() || null,
      });
      setSuccess(`Employee "${newForm.full_name}" registered successfully.`);
      setShowAddModal(false);
      setModalError(null);
      setNewForm({
        email: '',
        username: '',
        full_name: '',
        password: '',
        role: 'EMPLOYEE',
        employee_code: '',
        department: '',
        designation: '',
        team: '',
        project: '',
        employment_status: 'Active',
        joining_date: '',
        phone: '',
        attendance_status: 'Present',
      });
      fetchEmployees();
      setTimeout(() => setSuccess(null), 3000);
    } catch (err: any) {
      setModalError(err.message || 'Failed to create employee');
    }
  };

  const openEditModal = (emp: EmployeeRecord) => {
    setModalError(null);
    setEditTarget(emp);
    setEditForm({
      full_name: emp.full_name || '',
      employee_code: emp.employee_code || '',
      department: emp.department || '',
      designation: emp.designation || '',
      team: emp.team || '',
      project: emp.project || '',
      employment_status: emp.employment_status || 'Active',
      joining_date: emp.joining_date || '',
      phone: emp.phone || '',
      attendance_status: emp.attendance_status || 'Active',
    });
  };

  const handleUpdateEmployee = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editTarget) return;
    setError(null);
    setModalError(null);
    try {
      await apiClient.put(`/employees/${editTarget.id}`, {
        full_name: editForm.full_name.trim(),
        employee_code: editForm.employee_code.trim(),
        department: editForm.department.trim(),
        designation: editForm.designation.trim(),
        team: editForm.team.trim(),
        project: editForm.project.trim(),
        employment_status: editForm.employment_status,
        joining_date: editForm.joining_date || null,
        phone: editForm.phone.trim() || null,
        attendance_status: editForm.attendance_status,
      });
      setSuccess(`Updated employee record for "${editForm.full_name}".`);
      setEditTarget(null);
      setModalError(null);
      fetchEmployees();
      setTimeout(() => setSuccess(null), 3000);
    } catch (err: any) {
      setModalError(err.message || 'Failed to update employee');
    }
  };

  const handleDeleteEmployee = async (emp: EmployeeRecord) => {
    if (!window.confirm(`Archive or delete "${emp.full_name}"? Historical attendance and wellbeing records are preserved.`)) {
      return;
    }
    setError(null);
    try {
      const res = await apiClient.delete(`/employees/${emp.id}`);
      setSuccess(res?.message || `Processed removal for "${emp.full_name}".`);
      fetchEmployees();
      setTimeout(() => setSuccess(null), 3000);
    } catch (err: any) {
      setError(err.message || 'Failed to delete employee');
    }
  };

  const handleToggleStatus = async (emp: EmployeeRecord) => {
    if (emp.is_active && !window.confirm(`Deactivate "${emp.full_name}"? Their active sessions will be blocked from signing in.`)) {
      return;
    }
    try {
      await apiClient.put(`/employees/${emp.id}`, {
        is_active: !emp.is_active,
      });
      fetchEmployees();
      setSuccess('Employee account status updated.');
      setTimeout(() => setSuccess(null), 2500);
    } catch (err: any) {
      setError(err.message || 'Failed to update employee status');
    }
  };

  const handleResetPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resetTargetId || !newPassword) return;
    setModalError(null);
    try {
      await apiClient.post(`/employees/${resetTargetId}/reset-password`, {
        new_password: newPassword,
      });
      setSuccess('Password updated successfully.');
      setResetTargetId(null);
      setModalError(null);
      setNewPassword('');
      setTimeout(() => setSuccess(null), 2500);
    } catch (err: any) {
      setModalError(err.message || 'Failed to reset password');
    }
  };

  if (!isAdmin) {
    return (
      <div className="p-8 rounded-xl bg-white border border-slate-200 text-center space-y-3 shadow-sm">
        <div className="inline-flex p-3 rounded-full bg-amber-50 border border-amber-200 text-amber-600">
          <Shield className="w-7 h-7" />
        </div>
        <h3 className="text-base font-bold text-[#172B4D]">Administrator Access Required</h3>
        <p className="text-xs text-[#64748B] max-w-md mx-auto">
          The employee directory and allocation module is restricted to Administrators and Super Admins.
        </p>
      </div>
    );
  }

  const departmentOptions = facets.departments;
  const designationOptions = facets.designations;
  const teamOptions = facets.teams;
  const projectOptions = facets.projects;

  const resetFilters = () => {
    setSearchTerm('');
    setEmployeeCodeFilter('');
    setDepartmentFilter('all');
    setDesignationFilter('all');
    setTeamFilter('all');
    setProjectFilter('all');
    setRoleFilter('all');
    setEmploymentStatusFilter('all');
    setAttendanceFilter('all');
    setJoiningFrom('');
    setJoiningTo('');
    setDateFrom('');
    setDateTo('');
    setPage(1);
  };

  const attendanceBadgeClass = (status?: string | null) => {
    const s = (status || '').toLowerCase();
    if (s === 'present' || s === 'active') return 'bg-emerald-50 text-emerald-700 border-emerald-200';
    if (s === 'remote') return 'bg-[#EAF3FF] text-[#1769D2] border-[#1769D2]/20';
    if (s === 'in meeting') return 'bg-amber-50 text-amber-700 border-amber-200';
    if (s === 'on leave') return 'bg-slate-100 text-[#64748B] border-slate-200';
    return 'bg-slate-100 text-[#64748B] border-slate-200';
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold text-[#172B4D] flex items-center gap-2">
            <Users className="w-5 h-5 text-[#1769D2]" /> Employee Directory & Allocation
          </h2>
          <p className="text-xs text-[#64748B]">
            Search and manage employees by Employee ID, team, project assignment, and attendance status.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={handleExportCsv}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-[#172B4D] font-semibold text-xs transition-colors shadow-sm"
            title="Export authorized filtered records as CSV"
          >
            <Download className="w-3.5 h-3.5 text-[#1769D2]" /> Export CSV
          </button>
          <button
            onClick={() => setShowAddModal(true)}
            className="flex items-center gap-2 px-3.5 py-2 rounded-lg bg-[#1769D2] hover:bg-[#1255AC] text-white font-semibold text-xs transition-colors shadow-sm"
          >
            <UserPlus className="w-4 h-4" /> Add Employee
          </button>
          <button
            onClick={fetchEmployees}
            disabled={loading}
            className="p-2 rounded-lg bg-white border border-slate-200 hover:bg-slate-50 text-[#64748B]"
            title="Refresh Employee Directory"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {success && (
        <div className="flex items-center gap-2 p-3 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs">
          <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-600" />
          <span>{success}</span>
        </div>
      )}
      {error && (
        <div className="flex items-center gap-2 p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 text-xs">
          <AlertCircle className="w-4 h-4 shrink-0 text-red-600" />
          <span>{error}</span>
        </div>
      )}

      <div className="p-3.5 rounded-xl bg-white border border-slate-200 shadow-sm space-y-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[210px]">
            <Search className="w-4 h-4 text-[#64748B] absolute left-3 top-2.5" />
            <input
              type="text"
              value={searchTerm}
              onChange={(e) => { setSearchTerm(e.target.value); setPage(1); }}
              placeholder="Search name, username, email, dept, designation..."
              className="w-full pl-9 pr-3 py-2 rounded-lg bg-slate-50 border border-slate-200 focus:border-[#1769D2] text-xs text-[#172B4D] outline-none"
            />
          </div>
          <input
            type="text"
            value={employeeCodeFilter}
            onChange={(e) => { setEmployeeCodeFilter(e.target.value); setPage(1); }}
            placeholder="Employee ID (e.g. VD-101)"
            aria-label="Filter by Employee ID"
            className="w-40 px-2.5 py-2 rounded-lg bg-slate-50 border border-slate-200 focus:border-[#1769D2] text-xs font-mono text-[#172B4D] outline-none"
          />
          <select
            value={departmentFilter}
            onChange={(e) => { setDepartmentFilter(e.target.value); setPage(1); }}
            aria-label="Filter by Department"
            className="px-2.5 py-2 rounded-lg bg-slate-50 border border-slate-200 text-xs text-[#172B4D] outline-none"
          >
            <option value="all">All Departments</option>
            {departmentOptions.map((opt) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
          <select
            value={designationFilter}
            onChange={(e) => { setDesignationFilter(e.target.value); setPage(1); }}
            aria-label="Filter by Designation"
            className="px-2.5 py-2 rounded-lg bg-slate-50 border border-slate-200 text-xs text-[#172B4D] outline-none"
          >
            <option value="all">All Designations</option>
            {designationOptions.map((opt) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
          <select
            value={teamFilter}
            onChange={(e) => { setTeamFilter(e.target.value); setPage(1); }}
            aria-label="Filter by Team"
            className="px-2.5 py-2 rounded-lg bg-slate-50 border border-slate-200 text-xs text-[#172B4D] outline-none"
          >
            <option value="all">All Teams</option>
            {teamOptions.map((opt) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={employmentStatusFilter}
            onChange={(e) => { setEmploymentStatusFilter(e.target.value); setPage(1); }}
            aria-label="Filter by Employment Status"
            className="px-2.5 py-1.5 rounded-lg bg-slate-50 border border-slate-200 text-xs text-[#172B4D] outline-none"
          >
            <option value="all">All Employment Statuses</option>
            {EMPLOYMENT_STATUS_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
          <select
            value={attendanceFilter}
            onChange={(e) => { setAttendanceFilter(e.target.value); setPage(1); }}
            aria-label="Filter by Attendance Status"
            className="px-2.5 py-1.5 rounded-lg bg-slate-50 border border-slate-200 text-xs text-[#172B4D] outline-none"
          >
            <option value="all">All Attendance Statuses</option>
            {ATTENDANCE_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
          <select
            value={roleFilter}
            onChange={(e) => { setRoleFilter(e.target.value); setPage(1); }}
            aria-label="Filter by Role"
            className="px-2.5 py-1.5 rounded-lg bg-slate-50 border border-slate-200 text-xs text-[#172B4D] outline-none"
          >
            <option value="all">All Roles</option>
            <option value="EMPLOYEE">EMPLOYEE</option>
            <option value="HR">HR</option>
            <option value="ADMIN">ADMIN</option>
            <option value="SUPER_ADMIN">SUPER_ADMIN</option>
          </select>
          <div className="flex items-center gap-1 text-[11px] text-[#64748B]">
            <span>Joined:</span>
            <input
              type="date"
              value={joiningFrom}
              onChange={(e) => { setJoiningFrom(e.target.value); setPage(1); }}
              className="px-2 py-1 rounded bg-slate-50 border border-slate-200 text-[11px] text-[#172B4D]"
              title="Joining Date From"
            />
            <span>-</span>
            <input
              type="date"
              value={joiningTo}
              onChange={(e) => { setJoiningTo(e.target.value); setPage(1); }}
              className="px-2 py-1 rounded bg-slate-50 border border-slate-200 text-[11px] text-[#172B4D]"
              title="Joining Date To"
            />
          </div>
          <div className="flex items-center gap-1 text-[11px] text-[#64748B]">
            <span>Range:</span>
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => { setDateFrom(e.target.value); setPage(1); }}
              className="px-2 py-1 rounded bg-slate-50 border border-slate-200 text-[11px] text-[#172B4D]"
              title="Date Range From"
            />
            <span>-</span>
            <input
              type="date"
              value={dateTo}
              onChange={(e) => { setDateTo(e.target.value); setPage(1); }}
              className="px-2 py-1 rounded bg-slate-50 border border-slate-200 text-[11px] text-[#172B4D]"
              title="Date Range To"
            />
          </div>
          <div className="flex items-center gap-1 ml-auto">
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              aria-label="Sort By"
              className="px-2 py-1.5 rounded-lg bg-slate-50 border border-slate-200 text-[11px] text-[#172B4D]"
            >
              <option value="created_at">Sort: Created</option>
              <option value="full_name">Sort: Name</option>
              <option value="employee_code">Sort: Emp ID</option>
              <option value="department">Sort: Department</option>
              <option value="team">Sort: Team</option>
              <option value="joining_date">Sort: Joining Date</option>
              <option value="last_activity">Sort: Activity</option>
            </select>
            <button
              onClick={() => setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))}
              className="px-2 py-1.5 rounded-lg bg-slate-50 border border-slate-200 text-[11px] text-[#172B4D] hover:bg-slate-100 inline-flex items-center gap-1"
              title="Toggle sort direction"
            >
              <ArrowUpDown className="w-3 h-3" /> {sortDir.toUpperCase()}
            </button>
            <button
              onClick={resetFilters}
              className="px-2 py-1.5 rounded-lg text-[11px] text-[#64748B] hover:text-[#172B4D]"
            >
              Reset
            </button>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-[#64748B] uppercase tracking-wider text-[10px] border-b border-slate-200">
              <tr>
                <th className="p-3.5">Employee Name</th>
                <th className="p-3.5">Employee ID</th>
                <th className="p-3.5">Dept / Role</th>
                <th className="p-3.5">Team / Project</th>
                <th className="p-3.5">Status</th>
                <th className="p-3.5">Joined / Activity</th>
                <th className="p-3.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {employees.map((emp) => (
                <tr key={emp.id} className="hover:bg-[#EAF3FF]/40 transition-colors">
                  <td className="p-3.5">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-[#172B4D]">{emp.full_name}</span>
                      <span
                        className={`px-1.5 py-0.5 rounded text-[9px] font-bold uppercase border ${
                          emp.role === 'SUPER_ADMIN'
                            ? 'bg-indigo-50 text-indigo-700 border-indigo-200'
                            : emp.role === 'ADMIN'
                            ? 'bg-[#EAF3FF] text-[#1769D2] border-[#1769D2]/20'
                            : emp.role === 'HR'
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-slate-100 text-[#64748B] border-slate-200'
                        }`}
                      >
                        {emp.role}
                      </span>
                    </div>
                    <div className="text-[11px] text-[#64748B]">
                      {emp.email} (@{emp.username})
                    </div>
                  </td>
                  <td className="p-3.5">
                    {emp.employee_code ? (
                      <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-[#EAF3FF] text-[#1769D2] border border-[#1769D2]/20 font-mono text-[11px] font-semibold">
                        <BadgeCheck className="w-3.5 h-3.5" />
                        {emp.employee_code}
                      </span>
                    ) : (
                      <span className="text-[11px] text-[#64748B] italic">Not Assigned</span>
                    )}
                  </td>
                  <td className="p-3.5 text-[#172B4D]">
                    <div className="font-medium">{emp.department || '—'}</div>
                    <div className="text-[11px] text-[#64748B]">{emp.designation || '—'}</div>
                  </td>
                  <td className="p-3.5 text-[#172B4D]">
                    <div className="inline-flex items-center gap-1.5">
                      <Briefcase className="w-3.5 h-3.5 text-[#64748B]" />
                      {emp.team || '—'}
                    </div>
                    <div className="text-[11px] text-[#64748B] flex items-center gap-1">
                      <FolderKanban className="w-3 h-3 text-[#1769D2]" />
                      {emp.project || '—'}
                    </div>
                  </td>
                  <td className="p-3.5">
                    <div className="flex flex-wrap items-center gap-1">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${attendanceBadgeClass(
                          emp.attendance_status
                        )}`}
                      >
                        {emp.attendance_status || 'Unrecorded'}
                      </span>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-100 text-[#172B4D] border border-slate-200">
                        {emp.employment_status || (emp.is_active ? 'Active' : 'Inactive')}
                      </span>
                    </div>
                  </td>
                  <td className="p-3.5 text-[#64748B] text-[11px]">
                    <div>{emp.joining_date ? `Joined ${emp.joining_date}` : 'No join date'}</div>
                    <span className="inline-flex items-center gap-1">
                      <Clock className="w-3 h-3" />
                      {formatLastActivity(emp.last_activity)}
                    </span>
                  </td>
                  <td className="p-2.5 text-right">
                    <div className="flex flex-wrap justify-end gap-1">
                      <button
                        onClick={() => handleViewProfile(emp.id)}
                        className="px-2 py-1 rounded-md bg-slate-100 hover:bg-slate-200 text-[#172B4D] text-[11px] font-medium transition-colors"
                        title="View full profile"
                      >
                        <Eye className="w-3 h-3 inline mr-1" />
                        Profile
                      </button>
                      <button
                        onClick={() => openEditModal(emp)}
                        className="px-2 py-1 rounded-md bg-[#EAF3FF] hover:bg-[#1769D2] text-[#1769D2] hover:text-white text-[11px] font-medium transition-colors"
                      >
                        <Pencil className="w-3 h-3 inline mr-1" />
                        Edit
                      </button>
                      <button
                        onClick={() => { setModalError(null); setResetTargetId(emp.id); }}
                        className="px-2 py-1 rounded-md bg-slate-100 hover:bg-slate-200 text-[#172B4D] text-[11px] font-medium transition-colors"
                      >
                        <Key className="w-3 h-3 inline mr-1 text-amber-600" />
                        Key
                      </button>
                      <button
                        onClick={() => handleToggleStatus(emp)}
                        className={`px-2 py-1 rounded-md text-[11px] font-medium transition-colors border ${
                          emp.is_active
                            ? 'bg-red-50 hover:bg-red-100 text-red-700 border-red-200'
                            : 'bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border-emerald-200'
                        }`}
                      >
                        {emp.is_active ? 'Suspend' : 'Activate'}
                      </button>
                      {isSuperAdmin && emp.id !== currentUser?.id && (
                        <button
                          onClick={() => handleDeleteEmployee(emp)}
                          className="px-2 py-1 rounded-md bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 text-[11px] font-medium transition-colors"
                        >
                          Remove
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
              {employees.length === 0 && !loading && (
                <tr>
                  <td colSpan={7} className="p-6 text-center text-[#64748B]">
                    No employees matching your filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <div className="flex items-center justify-between px-4 py-2.5 bg-slate-50 border-t border-slate-200 text-xs text-[#64748B]">
          <span>
            Showing {employees.length} items (Total {totalCount}) — Page {page} of {totalPages}
          </span>
          <div className="flex items-center gap-1.5">
            <button
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="px-2.5 py-1 rounded border border-slate-200 bg-white disabled:opacity-40 inline-flex items-center gap-1 text-[#172B4D]"
            >
              <ChevronLeft className="w-3.5 h-3.5" /> Prev
            </button>
            <button
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="px-2.5 py-1 rounded border border-slate-200 bg-white disabled:opacity-40 inline-flex items-center gap-1 text-[#172B4D]"
            >
              Next <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {showAddModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-xs p-4">
          <div className="w-full max-w-lg bg-white border border-slate-200 rounded-xl p-6 space-y-4 shadow-xl">
            <h3 className="text-base font-bold text-[#172B4D] flex items-center gap-2">
              <UserPlus className="w-5 h-5 text-[#1769D2]" /> Register Employee
            </h3>
            <p className="text-xs text-[#64748B]">
              Create an isolated employee account with stored organizational Employee ID, team, and project allocation.
            </p>
            {modalError && (
              <div className="p-2.5 rounded-lg bg-red-50 border border-red-200 text-red-700 text-xs flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{modalError}</span>
              </div>
            )}

            <form onSubmit={handleCreateEmployee} className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Full Name</label>
                  <input
                    type="text"
                    required
                    value={newForm.full_name}
                    onChange={(e) => setNewForm({ ...newForm, full_name: e.target.value })}
                    placeholder="e.g. Priyan Kumar"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Employee ID</label>
                  <input
                    type="text"
                    value={newForm.employee_code}
                    onChange={(e) => setNewForm({ ...newForm, employee_code: e.target.value })}
                    placeholder="e.g. VD-1042"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs font-mono text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Username</label>
                  <input
                    type="text"
                    required
                    value={newForm.username}
                    onChange={(e) => setNewForm({ ...newForm, username: e.target.value })}
                    placeholder="priyan.k"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Email Address</label>
                  <input
                    type="email"
                    required
                    value={newForm.email}
                    onChange={(e) => setNewForm({ ...newForm, email: e.target.value })}
                    placeholder="priyan@company.com"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Department</label>
                  <input
                    type="text"
                    value={newForm.department}
                    onChange={(e) => setNewForm({ ...newForm, department: e.target.value })}
                    placeholder="e.g. Engineering"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Designation</label>
                  <input
                    type="text"
                    value={newForm.designation}
                    onChange={(e) => setNewForm({ ...newForm, designation: e.target.value })}
                    placeholder="e.g. Senior Engineer"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Team</label>
                  <input
                    type="text"
                    value={newForm.team}
                    onChange={(e) => setNewForm({ ...newForm, team: e.target.value })}
                    placeholder="e.g. Platform AI"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Project</label>
                  <input
                    type="text"
                    value={newForm.project}
                    onChange={(e) => setNewForm({ ...newForm, project: e.target.value })}
                    placeholder="e.g. VCamp v3"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Employment Status</label>
                  <select
                    value={newForm.employment_status}
                    onChange={(e) => setNewForm({ ...newForm, employment_status: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  >
                    {EMPLOYMENT_STATUS_OPTIONS.map((opt) => (
                      <option key={opt} value={opt}>{opt}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Joining Date</label>
                  <input
                    type="date"
                    value={newForm.joining_date}
                    onChange={(e) => setNewForm({ ...newForm, joining_date: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Phone</label>
                  <input
                    type="text"
                    value={newForm.phone}
                    onChange={(e) => setNewForm({ ...newForm, phone: e.target.value })}
                    placeholder="+1-555-0100"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Initial Password</label>
                  <input
                    type="password"
                    required
                    value={newForm.password}
                    onChange={(e) => setNewForm({ ...newForm, password: e.target.value })}
                    placeholder="Minimum 8 characters"
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Attendance Status</label>
                  <select
                    value={newForm.attendance_status}
                    onChange={(e) => setNewForm({ ...newForm, attendance_status: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  >
                    {ATTENDANCE_OPTIONS.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Role Permission</label>
                <select
                  value={newForm.role}
                  onChange={(e) => setNewForm({ ...newForm, role: e.target.value })}
                  className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                >
                  <option value="EMPLOYEE">Employee (Companion Character &amp; Login/Logout)</option>
                  {isAdminOnly && (
                    <>
                      <option value="HR">HR Manager (Attendance, Wellbeing, Filters &amp; Teams)</option>
                      <option value="ADMIN">Administrator (System Ops, Telemetry &amp; Security)</option>
                      <option value="SUPER_ADMIN">Super Admin (Full Control)</option>
                    </>
                  )}
                </select>
              </div>

              <div className="flex justify-end gap-2 pt-3">
                <button
                  type="button"
                  onClick={() => setShowAddModal(false)}
                  className="px-3.5 py-1.5 rounded-lg text-xs text-[#64748B] hover:text-[#172B4D]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 rounded-lg bg-[#1769D2] hover:bg-[#1255AC] text-white font-semibold text-xs shadow-sm"
                >
                  Register Account
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {editTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-xs p-4">
          <div className="w-full max-w-md bg-white border border-slate-200 rounded-xl p-6 space-y-4 shadow-xl">
            <h3 className="text-sm font-bold text-[#172B4D] flex items-center gap-2">
              <Pencil className="w-4 h-4 text-[#1769D2]" /> Edit Employee Details
            </h3>
            {modalError && (
              <div className="p-2.5 rounded-lg bg-red-50 border border-red-200 text-red-700 text-xs flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{modalError}</span>
              </div>
            )}
            <form onSubmit={handleUpdateEmployee} className="space-y-3">
              <div>
                <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Full Name</label>
                <input
                  type="text"
                  required
                  value={editForm.full_name}
                  onChange={(e) => setEditForm({ ...editForm, full_name: e.target.value })}
                  className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Employee ID</label>
                <input
                  type="text"
                  value={editForm.employee_code}
                  onChange={(e) => setEditForm({ ...editForm, employee_code: e.target.value })}
                  placeholder="e.g. VD-1042"
                  className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs font-mono text-[#172B4D] outline-none focus:border-[#1769D2]"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Department</label>
                  <input
                    type="text"
                    value={editForm.department}
                    onChange={(e) => setEditForm({ ...editForm, department: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Designation</label>
                  <input
                    type="text"
                    value={editForm.designation}
                    onChange={(e) => setEditForm({ ...editForm, designation: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Team</label>
                  <input
                    type="text"
                    value={editForm.team}
                    onChange={(e) => setEditForm({ ...editForm, team: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Project</label>
                  <input
                    type="text"
                    value={editForm.project}
                    onChange={(e) => setEditForm({ ...editForm, project: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Employment Status</label>
                  <select
                    value={editForm.employment_status}
                    onChange={(e) => setEditForm({ ...editForm, employment_status: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  >
                    {EMPLOYMENT_STATUS_OPTIONS.map((opt) => (
                      <option key={opt} value={opt}>{opt}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Attendance Status</label>
                  <select
                    value={editForm.attendance_status}
                    onChange={(e) => setEditForm({ ...editForm, attendance_status: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  >
                    {ATTENDANCE_OPTIONS.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Joining Date</label>
                  <input
                    type="date"
                    value={editForm.joining_date}
                    onChange={(e) => setEditForm({ ...editForm, joining_date: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold text-[#172B4D] mb-1">Phone</label>
                  <input
                    type="text"
                    value={editForm.phone}
                    onChange={(e) => setEditForm({ ...editForm, phone: e.target.value })}
                    className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setEditTarget(null)}
                  className="px-3.5 py-1.5 rounded-lg text-xs text-[#64748B] hover:text-[#172B4D]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 rounded-lg bg-[#1769D2] hover:bg-[#1255AC] text-white font-semibold text-xs shadow-sm"
                >
                  Save Changes
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {profileTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-xs p-4">
          <div className="w-full max-w-2xl max-h-[90vh] overflow-y-auto bg-white border border-slate-200 rounded-xl p-6 space-y-4 shadow-xl">
            <div className="flex items-start justify-between">
              <div>
                <h3 className="text-base font-bold text-[#172B4D]">
                  {profileTarget.employee?.full_name} ({profileTarget.employee?.employee_code || 'No ID'})
                </h3>
                <p className="text-xs text-[#64748B]">
                  {profileTarget.employee?.designation || 'Employee'} • {profileTarget.employee?.department || 'Unassigned Dept'} • {profileTarget.employee?.team || 'No Team'}
                </p>
              </div>
              <button
                onClick={() => setProfileTarget(null)}
                className="p-1 rounded-lg text-[#64748B] hover:bg-slate-100"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
              <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
                <div className="text-[10px] text-[#64748B] uppercase">Employment</div>
                <div className="font-semibold text-[#172B4D]">{profileTarget.employee?.employment_status || 'Active'}</div>
              </div>
              <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
                <div className="text-[10px] text-[#64748B] uppercase">Joined</div>
                <div className="font-semibold text-[#172B4D]">{profileTarget.employee?.joining_date || 'N/A'}</div>
              </div>
              <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
                <div className="text-[10px] text-[#64748B] uppercase">Attendance (Present/Total)</div>
                <div className="font-semibold text-[#172B4D]">
                  {profileTarget.attendance_summary?.present_days ?? 0} / {profileTarget.attendance_summary?.total_records ?? 0}
                </div>
              </div>
              <div className="p-3 rounded-lg bg-slate-50 border border-slate-200">
                <div className="text-[10px] text-[#64748B] uppercase">Manager</div>
                <div className="font-semibold text-[#172B4D]">
                  {profileTarget.manager?.full_name || 'Not Assigned'}
                </div>
              </div>
            </div>
            <div className="text-xs space-y-2">
              <div className="font-semibold text-[#172B4D]">Recent Attendance Records</div>
              <div className="max-h-40 overflow-y-auto rounded-lg border border-slate-200 divide-y divide-slate-100">
                {(profileTarget.recent_attendance || []).length === 0 ? (
                  <div className="p-3 text-[#64748B]">No recent attendance logs.</div>
                ) : (
                  profileTarget.recent_attendance.map((r: any, idx: number) => (
                    <div key={idx} className="px-3 py-2 flex items-center justify-between">
                      <span className="font-mono">{r.date}</span>
                      <span className="font-medium">{r.status}</span>
                      <span className="text-[#64748B]">{r.check_in_at ? r.check_in_at.slice(11, 16) : '—'} - {r.check_out_at ? r.check_out_at.slice(11, 16) : '—'}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
            {profileLoading && <div className="text-xs text-[#64748B]">Loading profile...</div>}
          </div>
        </div>
      )}

      {resetTargetId && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 backdrop-blur-xs p-4">
          <div className="w-full max-w-sm bg-white border border-slate-200 rounded-xl p-5 space-y-4 shadow-xl">
            <h3 className="text-sm font-bold text-[#172B4D] flex items-center gap-2">
              <Key className="w-4 h-4 text-amber-600" /> Reset Employee Password
            </h3>
            <p className="text-[11px] text-[#64748B]">
              Enter a secure new password. It will be hashed immediately with Argon2id.
            </p>
            {modalError && (
              <div className="p-2.5 rounded-lg bg-red-50 border border-red-200 text-red-700 text-xs flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{modalError}</span>
              </div>
            )}
            <form onSubmit={handleResetPassword} className="space-y-3">
              <input
                type="password"
                required
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="Enter new password"
                className="w-full p-2 rounded-lg bg-white border border-slate-300 text-xs text-[#172B4D] outline-none focus:border-[#1769D2]"
              />
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => {
                    setResetTargetId(null);
                    setNewPassword('');
                  }}
                  className="px-3 py-1.5 text-xs text-[#64748B] hover:text-[#172B4D]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 rounded-lg bg-[#1769D2] hover:bg-[#1255AC] text-white font-semibold text-xs shadow-sm"
                >
                  Update Password
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
