import React, { useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  BarChart3,
  Briefcase,
  Building2,
  CheckCircle2,
  Clock,
  HeartHandshake,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  UserPlus,
  Users,
  X,
} from 'lucide-react';

interface TeamWellbeing {
  suppressed_for_privacy: boolean;
  participating_employees: number;
  signal_count: number;
  dominant_emotion: string | null;
  positive_rate: number | null;
  workload_concern_rate: number | null;
}

interface TeamCardItem {
  team_name: string;
  has_schedule: boolean;
  schedule: {
    start_time: string;
    end_time: string;
    weekly_target_percentage: number;
    timezone: string;
  } | null;
  member_count: number;
  active_member_count: number;
  present_count: number;
  departments: string[];
  projects: string[];
  members: Array<{
    id: number;
    employee_code?: string | null;
    full_name: string;
    email: string;
    department: string;
    project?: string | null;
    attendance_status?: string | null;
    role: string;
  }>;
  wellbeing: TeamWellbeing;
}

interface HrOverview {
  headcount: {
    total_employees: number;
    active_accounts: number;
    inactive_accounts: number;
    departments_count: number;
    teams_count: number;
    projects_count: number;
  };
  attendance_snapshot: {
    date: string;
    directory_status_counts: Record<string, number>;
    today_tracked_records: number;
    present_employees?: number;
    absent_employees?: number;
    attendance_percentage?: number;
    attendance_trends?: Array<{
      date: string;
      present: number;
      late: number;
      absent: number;
      leave: number;
    }>;
  };
  pending_actions?: {
    pending_correction_requests: number;
    pending_ot_approvals: number;
    pending_device_approvals: number;
    pending_wellbeing_followups: number;
    incomplete_sessions: number;
    total_pending: number;
  };
  department_headcounts?: Array<{ department: string; count: number }>;
  team_headcounts?: Array<{ team: string; count: number }>;
  wellbeing_snapshot: {
    window_days: number;
    k_anonymity_threshold: number;
    distinct_employees_participating: number;
    total_signals: number;
    positive_rate: number;
    workload_concern_rate: number;
    checkins_30d_count?: number;
    avg_mood_score?: number | null;
    avg_workload_level?: number | null;
    disclaimer?: string;
    department_alerts: Array<{
      department: string;
      employee_count: number;
      workload_concern_rate: number;
      severity: string;
    }>;
  };
}

