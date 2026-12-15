# Copyright (c) 2026, ASHWIN and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt, getdate, get_datetime, add_to_date, cint

from hrms.hr.doctype.employee_checkin.employee_checkin import (
    CheckinRadiusExceededError,
    EmployeeCheckin,
)
from hrms.hr.utils import get_distance_between_coordinates


class MultiLocationEmployeeCheckin(EmployeeCheckin):

    def validate_shift_assigned(self):
        if not self.employee or getattr(self, "custom_auto_closed", 0):
            return
        checkin_date = getdate(self.time) if self.time else getdate()
        has_sa = frappe.get_all(
            "Shift Assignment",
            filters={
                "employee": self.employee,
                "docstatus": 1,
                "status": "Active",
                "start_date": ["<=", checkin_date],
            },
            or_filters=[
                ["end_date", ">=", checkin_date],
                ["end_date", "is", "not set"],
            ],
            pluck="name",
            limit=1,
        )
        if not has_sa:
            frappe.throw(
                _("No shift is assigned to you. Please contact HR."),
                title=_("No Shift Assigned"),
            )

    def validate(self):
        self.validate_shift_assigned()
        super().validate()
        self.validate_checkin_window()
        self.validate_duplicate_in()
        self.block_late_checkout()

    def validate_checkin_window(self):
        if not self.employee or not self.time:
            return
        if self.device_id:
            return
        if getattr(self, "custom_auto_closed", 0):
            return
        if frappe.flags.in_import or getattr(self.flags, "in_import", False):
            return

        checkin_dt = get_datetime(self.time)
        checkin_date = getdate(checkin_dt)

        shift_name = self.shift
        if not shift_name:
            sa_rows = frappe.get_all(
                "Shift Assignment",
                filters={
                    "employee": self.employee,
                    "docstatus": 1,
                    "status": "Active",
                    "start_date": ["<=", checkin_date],
                },
                or_filters=[
                    ["end_date", ">=", checkin_date],
                    ["end_date", "is", "not set"],
                ],
                pluck="shift_type",
                order_by="start_date desc",
                limit=1,
            )
            shift_name = (sa_rows[0] if sa_rows else None) or frappe.db.get_value(
                "Employee", self.employee, "default_shift"
            )

        if not shift_name:
            return

        shift = frappe.db.get_value(
            "Shift Type",
            shift_name,
            [
                "enable_auto_attendance",
                "begin_check_in_before_shift_start_time",
                "allow_check_out_after_shift_end_time",
                "start_time",
                "end_time",
            ],
            as_dict=True,
        )
        if not shift or not cint(shift.enable_auto_attendance):
            return

        before_mins = cint(shift.begin_check_in_before_shift_start_time)
        after_mins = cint(shift.allow_check_out_after_shift_end_time)
        if before_mins == 0 and after_mins == 0:
            return

        def _window_for_date(d):
            s_start = get_datetime(f"{d} {shift.start_time}")
            s_end = get_datetime(f"{d} {shift.end_time}")
            if s_end <= s_start:
                s_end = add_to_date(s_end, days=1)
            return (
                add_to_date(s_start, minutes=-before_mins),
                add_to_date(s_end, minutes=after_mins),
            )

        w_start, w_end = _window_for_date(checkin_date)
        if w_start <= checkin_dt <= w_end:
            return

        # Cross-midnight shift: also check previous day's shift occurrence
        if get_datetime(f"{checkin_date} {shift.end_time}") <= get_datetime(f"{checkin_date} {shift.start_time}"):
            prev_start, prev_end = _window_for_date(add_to_date(checkin_date, days=-1))
            if prev_start <= checkin_dt <= prev_end:
                return

        # Pre-midnight early check-in for next day's shift (e.g. 23:30 for 00:00 shift)
        if before_mins > 0:
            next_start, next_end = _window_for_date(add_to_date(checkin_date, days=1))
            if next_start <= checkin_dt <= next_end:
                return

        frappe.throw(
            _(
                "Check-in/out at {0} is outside the allowed shift window ({1} to {2}) for {3}."
            ).format(
                checkin_dt.strftime("%d-%m-%Y %H:%M"),
                w_start.strftime("%H:%M"),
                w_end.strftime("%H:%M"),
                shift_name,
            ),
            title=_("Outside Shift Window"),
        )

    def validate_duplicate_in(self):
        if not self.is_new():
            return
        if self.log_type != "IN":
            return
        if not self.employee:
            return
        if self.device_id:
            return
        if getattr(self, "custom_auto_closed", 0):
            return
        if frappe.flags.in_import or getattr(self.flags, "in_import", False):
            return

        # Session user must equal the employee's own user (never Administrator or HR proxy)
        if not frappe.session.user or frappe.session.user == "Administrator":
            return
        emp_user = frappe.db.get_value("Employee", self.employee, "user_id")
        if not emp_user or frappe.session.user != emp_user:
            return

        # Shift must be resolvable and strictly based on log type
        if not self.shift or not self.shift_start:
            return
        determine = frappe.db.get_value("Shift Type", self.shift, "determine_check_in_and_check_out")
        if determine != "Strictly based on Log Type in Employee Checkin":
            return

        # Log time must be within 10 minutes of now (never backfilled)
        time_diff = abs((frappe.utils.now_datetime() - get_datetime(self.time)).total_seconds())
        if time_diff > 600:
            return

        # Row lock on Employee to serialize concurrent check-ins
        frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name=%s FOR UPDATE", self.employee)

        # Query previous logs in this shift instance
        doc_name = self.name or ""
        previous_logs = frappe.db.sql(
            """
            SELECT name, log_type, time, custom_auto_closed
            FROM `tabEmployee Checkin`
            WHERE employee = %s
              AND shift = %s
              AND shift_start = %s
              AND time <= %s
              AND (name != %s OR %s = '')
            ORDER BY time DESC, creation DESC, name DESC
            FOR UPDATE
            """,
            (self.employee, self.shift, self.shift_start, self.time, doc_name, doc_name),
            as_dict=True,
        )

        last_real_log = None
        for log in previous_logs:
            if log.log_type == "OUT" and log.get("custom_auto_closed"):
                continue
            last_real_log = log
            break

        if not last_real_log or last_real_log.log_type != "IN":
            return

        gap = (get_datetime(self.time) - get_datetime(last_real_log.time)).total_seconds()
        if gap < 300:
            frappe.throw(
                _("Duplicate check-in detected. Please wait before checking in again."),
                title=_("Duplicate Check-in"),
            )
        else:
            self.log_type = "OUT"
            self.flags.converted_by_duplicate_in_guard = True

    def after_insert(self):
        if hasattr(super(), "after_insert"):
            super().after_insert()
        if getattr(self.flags, "converted_by_duplicate_in_guard", False):
            self.add_comment(
                "Comment",
                _("log_type changed from IN to OUT by duplicate-IN guard; original value: IN"),
            )

    def block_late_checkout(self):
        if frappe.db.get_single_value("HR Settings", "custom_disable_checkout_window_guard"):
            return

        if (
            self.device_id
            or getattr(self, "custom_auto_closed", 0)
            or frappe.flags.in_import
            or getattr(self.flags, "in_import", False)
        ):
            return

        if self.log_type != "OUT" or not self.employee:
            return

        last_in = frappe.db.get_value(
            "Employee Checkin",
            {"employee": self.employee, "log_type": "IN", "time": ["<", self.time]},
            ["name", "time", "shift", "shift_start", "shift_actual_end"],
            order_by="time desc",
            as_dict=True,
        )
        if not last_in or not last_in.shift:
            return

        shift = frappe.db.get_value(
            "Shift Type",
            last_in.shift,
            ["start_time", "end_time", "allow_check_out_after_shift_end_time"],
            as_dict=True,
        )
        if not shift:
            return

        from hrms_custom.tasks.auto_close_stale_checkins import compute_shift_checkout_cutoff

        cutoff = compute_shift_checkout_cutoff(
            last_in.time,
            shift,
            shift_start=last_in.get("shift_start"),
            shift_actual_end=last_in.get("shift_actual_end"),
        )
        shift_date = getdate(last_in.shift_start or last_in.time)

        if get_datetime(self.time) > cutoff:
            frappe.throw(
                _(
                    "Checkout window for {0} closed at {1}. "
                    "That day will be marked Absent. Please check in for your next shift."
                ).format(shift_date.strftime("%d-%m-%Y"), cutoff.strftime("%H:%M")),
                title=_("Checkout window closed"),
            )

    def validate_distance_from_shift_location(self):
        if self.custom_auto_closed or frappe.flags.in_import or getattr(self.flags, "in_import", False):
            return

        if not frappe.db.get_single_value("HR Settings", "allow_geolocation_tracking"):
            return

        if self.latitude in (None, "") or self.longitude in (None, ""):
            frappe.throw(_("Latitude and longitude values are required for checking in/out."))

        if not self.employee:
            return

        allowed_locations = get_allowed_shift_locations(
            employee=self.employee,
            shift_type=self.shift,
            checkin_time=self.shift_start or self.time,
        )

        if not allowed_locations:
            return

        checkin_latitude = flt(self.latitude)
        checkin_longitude = flt(self.longitude)

        nearest_location = None
        nearest_distance = None

        for location_name in allowed_locations:
            location = frappe.db.get_value(
                "Shift Location",
                location_name,
                ["checkin_radius", "latitude", "longitude", "custom_no_geofence"],
                as_dict=True,
            )

            if not location:
                continue

            if location.custom_no_geofence:
                if frappe.get_meta("Employee Checkin").has_field("custom_validated_shift_location"):
                    self.custom_validated_shift_location = location_name
                return

            if location.latitude in (None, "") or location.longitude in (None, ""):
                continue

            checkin_radius = flt(location.checkin_radius)
            if checkin_radius <= 0:
                continue

            distance = get_distance_between_coordinates(
                flt(location.latitude),
                flt(location.longitude),
                checkin_latitude,
                checkin_longitude,
            )

            if nearest_distance is None or distance < nearest_distance:
                nearest_distance = distance
                nearest_location = location_name

            if distance <= checkin_radius:
                # Store which location matched — only if custom field exists
                if frappe.get_meta("Employee Checkin").has_field("custom_validated_shift_location"):
                    self.custom_validated_shift_location = location_name
                return

        # All locations checked — employee is outside all of them
        if nearest_location:
            frappe.throw(
                _(
                    "You are outside all allowed shift locations. "
                    "Nearest allowed location is {0}, approximately {1} meters away."
                ).format(frappe.bold(nearest_location), round(nearest_distance, 2)),
                exc=CheckinRadiusExceededError,
            )

        frappe.throw(
            _("No valid shift location with latitude, longitude, and radius was found."),
            exc=CheckinRadiusExceededError,
        )


