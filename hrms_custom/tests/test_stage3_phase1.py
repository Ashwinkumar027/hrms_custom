import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from frappe.utils import get_datetime

from hrms_custom.overrides.employee_checkin import get_allowed_shift_locations
from hrms_custom.www.hrms import get_context as hrms_get_context


class TestStage3Phase1(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")

        cls.company = frappe.db.get_value("Company", {}, "name") or "AIONION CAPITAL (Demo)"
        cls.holiday_list = frappe.db.get_value("Company", cls.company, "default_holiday_list")

        # Unique suffix to avoid collisions
        cls.tag = "S3P1"

        # Shift Type WITH auto-attendance and 60-min windows (09:00 - 18:00 -> 08:00 - 19:00)
        cls.shift_window = f"_Test_{cls.tag}_WindowShift"
        if not frappe.db.exists("Shift Type", cls.shift_window):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": cls.shift_window,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "enable_auto_attendance": 1,
                "begin_check_in_before_shift_start_time": 60,
                "allow_check_out_after_shift_end_time": 60,
                "determine_check_in_and_check_out": "Strictly based on Log Type in Employee Checkin",
                "holiday_list": cls.holiday_list,
            }).insert(ignore_permissions=True)

        # Shift Type WITHOUT auto-attendance (like Corona shift)
        cls.shift_no_aa = f"_Test_{cls.tag}_NoAAShift"
        if not frappe.db.exists("Shift Type", cls.shift_no_aa):
            frappe.get_doc({
                "doctype": "Shift Type",
                "name": cls.shift_no_aa,
                "start_time": "09:00:00",
                "end_time": "18:00:00",
                "enable_auto_attendance": 0,
                "holiday_list": cls.holiday_list,
            }).insert(ignore_permissions=True)

        # Shift Locations
        cls.locs = []
        for idx, (lat, lng) in enumerate([(13.0827, 80.2707), (13.0500, 80.2500), (13.0600, 80.2600), (13.0700, 80.2800)], 1):
            loc_name = f"_Test_{cls.tag}_Loc_{idx}"
            if not frappe.db.exists("Shift Location", loc_name):
                frappe.get_doc({
                    "doctype": "Shift Location",
                    "location_name": loc_name,
                    "checkin_radius": 200,
                    "latitude": lat,
                    "longitude": lng,
                }).insert(ignore_permissions=True)
            cls.locs.append(loc_name)

        # Test Employee
        cls.emp_doc = frappe.get_doc({
            "doctype": "Employee",
            "first_name": f"Test{cls.tag}",
            "last_name": "Employee",
            "gender": "Male",
            "date_of_birth": "1995-01-01",
            "date_of_joining": "2026-01-01",
            "company": cls.company,
            "status": "Active",
            "holiday_list": cls.holiday_list,
            "employee_number": f"TEST-{cls.tag}-001",
            "custom_roles_responsibilities": "Testing",
            "ctc": 500000,
        }).insert(ignore_permissions=True)
        cls.emp = cls.emp_doc.name

        # Submit Shift Assignment for window shift
        cls.sa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": cls.emp,
            "shift_type": cls.shift_window,
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
            "status": "Active",
            "shift_location": cls.locs[0],
        }).insert(ignore_permissions=True)
        cls.sa.submit()

    def _make_checkin(self, time_str, log_type="IN", **kwargs):
        doc = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime(time_str),
            "log_type": log_type,
            "latitude": 13.0827,
            "longitude": 80.2707,
            **kwargs,
        })
        return doc.insert(ignore_permissions=True)

    # ---- Item 1: Out-of-window check-in guard ----

    def test_01_blocks_in_before_shift_window(self):
        with self.assertRaisesRegex(frappe.ValidationError, "outside the allowed shift window"):
            self._make_checkin("2026-12-10 07:59:00", log_type="IN")

    def test_02_blocks_in_after_shift_window(self):
        with self.assertRaisesRegex(frappe.ValidationError, "outside the allowed shift window"):
            self._make_checkin("2026-12-10 19:01:00", log_type="IN")

    def test_03_blocks_out_outside_shift_window(self):
        with self.assertRaisesRegex(frappe.ValidationError, "outside the allowed shift window"):
            self._make_checkin("2026-12-10 07:59:00", log_type="OUT")
        with self.assertRaisesRegex(frappe.ValidationError, "outside the allowed shift window"):
            self._make_checkin("2026-12-10 19:01:00", log_type="OUT")

    def test_04_allows_in_and_out_inside_window(self):
        c_in = self._make_checkin("2026-12-10 08:30:00", log_type="IN")
        c_out = self._make_checkin("2026-12-10 18:30:00", log_type="OUT")
        self.assertTrue(c_in.name)
        self.assertTrue(c_out.name)

    def test_05_skips_device_id_in_import_auto_closed_and_windowless_shift(self):
        # device_id exempt
        c_bio = self._make_checkin("2026-12-10 07:00:00", log_type="IN", device_id="BIO-1")
        self.assertTrue(c_bio.name)

        # in_import exempt
        doc_imp = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": self.emp,
            "time": get_datetime("2026-12-10 07:05:00"),
            "log_type": "IN",
            "latitude": 13.0827,
            "longitude": 80.2707,
        })
        doc_imp.flags.in_import = True
        doc_imp.insert(ignore_permissions=True)
        self.assertTrue(doc_imp.name)

        # custom_auto_closed exempt
        c_auto = self._make_checkin("2026-12-10 23:59:00", log_type="OUT", custom_auto_closed=1)
        self.assertTrue(c_auto.name)

        # shift without auto-attendance exempt
        sa_no_aa = frappe.get_doc({
            "doctype": "Shift Assignment",
            "employee": self.emp,
            "shift_type": self.shift_no_aa,
            "start_date": "2026-11-01",
            "end_date": "2026-11-30",
            "status": "Active",
            "shift_location": self.locs[0],
        }).insert(ignore_permissions=True)
        sa_no_aa.submit()
        c_noaa = self._make_checkin("2026-11-10 03:00:00", log_type="IN")
        self.assertTrue(c_noaa.name)

    # ---- Item 2: Shift Assignment editable multi-location & precedence ----

    def test_06_shift_assignment_allows_on_submit_location_and_child_table(self):
        sa_doc = frappe.get_doc("Shift Assignment", self.sa.name)
        sa_doc.shift_location = self.locs[1]
        sa_doc.append("custom_allowed_shift_locations", {"shift_location": self.locs[2]})
        sa_doc.save(ignore_permissions=True)
        sa_doc.reload()
        self.assertEqual(sa_doc.shift_location, self.locs[1])
        self.assertEqual([r.shift_location for r in sa_doc.custom_allowed_shift_locations], [self.locs[2]])

    def test_07_get_allowed_shift_locations_precedence(self):
        # Clean up any leftover test EASL docs for this shift
        for existing_easl in frappe.get_all(
            "Employee Allowed Shift Location",
            filters={"shift_type": self.shift_window},
            pluck="name",
        ):
            frappe.delete_doc("Employee Allowed Shift Location", existing_easl, force=True, ignore_permissions=True)

        # Employee-level & Company-level Employee Allowed Shift Location exist
        easl_emp = frappe.get_doc({
            "doctype": "Employee Allowed Shift Location",
            "applies_to": "Employee",
            "employee": self.emp,
            "shift_type": self.shift_window,
            "enabled": 1,
            "from_date": "2026-12-01",
            "to_date": "2026-12-31",
            "locations": [{"shift_location": self.locs[0]}],
        }).insert(ignore_permissions=True)

        easl_comp = frappe.get_doc({
            "doctype": "Employee Allowed Shift Location",
            "applies_to": "Company",
            "company": self.emp_doc.company,
            "shift_type": self.shift_window,
            "enabled": 1,
            "from_date": "2026-12-01",
            "to_date": "2026-12-31",
            "locations": [{"shift_location": self.locs[3]}],
        }).insert(ignore_permissions=True)

        # 1. Shift Assignment has locations -> takes precedence over Employee Allowed Shift Location
        sa_doc = frappe.get_doc("Shift Assignment", self.sa.name)
        sa_doc.shift_location = self.locs[1]
        sa_doc.append("custom_allowed_shift_locations", {"shift_location": self.locs[2]})
        sa_doc.save(ignore_permissions=True)

        locs = get_allowed_shift_locations(self.emp, self.shift_window, "2026-12-10 09:00:00")
        self.assertEqual(locs, [self.locs[1], self.locs[2]])

        # 2. Clear Shift Assignment locations -> falls back to Employee-level, then Company-level
        sa_doc.shift_location = None
        sa_doc.custom_allowed_shift_locations = []
        sa_doc.save(ignore_permissions=True)

        locs_emp_fallback = get_allowed_shift_locations(self.emp, self.shift_window, "2026-12-10 09:00:00")
        self.assertEqual(locs_emp_fallback, [self.locs[0]])

        easl_emp.enabled = 0
        easl_emp.save(ignore_permissions=True)
        locs_comp_fallback = get_allowed_shift_locations(self.emp, self.shift_window, "2026-12-10 09:00:00")
        self.assertEqual(locs_comp_fallback, [self.locs[3]])

    # ---- Item 3: Aionion HR branding in Mobile PWA ----

    def test_08_pwa_context_renames_frappe_hr_to_aionion_hr(self):
        ctx = hrms_get_context(frappe._dict())
        self.assertIn("<title>Aionion HR</title>", ctx.stock_html)
        self.assertIn('content="Aionion HR"', ctx.stock_html)
        msgs = ctx.boot.get("__messages", {})
        self.assertEqual(msgs.get("Frappe HR"), "Aionion HR")
        self.assertEqual(msgs.get("Login to Frappe HR"), "Login to Aionion HR")
        self.assertEqual(msgs.get("Install Frappe HR"), "Install Aionion HR")