export const HRTeamManagementModule: React.FC = () => {
  const [subTab, setSubTab] = useState<'overview' | 'departments' | 'segregation' | 'logs'>('overview');
  const [overview, setOverview] = useState<HrOverview | null>(null);
  const [teams, setTeams] = useState<TeamCardItem[]>([]);
  const [allEmployees, setAllEmployees] = useState<Array<{ id: number; full_name: string; employee_code?: string | null; team?: string | null; department: string }>>([]);
  const [departments, setDepartments] = useState<any[]>([]);
  const [deptReport, setDeptReport] = useState<any | null>(null);
  const [teamDirectory, setTeamDirectory] = useState<any[]>([]);
  const [teamAttendanceSummary, setTeamAttendanceSummary] = useState<any[]>([]);
  const [activityLogs, setActivityLogs] = useState<any[]>([]);
  const [selectedTeamMembers, setSelectedTeamMembers] = useState<{ team_name: string; members: any[] } | null>(null);
  const [newDeptForm, setNewDeptForm] = useState({ name: '', code: '', description: '' });
  const [editDeptId, setEditDeptId] = useState<number | null>(null);
  const [editTeamForm, setEditTeamForm] = useState<{ id: number; name: string; department_id: string } | null>(null);
  const [managerTeamId, setManagerTeamId] = useState<number | ''>('');
  const [managerEmpId, setManagerEmpId] = useState<number | ''>('');
  const [moveTeamId, setMoveTeamId] = useState<number | ''>('');
  const [moveEmpIds, setMoveEmpIds] = useState<number[]>([]);
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create/Edit team modal
  const [showTeamModal, setShowTeamModal] = useState(false);
  const [teamForm, setTeamForm] = useState({
    team_name: '',
    project_name: '',
    start_time: '09:00',
    end_time: '18:00',
    weekly_target_percentage: 80,
    timezone: 'UTC',
  });

  // Bulk Assign modal
  const [showAssignModal, setShowAssignModal] = useState(false);
  const [assignTeam, setAssignTeam] = useState('');
  const [assignProject, setAssignProject] = useState('');
  const [assignDept, setAssignDept] = useState('');
  const [selectedEmployeeIds, setSelectedEmployeeIds] = useState<number[]>([]);
  const [empFilterText, setEmpFilterText] = useState('');

  const loadData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, tm, emps, depts, dRep, tDir, tAtt, logs] = await Promise.all([
        apiClient.get<HrOverview>('/hr/overview'),
        apiClient.get<{ teams: TeamCardItem[] }>(`/hr/teams${search.trim() ? `?search=${encodeURIComponent(search.trim())}` : ''}`),
        apiClient.get<any[]>('/employees?limit=650'),
        apiClient.get<any[]>('/hr/departments').catch(() => []),
        apiClient.get<any>('/hr/reports/department').catch(() => null),
        apiClient.get<any[]>('/hr/teams/directory').catch(() => []),
        apiClient.get<any>('/hr/reports/team-attendance').catch(() => ({ teams: [] })),
        apiClient.get<any[]>('/hr/activity-logs?limit=50').catch(() => []),
      ]);
      setOverview(ov);
      setTeams(tm.teams || []);
      setAllEmployees(Array.isArray(emps) ? emps : []);
      setDepartments(Array.isArray(depts) ? depts : []);
      setDeptReport(dRep);
      setTeamDirectory(Array.isArray(tDir) ? tDir : []);
      setTeamAttendanceSummary(Array.isArray(tAtt?.teams) ? tAtt.teams : []);
      setActivityLogs(Array.isArray(logs) ? logs : []);
    } catch (err: any) {
      setError(err.message || 'Failed to load HR team management data.');
    } finally {
      setLoading(false);
    }
  };

  const handleCreateDepartment = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      if (editDeptId) {
        await apiClient.put(`/hr/departments/${editDeptId}`, {
          name: newDeptForm.name.trim(),
          code: newDeptForm.code.trim() || null,
          description: newDeptForm.description.trim() || null,
        });
        setNotice('Department updated successfully.');
        setEditDeptId(null);
      } else {
        await apiClient.post('/hr/departments', {
          name: newDeptForm.name.trim(),
          code: newDeptForm.code.trim() || null,
          description: newDeptForm.description.trim() || null,
        });
        setNotice('Department created successfully.');
      }
      setNewDeptForm({ name: '', code: '', description: '' });
      setTimeout(() => setNotice(null), 3000);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to save department');
    }
  };

  const handleDeleteDepartment = async (deptId: number, deptName: string) => {
    if (!window.confirm(`Delete empty department "${deptName}"?`)) return;
    setError(null);
    try {
      await apiClient.delete(`/hr/departments/${deptId}`);
      setNotice(`Department "${deptName}" deleted.`);
      setTimeout(() => setNotice(null), 3000);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to delete department');
    }
  };

  const handleSaveSegregatedTeamEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editTeamForm) return;
    setError(null);
    try {
      await apiClient.put(`/hr/teams/${editTeamForm.id}`, {
        name: editTeamForm.name.trim(),
        department_id: editTeamForm.department_id ? Number(editTeamForm.department_id) : null,
      });
      setNotice('Team details updated.');
      setEditTeamForm(null);
      setTimeout(() => setNotice(null), 3000);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to update team');
    }
  };

  const handleRemoveFromTeam = async (teamId: number, employeeId: number) => {
    setError(null);
    try {
      await apiClient.post(`/hr/teams/${teamId}/remove`, { employee_ids: [employeeId] });
      setNotice('Employee removed from team.');
      setTimeout(() => setNotice(null), 2500);
      await handleViewTeamRoster(teamId);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to remove employee from team');
    }
  };

  const handleAssignManager = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!managerTeamId || !managerEmpId) return;
    setError(null);
    try {
      await apiClient.put(`/hr/teams/${managerTeamId}/manager`, { manager_id: Number(managerEmpId) });
      setNotice('Team manager assigned.');
      setTimeout(() => setNotice(null), 3000);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to assign team manager');
    }
  };

  const handleMoveEmployees = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!moveTeamId || moveEmpIds.length === 0) return;
    setError(null);
    try {
      const res = await apiClient.post(`/hr/teams/${moveTeamId}/move`, { employee_ids: moveEmpIds });
      setMoveEmpIds([]);
      setNotice(`Moved ${res.moved_count} employee(s) into team "${res.team_name}".`);
      setTimeout(() => setNotice(null), 3000);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to move employees');
    }
  };

  const handleViewTeamRoster = async (teamId: number) => {
    setError(null);
    try {
      const res = await apiClient.get<any>(`/hr/teams/${teamId}/members`);
      setSelectedTeamMembers({ team_id: teamId, team_name: res.team_name, members: res.members || [] } as any);
    } catch (err: any) {
      setError(err.message || 'Access denied or failed to load team roster');
    }
  };

  useEffect(() => {
    void loadData();
  }, []);

  const handleSaveTeam = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await apiClient.post('/hr/teams', {
        team_name: teamForm.team_name.trim(),
        project_name: teamForm.project_name.trim() || null,
        start_time: teamForm.start_time,
        end_time: teamForm.end_time,
        weekly_target_percentage: Number(teamForm.weekly_target_percentage) || 80,
        timezone: teamForm.timezone || 'UTC',
        working_days: [0, 1, 2, 3, 4],
      });
      setShowTeamModal(false);
      setNotice(`Team "${teamForm.team_name.trim()}" schedule saved.`);
      setTimeout(() => setNotice(null), 3500);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to save team.');
    }
  };

  const handleAssignSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assignTeam.trim() || selectedEmployeeIds.length === 0) {
      setError('Select a target team and at least one employee.');
      return;
    }
    setError(null);
    try {
      const res = await apiClient.post<{ assigned_count: number }>('/hr/teams/assign', {
        employee_ids: selectedEmployeeIds,
        team_name: assignTeam.trim(),
        project_name: assignProject.trim() || null,
        department: assignDept.trim() || null,
      });
      setShowAssignModal(false);
      setSelectedEmployeeIds([]);
      setNotice(`Assigned ${res.assigned_count} employee(s) to "${assignTeam.trim()}".`);
      setTimeout(() => setNotice(null), 3500);
      await loadData();
    } catch (err: any) {
      setError(err.message || 'Failed to assign employees.');
    }
  };

  const filteredModalEmployees = allEmployees.filter((e) => {
    const q = empFilterText.trim().toLowerCase();
    if (!q) return true;
    return (
      e.full_name.toLowerCase().includes(q) ||
      (e.employee_code || '').toLowerCase().includes(q) ||
      (e.team || '').toLowerCase().includes(q) ||
      e.department.toLowerCase().includes(q)
    );
  });

  const filteredTeams = teams.filter((t) =>
    !search.trim() ? true : t.team_name.toLowerCase().includes(search.trim().toLowerCase())
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-vcamp-text flex items-center gap-2">
            <Briefcase className="w-5 h-5 text-vcamp-primary" /> HR Overview &amp; Team Management
          </h2>
          <p className="text-xs text-vcamp-muted">
            Monitor workforce headcount, manage team schedules, assign employees, and review team-level wellbeing.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void loadData()}
            disabled={loading}
            className="p-2 rounded-xl bg-white border border-vcamp-border hover:bg-slate-50 text-vcamp-muted"
            title="Refresh"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
          <button
            type="button"
            onClick={() => {
              setAssignTeam(teams[0]?.team_name || 'Core Product');
              setShowAssignModal(true);
            }}
            className="px-3.5 py-2 rounded-xl bg-white border border-vcamp-border hover:bg-slate-50 text-vcamp-text text-xs font-semibold flex items-center gap-1.5"
          >
            <UserPlus className="w-4 h-4 text-vcamp-primary" /> Assign Employees
          </button>
          <button
            type="button"
            onClick={() => {
              setTeamForm({
                team_name: '',
                project_name: '',
                start_time: '09:00',
                end_time: '18:00',
                weekly_target_percentage: 80,
                timezone: 'UTC',
              });
              setShowTeamModal(true);
            }}
            className="px-3.5 py-2 rounded-xl bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold flex items-center gap-1.5"
          >
            <Plus className="w-4 h-4" /> New Team Schedule
          </button>
        </div>
      </div>

      {notice && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{notice}</span>
        </div>
      )}
      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Sub-navigation Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-vcamp-border pb-2">
        {[
          { id: 'overview', label: 'HR Overview & Teams', icon: Briefcase },
          { id: 'departments', label: 'Departments & Reports', icon: Building2 },
          { id: 'segregation', label: 'Team Segregation & Managers', icon: ShieldCheck },
          { id: 'logs', label: 'HR Activity Logs', icon: Activity },
        ].map((t) => {
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setSubTab(t.id as any)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-colors ${
                subTab === t.id
                  ? 'bg-vcamp-primary text-white'
                  : 'bg-white border border-vcamp-border text-vcamp-muted hover:text-vcamp-text'
              }`}
            >
              <Icon className="w-3.5 h-3.5" /> {t.label}
            </button>
          );
        })}
      </div>

      {/* Overview Cards */}
      {subTab === 'overview' && overview && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
              <div className="text-xs text-vcamp-muted">Total Employees</div>
              <div className="text-2xl font-bold text-vcamp-text mt-1">{overview.headcount.total_employees}</div>
              <div className="text-[11px] text-emerald-600 font-medium mt-0.5">
                {overview.headcount.active_accounts} active • {overview.headcount.inactive_accounts} inactive
              </div>
            </div>
            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
              <div className="text-xs text-vcamp-muted">Present vs Absent Today</div>
              <div className="text-2xl font-bold text-emerald-600 mt-1">
                {overview.attendance_snapshot.present_employees ?? 0}{' '}
                <span className="text-base text-vcamp-muted font-normal">
                  / {overview.attendance_snapshot.absent_employees ?? 0} absent
                </span>
              </div>
              <div className="text-[11px] text-vcamp-muted mt-0.5">
                {overview.attendance_snapshot.today_tracked_records} tracked •{' '}
                <strong>{overview.attendance_snapshot.attendance_percentage ?? 0}%</strong> rate
              </div>
            </div>
            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
              <div className="text-xs text-vcamp-muted">Teams &amp; Departments</div>
              <div className="text-2xl font-bold text-vcamp-primary mt-1">{overview.headcount.teams_count} Teams</div>
              <div className="text-[11px] text-vcamp-muted mt-0.5">
                {overview.headcount.departments_count} departments • {overview.headcount.projects_count} projects
              </div>
            </div>
            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
              <div className="text-xs text-vcamp-muted">Wellbeing Overview</div>
              <div className="text-2xl font-bold text-emerald-600 mt-1">
                {Math.round((overview.wellbeing_snapshot.positive_rate || 0) * 100)}%
              </div>
              <div className="text-[11px] text-vcamp-muted mt-0.5">
                {overview.wellbeing_snapshot.checkins_30d_count ?? 0} check-ins • Avg mood {overview.wellbeing_snapshot.avg_mood_score ?? 'N/A'}/5
              </div>
            </div>
            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
              <div className="text-xs text-vcamp-muted">Pending HR Actions</div>
              <div className="text-2xl font-bold text-amber-600 mt-1">
                {overview.pending_actions?.total_pending ?? 0}
              </div>
              <div className="text-[11px] text-vcamp-muted mt-0.5">
                {overview.pending_actions?.pending_correction_requests ?? 0} corrections • {overview.pending_actions?.pending_wellbeing_followups ?? 0} follow-ups
              </div>
            </div>
          </div>

          {/* Distributions & 14-day Attendance Trends */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm space-y-2">
              <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
                <BarChart3 className="w-4 h-4 text-vcamp-primary" /> Attendance Trends (14d)
              </div>
              <div className="flex items-end gap-1.5 h-24 pt-2">
                {(overview.attendance_snapshot.attendance_trends || []).slice(-10).map((day) => {
                  const total = Math.max(1, day.present + day.late + day.absent + day.leave);
                  const presentPct = Math.round(((day.present + day.late) / total) * 100);
                  return (
                    <div key={day.date} className="flex-1 flex flex-col items-center gap-1" title={`${day.date}: ${day.present} present, ${day.late} late, ${day.absent} absent`}>
                      <div className="w-full bg-slate-100 rounded-t h-16 flex items-end overflow-hidden">
                        <div className="w-full bg-vcamp-primary rounded-t" style={{ height: `${Math.max(8, presentPct)}%` }} />
                      </div>
                      <span className="text-[9px] text-vcamp-muted">{day.date.slice(5)}</span>
                    </div>
                  );
                })}
              </div>
            </div>

            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm space-y-2">
              <div className="text-xs font-bold text-vcamp-text">Department Distribution</div>
              <div className="space-y-1.5 max-h-28 overflow-y-auto text-xs">
                {(overview.department_headcounts || []).map((d) => (
                  <div key={d.department} className="flex items-center justify-between">
                    <span className="text-vcamp-text">{d.department}</span>
                    <span className="font-semibold text-vcamp-primary">{d.count}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm space-y-2">
              <div className="text-xs font-bold text-vcamp-text">Team Distribution &amp; Workload Rate</div>
              <div className="text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1">
                Workload concern rate: <strong>{Math.round((overview.wellbeing_snapshot.workload_concern_rate || 0) * 100)}%</strong> (k&ge;{overview.wellbeing_snapshot.k_anonymity_threshold})
              </div>
              <div className="space-y-1 max-h-20 overflow-y-auto text-xs">
                {(overview.team_headcounts || []).map((t) => (
                  <div key={t.team} className="flex items-center justify-between">
                    <span className="text-vcamp-text">{t.team}</span>
                    <span className="font-semibold text-vcamp-primary">{t.count}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      )}

      {/* Department Wellbeing Alerts */}
      {overview && overview.wellbeing_snapshot.department_alerts.length > 0 && (
        <div className="p-4 rounded-xl bg-amber-50 border border-amber-200 space-y-1.5">
          <div className="flex items-center gap-2 text-xs font-bold text-amber-800">
            <AlertTriangle className="w-4 h-4" /> Department Workload &amp; Stress Alerts (Aggregated)
          </div>
          <div className="flex flex-wrap gap-2">
            {overview.wellbeing_snapshot.department_alerts.map((al) => (
              <span
                key={al.department}
                className="px-2.5 py-1 rounded-lg bg-white border border-amber-200 text-[11px] text-amber-900 font-medium"
              >
                {al.department}: {Math.round(al.workload_concern_rate * 100)}% workload signals ({al.employee_count} employees)
              </span>
            ))}
          </div>
        </div>
      )}

      {subTab === 'overview' && (
        <>
          {/* Search Bar */}
          <div className="relative max-w-sm">
            <Search className="w-4 h-4 text-vcamp-muted absolute left-3 top-2.5" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter teams by name..."
              className="w-full pl-9 pr-3 py-2 rounded-xl bg-white border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
            />
          </div>

          {/* Team Cards Grid */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {filteredTeams.map((team) => (
          <div key={team.team_name} className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="text-sm font-bold text-vcamp-text flex items-center gap-2">
                  <Users className="w-4 h-4 text-vcamp-primary" />
                  {team.team_name}
                </h3>
                <p className="text-[11px] text-vcamp-muted mt-0.5">
                  {team.departments.length ? team.departments.join(', ') : 'General'} •{' '}
                  {team.projects.length ? `Projects: ${team.projects.join(', ')}` : 'No project assigned'}
                </p>
              </div>
              <span className="px-2.5 py-0.5 rounded-full bg-vcamp-secondary text-vcamp-primary text-[11px] font-bold">
                {team.member_count} Members
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2 text-[11px]">
              <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200 flex items-center gap-2">
                <Clock className="w-3.5 h-3.5 text-vcamp-primary shrink-0" />
                <div>
                  <div className="text-vcamp-muted">Schedule</div>
                  <div className="font-semibold text-vcamp-text">
                    {team.schedule ? `${team.schedule.start_time}–${team.schedule.end_time} (${team.schedule.timezone})` : 'Default 09:00–18:00'}
                  </div>
                </div>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-50 border border-slate-200 flex items-center gap-2">
                <HeartHandshake className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                <div>
                  <div className="text-vcamp-muted">Wellbeing (30d)</div>
                  <div className="font-semibold text-vcamp-text capitalize">
                    {team.wellbeing.suppressed_for_privacy
                      ? `Suppressed (< k=${overview?.wellbeing_snapshot.k_anonymity_threshold ?? 3})`
                      : `${team.wellbeing.dominant_emotion} • ${Math.round((team.wellbeing.positive_rate || 0) * 100)}% pos`}
                  </div>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between pt-2 border-t border-slate-100 text-[11px]">
              <span className="text-vcamp-muted">
                Present/Active: <strong className="text-vcamp-text">{team.present_count}/{team.member_count}</strong>
              </span>
              <button
                type="button"
                onClick={() => {
                  setAssignTeam(team.team_name);
                  setShowAssignModal(true);
                }}
                className="text-vcamp-primary font-semibold hover:underline"
              >
                Assign Members &rarr;
              </button>
            </div>
          </div>
        ))}
          </div>
        </>
      )}

      {subTab === 'departments' && (
        <div className="space-y-4">
          <form onSubmit={handleCreateDepartment} className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-semibold mb-1">New Department Name</label>
              <input
                required
                value={newDeptForm.name}
                onChange={(e) => setNewDeptForm({ ...newDeptForm, name: e.target.value })}
                placeholder="e.g. Product Design"
                className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold mb-1">Dept Code</label>
              <input
                value={newDeptForm.code}
                onChange={(e) => setNewDeptForm({ ...newDeptForm, code: e.target.value })}
                placeholder="e.g. DES"
                className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold mb-1">Description</label>
              <input
                value={newDeptForm.description}
                onChange={(e) => setNewDeptForm({ ...newDeptForm, description: e.target.value })}
                placeholder="Optional description"
                className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs"
              />
            </div>
            <div className="flex gap-2">
              <button type="submit" className="px-4 py-2 rounded-lg bg-vcamp-primary text-white text-xs font-semibold">
                {editDeptId ? 'Save Department' : 'Add Department'}
              </button>
              {editDeptId && (
                <button
                  type="button"
                  onClick={() => { setEditDeptId(null); setNewDeptForm({ name: '', code: '', description: '' }); }}
                  className="px-3 py-2 rounded-lg border border-vcamp-border text-xs"
                >
                  Cancel
                </button>
              )}
            </div>
          </form>

          <div className="rounded-xl bg-white border border-vcamp-border shadow-sm p-4 space-y-2">
            <div className="text-xs font-bold text-vcamp-text">Configured Departments ({departments.length})</div>
            <div className="flex flex-wrap gap-2">
              {departments.map((d) => (
                <div key={d.id} className="px-3 py-1.5 rounded-lg bg-slate-50 border border-slate-200 text-xs flex items-center gap-2">
                  <span className="font-semibold">{d.name}</span>
                  <span className="text-[10px] font-mono text-vcamp-muted">({d.employee_count} emp)</span>
                  <button
                    type="button"
                    onClick={() => {
                      setEditDeptId(d.id);
                      setNewDeptForm({ name: d.name || '', code: d.code || '', description: d.description || '' });
                    }}
                    className="text-vcamp-primary hover:underline text-[11px]"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteDepartment(d.id, d.name)}
                    className="text-rose-600 hover:underline text-[11px]"
                  >
                    Delete
                  </button>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-xl bg-white border border-vcamp-border shadow-sm overflow-x-auto">
            <div className="px-4 py-3 border-b border-slate-100 flex items-center justify-between">
              <h3 className="text-xs font-bold text-vcamp-text">Department Directory &amp; 30-Day Report ({departments.length} departments)</h3>
              <span className="text-[11px] text-vcamp-muted">{deptReport?.disclaimer || ''}</span>
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-[10px] uppercase text-vcamp-muted border-b border-slate-200">
                <tr>
                  <th className="p-3">Department</th>
                  <th className="p-3">Headcount</th>
                  <th className="p-3">Present</th>
                  <th className="p-3">Late / Absent / Leave</th>
                  <th className="p-3">Hours Logged</th>
                  <th className="p-3">Wellbeing Avg (Mood / Workload)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(deptReport?.departments || []).map((row: any) => (
                  <tr key={row.department}>
                    <td className="p-3 font-semibold text-vcamp-text">{row.department}</td>
                    <td className="p-3">{row.headcount} ({row.active_count} active)</td>
                    <td className="p-3 text-emerald-700 font-medium">{row.present_records}</td>
                    <td className="p-3">{row.late_records} / {row.absent_records} / {row.leave_records}</td>
                    <td className="p-3">{row.total_hours}h</td>
                    <td className="p-3 text-vcamp-muted">
                      {row.wellbeing_suppressed_for_privacy
                        ? 'Suppressed (k-anonymity)'
                        : `${row.avg_mood_score ?? 'N/A'} / ${row.avg_workload_level ?? 'N/A'}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === 'segregation' && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <form onSubmit={handleAssignManager} className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm space-y-3 text-xs">
              <h3 className="font-bold text-vcamp-text">Assign Team Manager</h3>
              <div className="grid grid-cols-2 gap-2">
                <select
                  required
                  value={managerTeamId}
                  onChange={(e) => setManagerTeamId(e.target.value ? Number(e.target.value) : '')}
                  className="px-3 py-2 rounded-lg border border-vcamp-border"
                >
                  <option value="">Select Team...</option>
                  {teamDirectory.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
                <select
                  required
                  value={managerEmpId}
                  onChange={(e) => setManagerEmpId(e.target.value ? Number(e.target.value) : '')}
                  className="px-3 py-2 rounded-lg border border-vcamp-border"
                >
                  <option value="">Select Manager...</option>
                  {allEmployees.map((emp) => (
                    <option key={emp.id} value={emp.id}>{emp.full_name} ({emp.employee_code || emp.id})</option>
                  ))}
                </select>
              </div>
              <button type="submit" className="px-4 py-1.5 rounded-lg bg-vcamp-primary text-white font-semibold">
                Save Team Manager
              </button>
            </form>

            <form onSubmit={handleMoveEmployees} className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm space-y-3 text-xs">
              <h3 className="font-bold text-vcamp-text">Move Employees Between Teams</h3>
              <div className="flex gap-2">
                <select
                  required
                  value={moveTeamId}
                  onChange={(e) => setMoveTeamId(e.target.value ? Number(e.target.value) : '')}
                  className="flex-1 px-3 py-2 rounded-lg border border-vcamp-border"
                >
                  <option value="">Target Segregated Team...</option>
                  {teamDirectory.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
                <button type="submit" className="px-4 py-2 rounded-lg bg-vcamp-primary text-white font-semibold">
                  Move Selected ({moveEmpIds.length})
                </button>
              </div>
              <div className="max-h-24 overflow-y-auto border border-slate-200 rounded-lg p-2 flex flex-wrap gap-1.5">
                {allEmployees.slice(0, 60).map((emp) => {
                  const sel = moveEmpIds.includes(emp.id);
                  return (
                    <button
                      type="button"
                      key={emp.id}
                      onClick={() => setMoveEmpIds((prev) => sel ? prev.filter((x) => x !== emp.id) : [...prev, emp.id])}
                      className={`px-2 py-0.5 rounded text-[11px] border ${sel ? 'bg-vcamp-primary text-white border-vcamp-primary' : 'bg-slate-50 text-vcamp-text border-slate-200'}`}
                    >
                      {emp.full_name}
                    </button>
                  );
                })}
              </div>
            </form>
          </div>

          <div className="rounded-xl bg-white border border-vcamp-border shadow-sm overflow-x-auto">
            <div className="px-4 py-3 border-b border-slate-100 text-xs font-bold text-vcamp-text">
              Team-Wise Attendance Summary &amp; Manager Roster
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-[10px] uppercase text-vcamp-muted border-b border-slate-200">
                <tr>
                  <th className="p-3">Team</th>
                  <th className="p-3">Manager</th>
                  <th className="p-3">Members</th>
                  <th className="p-3">Present / Late / Absent</th>
                  <th className="p-3">Attendance %</th>
                  <th className="p-3 text-right">Roster</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {teamDirectory.map((td) => {
                  const sum = teamAttendanceSummary.find((s) => s.team_name === td.name);
                  return (
                    <tr key={td.id}>
                      <td className="p-3 font-semibold text-vcamp-text">{td.name}</td>
                      <td className="p-3">{td.manager_name || 'Unassigned'}</td>
                      <td className="p-3">{td.member_count}</td>
                      <td className="p-3">{sum ? `${sum.present_records} / ${sum.late_records} / ${sum.absent_records}` : '0 / 0 / 0'}</td>
                      <td className="p-3 font-semibold text-emerald-700">{sum ? `${sum.attendance_rate_pct}%` : '0%'}</td>
                      <td className="p-3 text-right space-x-1">
                        <button
                          type="button"
                          onClick={() => setEditTeamForm({ id: td.id, name: td.name, department_id: td.department_id ? String(td.department_id) : '' })}
                          className="px-2 py-1 rounded bg-[#EAF3FF] text-[#1769D2] text-[11px] font-medium"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleViewTeamRoster(td.id)}
                          className="px-2.5 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-medium"
                        >
                          View Roster
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {editTeamForm && (
            <form onSubmit={handleSaveSegregatedTeamEdit} className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm flex flex-wrap items-end gap-3 text-xs">
              <div>
                <label className="block font-semibold mb-1">Edit Team Name</label>
                <input
                  required
                  value={editTeamForm.name}
                  onChange={(e) => setEditTeamForm({ ...editTeamForm, name: e.target.value })}
                  className="px-3 py-1.5 rounded-lg border border-vcamp-border"
                />
              </div>
              <div>
                <label className="block font-semibold mb-1">Department</label>
                <select
                  value={editTeamForm.department_id}
                  onChange={(e) => setEditTeamForm({ ...editTeamForm, department_id: e.target.value })}
                  className="px-3 py-1.5 rounded-lg border border-vcamp-border"
                >
                  <option value="">No Department Link</option>
                  {departments.map((d) => (
                    <option key={d.id} value={String(d.id)}>{d.name}</option>
                  ))}
                </select>
              </div>
              <button type="submit" className="px-4 py-1.5 rounded-lg bg-vcamp-primary text-white font-semibold">
                Save Team
              </button>
              <button type="button" onClick={() => setEditTeamForm(null)} className="px-3 py-1.5 rounded-lg border border-vcamp-border">
                Cancel
              </button>
            </form>
          )}

          {selectedTeamMembers && (
            <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2 text-xs">
              <div className="flex items-center justify-between font-bold">
                <span>Segregated Roster: {selectedTeamMembers.team_name} ({selectedTeamMembers.members.length})</span>
                <button type="button" onClick={() => setSelectedTeamMembers(null)} className="text-vcamp-muted">Close</button>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                {selectedTeamMembers.members.map((m) => (
                  <div key={m.id} className="p-2 rounded bg-white border border-slate-200 flex items-center justify-between gap-2">
                    <div>
                      <div className="font-semibold">{m.full_name}</div>
                      <div className="text-[11px] text-vcamp-muted">{m.designation || 'Employee'} • {m.employee_code || m.id}</div>
                    </div>
                    {(selectedTeamMembers as any).team_id && (
                      <button
                        type="button"
                        onClick={() => void handleRemoveFromTeam((selectedTeamMembers as any).team_id, m.id)}
                        className="px-2 py-0.5 rounded bg-rose-50 text-rose-700 border border-rose-200 text-[10px] font-semibold"
                      >
                        Remove
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {subTab === 'logs' && (
        <div className="rounded-xl bg-white border border-vcamp-border shadow-sm overflow-x-auto">
          <div className="px-4 py-3 border-b border-slate-100 text-xs font-bold text-vcamp-text">
            Sensitive HR Activity &amp; Audit Logs
          </div>
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-[10px] uppercase text-vcamp-muted border-b border-slate-200">
              <tr>
                <th className="p-3">Time</th>
                <th className="p-3">Actor</th>
                <th className="p-3">Action</th>
                <th className="p-3">Target</th>
                <th className="p-3">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {activityLogs.map((log) => (
                <tr key={log.id}>
                  <td className="p-3 font-mono text-[11px] text-vcamp-muted">{(log.created_at || '').slice(0, 19).replace('T', ' ')}</td>
                  <td className="p-3 font-medium">{log.actor_name}</td>
                  <td className="p-3"><span className="px-2 py-0.5 rounded bg-slate-100 font-mono text-[10px]">{log.action}</span></td>
                  <td className="p-3">{log.target_employee_name || `${log.entity_type} #${log.entity_id ?? ''}`}</td>
                  <td className="p-3 text-vcamp-muted">{log.details}</td>
                </tr>
              ))}
              {activityLogs.length === 0 && (
                <tr><td colSpan={5} className="p-4 text-center text-vcamp-muted">No HR audit logs recorded yet.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Create/Edit Team Schedule Modal */}
      {showTeamModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 p-4">
          <form
            onSubmit={handleSaveTeam}
            className="w-full max-w-md bg-white border border-vcamp-border rounded-2xl p-6 space-y-4 shadow-xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-vcamp-text">Create / Update Team Schedule</h3>
              <button type="button" onClick={() => setShowTeamModal(false)} className="text-vcamp-muted hover:text-vcamp-text">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="block font-semibold mb-1">Team Name</label>
                <input
                  required
                  value={teamForm.team_name}
                  onChange={(e) => setTeamForm({ ...teamForm, team_name: e.target.value })}
                  placeholder="e.g. Core Product"
                  className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none focus:border-vcamp-primary"
                />
              </div>
              <div>
                <label className="block font-semibold mb-1">Project Name (Optional)</label>
                <input
                  value={teamForm.project_name}
                  onChange={(e) => setTeamForm({ ...teamForm, project_name: e.target.value })}
                  placeholder="e.g. VCamp Companion"
                  className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none focus:border-vcamp-primary"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold mb-1">Shift Start</label>
                  <input
                    type="time"
                    value={teamForm.start_time}
                    onChange={(e) => setTeamForm({ ...teamForm, start_time: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none"
                  />
                </div>
                <div>
                  <label className="block font-semibold mb-1">Shift End</label>
                  <input
                    type="time"
                    value={teamForm.end_time}
                    onChange={(e) => setTeamForm({ ...teamForm, end_time: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none"
                  />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold mb-1">Weekly Target %</label>
                  <input
                    type="number"
                    min={10}
                    max={100}
                    value={teamForm.weekly_target_percentage}
                    onChange={(e) => setTeamForm({ ...teamForm, weekly_target_percentage: Number(e.target.value) })}
                    className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none"
                  />
                </div>
                <div>
                  <label className="block font-semibold mb-1">Timezone</label>
                  <input
                    value={teamForm.timezone}
                    onChange={(e) => setTeamForm({ ...teamForm, timezone: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none"
                  />
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowTeamModal(false)}
                className="px-4 py-2 rounded-xl border border-vcamp-border text-xs font-semibold"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-4 py-2 rounded-xl bg-vcamp-primary text-white text-xs font-semibold"
              >
                Save Team
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Bulk Assign Employees Modal */}
      {showAssignModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 p-4">
          <form
            onSubmit={handleAssignSubmit}
            className="w-full max-w-lg bg-white border border-vcamp-border rounded-2xl p-6 space-y-4 shadow-xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-vcamp-text">Assign Employees to Team</h3>
              <button type="button" onClick={() => setShowAssignModal(false)} className="text-vcamp-muted hover:text-vcamp-text">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <div>
                <label className="block font-semibold mb-1">Target Team</label>
                <input
                  required
                  value={assignTeam}
                  onChange={(e) => setAssignTeam(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none focus:border-vcamp-primary"
                />
              </div>
              <div>
                <label className="block font-semibold mb-1">Project (Optional)</label>
                <input
                  value={assignProject}
                  onChange={(e) => setAssignProject(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none"
                />
              </div>
              <div>
                <label className="block font-semibold mb-1">Department (Optional)</label>
                <input
                  value={assignDept}
                  onChange={(e) => setAssignDept(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-vcamp-border outline-none"
                />
              </div>
            </div>

            <div className="space-y-2">
              <input
                type="text"
                value={empFilterText}
                onChange={(e) => setEmpFilterText(e.target.value)}
                placeholder="Search employees to select..."
                className="w-full px-3 py-2 rounded-xl border border-vcamp-border text-xs outline-none"
              />
              <div className="max-h-56 overflow-y-auto border border-vcamp-border rounded-xl divide-y divide-slate-100">
                {filteredModalEmployees.map((emp) => {
                  const checked = selectedEmployeeIds.includes(emp.id);
                  return (
                    <label
                      key={emp.id}
                      className="flex items-center justify-between px-3 py-2 text-xs hover:bg-slate-50 cursor-pointer"
                    >
                      <span className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            if (e.target.checked) {
                              setSelectedEmployeeIds((prev) => [...prev, emp.id]);
                            } else {
                              setSelectedEmployeeIds((prev) => prev.filter((id) => id !== emp.id));
                            }
                          }}
                        />
                        <span className="font-semibold text-vcamp-text">{emp.full_name}</span>
                        {emp.employee_code && (
                          <span className="font-mono text-[10px] text-vcamp-muted">{emp.employee_code}</span>
                        )}
                      </span>
                      <span className="text-[11px] text-vcamp-muted">{emp.team || emp.department}</span>
                    </label>
                  );
                })}
              </div>
              <div className="text-[11px] text-vcamp-muted">
                Selected: <strong>{selectedEmployeeIds.length}</strong> employee(s)
              </div>
            </div>

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowAssignModal(false)}
                className="px-4 py-2 rounded-xl border border-vcamp-border text-xs font-semibold"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-4 py-2 rounded-xl bg-vcamp-primary text-white text-xs font-semibold"
              >
                Apply Assignment
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