def get_allowed_shift_locations(employee, shift_type, checkin_time):
    checkin_date = getdate(checkin_time)

    # 1. Shift Assignment (shift_location + custom_allowed_shift_locations child table) first
    assignment_filters = {
        "employee": employee,
        "start_date": ["<=", checkin_date],
        "docstatus": 1,
        "status": "Active",
    }
    if shift_type:
        assignment_filters["shift_type"] = shift_type

    assignments = frappe.get_all(
        "Shift Assignment",
        filters=assignment_filters,
        or_filters=[
            ["end_date", ">=", checkin_date],
            ["end_date", "is", "not set"],
        ],
        fields=["name", "shift_location"],
    )

    assignment_locations = [a.shift_location for a in assignments if a.shift_location]
    if assignments and frappe.db.exists("DocType", "Employee Allowed Shift Location Detail"):
        assignment_names = [a.name for a in assignments]
        assignment_locations.extend(
            frappe.get_all(
                "Employee Allowed Shift Location Detail",
                filters={
                    "parent": ["in", assignment_names],
                    "parenttype": "Shift Assignment",
                    "parentfield": "custom_allowed_shift_locations",
                },
                pluck="shift_location",
            )
        )

    assignment_locations = remove_duplicates(assignment_locations)
    if assignment_locations:
        return assignment_locations

    # 2. Fallback: Employee Allowed Shift Location (Employee-level -> Company-level)
    if frappe.db.exists("DocType", "Employee Allowed Shift Location"):
        employee_locations = get_locations_from_allowed_location_docs(
            {
                "employee": employee,
                "shift_type": shift_type,
                "enabled": 1,
                "from_date": ["<=", checkin_date],
            },
            checkin_date,
        )

        if employee_locations:
            return employee_locations

        company = frappe.db.get_value("Employee", employee, "company")
        if company:
            company_locations = get_locations_from_allowed_location_docs(
                {
                    "applies_to": "Company",
                    "company": company,
                    "shift_type": shift_type,
                    "enabled": 1,
                    "from_date": ["<=", checkin_date],
                },
                checkin_date,
            )

            if company_locations:
                return company_locations

    return []


def get_locations_from_allowed_location_docs(filters, checkin_date):
    docs = frappe.get_all(
        "Employee Allowed Shift Location",
        filters=filters,
        or_filters=[
            ["to_date", ">=", checkin_date],
            ["to_date", "is", "not set"],
        ],
        fields=["name", "shift_location"],
    )

    if not docs:
        return []

    locations = [doc.shift_location for doc in docs if doc.shift_location]
    parent_names = [doc.name for doc in docs]

    if frappe.db.exists("DocType", "Employee Allowed Shift Location Detail"):
        locations.extend(
            frappe.get_all(
                "Employee Allowed Shift Location Detail",
                filters={
                    "parent": ["in", parent_names],
                    "parenttype": "Employee Allowed Shift Location",
                    "parentfield": "locations",
                },
                pluck="shift_location",
            )
        )

    return remove_duplicates(locations)


def remove_duplicates(values):
    result = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result
