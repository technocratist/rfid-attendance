from app.repositories.attendance_alert_repository import AttendanceAlertRepository


class AttendanceToleranceRepository(AttendanceAlertRepository):
    """Reuse the branch-scoped settings namespace and caller transaction."""
    def load(self):
        return self.setting("tolerance", {})

    def save(self, snapshot):
        self.put("tolerance", snapshot)
