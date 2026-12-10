import React, { useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';
import {
  AlertCircle,
  AlertTriangle,
  Briefcase,
  CheckCircle2,
  Clock,
  HeartHandshake,
  Plus,
  RefreshCw,
  Search,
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
  };
  wellbeing_snapshot: {
    window_days: number;
    k_anonymity_threshold: number;
    distinct_employees_participating: number;
    total_signals: number;
    positive_rate: number;
    workload_concern_rate: number;
    department_alerts: Array<{
      department: string;
      employee_count: number;
      workload_concern_rate: number;
      severity: string;
    }>;
  };
}

export const HRTeamManagementModule: React.FC = () => {
  const [overview, setOverview] = useState<HrOverview | null>(null);
  const [teams, setTeams] = useState<TeamCardItem[]>([]);
  const [allEmployees, setAllEmployees] = useState<Array<{ id: number; full_name: string; employee_code?: string | null; team?: string | null; department: string }>>([]);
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
      const [ov, tm, emps] = await Promise.all([
        apiClient.get<HrOverview>('/hr/overview'),
        apiClient.get<{ teams: TeamCardItem[] }>(`/hr/teams${search.trim() ? `?search=${encodeURIComponent(search.trim())}` : ''}`),
        apiClient.get<any[]>('/employees?limit=650'),
      ]);
      setOverview(ov);
      setTeams(tm.teams || []);
      setAllEmployees(Array.isArray(emps) ? emps : []);
    } catch (err: any) {
      setError(err.message || 'Failed to load HR team management data.');
    } finally {
      setLoading(false);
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

      {/* Overview Cards */}
      {overview && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="text-xs text-vcamp-muted">Total Employees</div>
            <div className="text-2xl font-bold text-vcamp-text mt-1">{overview.headcount.total_employees}</div>
            <div className="text-[11px] text-emerald-600 font-medium mt-0.5">
              {overview.headcount.active_accounts} active accounts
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
            <div className="text-xs text-vcamp-muted">Wellbeing Positive Rate</div>
            <div className="text-2xl font-bold text-emerald-600 mt-1">
              {Math.round((overview.wellbeing_snapshot.positive_rate || 0) * 100)}%
            </div>
            <div className="text-[11px] text-vcamp-muted mt-0.5">
              {overview.wellbeing_snapshot.total_signals} signals (30d)
            </div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="text-xs text-vcamp-muted">Workload Concern Rate</div>
            <div className="text-2xl font-bold text-amber-600 mt-1">
              {Math.round((overview.wellbeing_snapshot.workload_concern_rate || 0) * 100)}%
            </div>
            <div className="text-[11px] text-vcamp-muted mt-0.5">
              k-anonymity &ge; {overview.wellbeing_snapshot.k_anonymity_threshold} employees
            </div>
          </div>
        </div>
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
