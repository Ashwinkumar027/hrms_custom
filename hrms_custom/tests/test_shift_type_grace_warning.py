from unittest.mock import patch
import frappe
from frappe.tests.classes.integration_test_case import IntegrationTestCase
from hrms_custom.overrides.shift_type import CustomShiftType


class TestShiftTypeGraceWarning(IntegrationTestCase):
    """
    Tests for Group 5 Step B1: Non-blocking warning on Shift Type save
    when custom_late_entry_grace_day_time_limit <= late_entry_grace_period.
    """

    _DEFAULT_SHIFT_TYPE_KWARGS = {
        "start_time": "09:00:00",
        "end_time": "18:00:00",
        "enable_late_entry_marking": 1,
        "late_entry_grace_period": 15,
        "custom_late_entry_grace_days": 5,
        "custom_late_entry_grace_day_time_limit": 15,
    }

    def setUp(self):
        super().setUp()
        self.created_shift_types = []

    def tearDown(self):
        for name in getattr(self, "created_shift_types", []):
            if frappe.db.exists("Shift Type", name):
                frappe.delete_doc("Shift Type", name, force=1, ignore_permissions=True)
        super().tearDown()

    def _make_shift_type(self, **kwargs):
        """Build an in-memory Shift Type with valid distinct start and end times, but no name set."""
        d = {
            "doctype": "Shift Type",
            "__islocal": 1,
            **self._DEFAULT_SHIFT_TYPE_KWARGS,
        }
        d.update(kwargs)
        return frappe.get_doc(d)

    def test_t_guard_make_shift_type_keys_exist_in_meta(self):
        """Guard test: every key in _make_shift_type (other than doctype and __islocal) must exist in meta."""
        meta = frappe.get_meta("Shift Type")
        for key in self._DEFAULT_SHIFT_TYPE_KWARGS.keys():
            self.assertTrue(
                meta.has_field(key),
                f"Key '{key}' used in _make_shift_type is not a field on Shift Type DocType!",
            )

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_real_save_warning(self, mock_msgprint):
        """Real-save test: insert Shift Type via __newname with warning config; save succeeds and warns with shift name."""
        shift_name = "Test Real Save Warning Shift"
        self.created_shift_types.append(shift_name)

        doc = frappe.get_doc({
            "doctype": "Shift Type",
            "__newname": shift_name,
            "start_time": "09:00:00",
            "end_time": "18:00:00",
            "enable_late_entry_marking": 1,
            "custom_late_entry_grace_days": 5,
            "late_entry_grace_period": 16,
            "custom_late_entry_grace_day_time_limit": 16,
        })
        doc.insert()

        self.assertEqual(doc.name, shift_name)
        self.assertEqual(mock_msgprint.call_count, 1)
        args, kwargs = mock_msgprint.call_args
        self.assertEqual(kwargs.get("indicator"), "orange")
        message_text = args[0] if args else kwargs.get("msg", "")
        self.assertIn(shift_name, message_text)

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_real_save_no_warning(self, mock_msgprint):
        """Real-save test: insert Shift Type via __newname with limit 30; save succeeds without warning."""
        shift_name = "Test Real Save No Warning Shift"
        self.created_shift_types.append(shift_name)

        doc = frappe.get_doc({
            "doctype": "Shift Type",
            "__newname": shift_name,
            "start_time": "09:00:00",
            "end_time": "18:00:00",
            "enable_late_entry_marking": 1,
            "custom_late_entry_grace_days": 5,
            "late_entry_grace_period": 16,
            "custom_late_entry_grace_day_time_limit": 30,
        })
        doc.insert()

        self.assertEqual(doc.name, shift_name)
        mock_msgprint.assert_not_called()

    def test_t0_shift_type_wiring(self):
        """T0: frappe.get_doc for a Shift Type dict returns an instance of CustomShiftType."""
        doc = self._make_shift_type()
        self.assertIsInstance(doc, CustomShiftType)

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t1_msgprint_called_equal_limit_and_period(self, mock_msgprint):
        """T1: msgprint IS called: late marking on, grace days above 0, time limit equal to grace period."""
        doc = self._make_shift_type(
            enable_late_entry_marking=1,
            custom_late_entry_grace_days=5,
            late_entry_grace_period=15,
            custom_late_entry_grace_day_time_limit=15,
        )
        doc.validate()
        self.assertEqual(mock_msgprint.call_count, 1)
        args, kwargs = mock_msgprint.call_args
        self.assertEqual(kwargs.get("indicator"), "orange")
        message_text = args[0] if args else kwargs.get("msg", "")
        self.assertIn("New Shift Type", message_text)

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t2_msgprint_called_zero_limit_positive_period(self, mock_msgprint):
        """T2: msgprint IS called: time limit 0 and grace period above 0."""
        doc = self._make_shift_type(
            enable_late_entry_marking=1,
            custom_late_entry_grace_days=5,
            late_entry_grace_period=15,
            custom_late_entry_grace_day_time_limit=0,
        )
        doc.validate()
        self.assertEqual(mock_msgprint.call_count, 1)
        _, kwargs = mock_msgprint.call_args
        self.assertEqual(kwargs.get("indicator"), "orange")

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t3_msgprint_called_none_limit_effective_zero(self, mock_msgprint):
        """T3: msgprint behaviour for a None time limit (effective value is 0, <= 15)."""
        doc = self._make_shift_type(
            enable_late_entry_marking=1,
            custom_late_entry_grace_days=5,
            late_entry_grace_period=15,
            custom_late_entry_grace_day_time_limit=None,
        )
        doc.validate()
        self.assertEqual(mock_msgprint.call_count, 1)
        _, kwargs = mock_msgprint.call_args
        self.assertEqual(kwargs.get("indicator"), "orange")

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t4_msgprint_called_limit_below_period(self, mock_msgprint):
        """T4: msgprint IS called: time limit below the grace period."""
        doc = self._make_shift_type(
            enable_late_entry_marking=1,
            custom_late_entry_grace_days=5,
            late_entry_grace_period=20,
            custom_late_entry_grace_day_time_limit=10,
        )
        doc.validate()
        self.assertEqual(mock_msgprint.call_count, 1)
        _, kwargs = mock_msgprint.call_args
        self.assertEqual(kwargs.get("indicator"), "orange")

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t5_msgprint_not_called_limit_above_period(self, mock_msgprint):
        """T5: msgprint is NOT called: time limit above the grace period."""
        doc = self._make_shift_type(
            enable_late_entry_marking=1,
            custom_late_entry_grace_days=5,
            late_entry_grace_period=15,
            custom_late_entry_grace_day_time_limit=30,
        )
        doc.validate()
        mock_msgprint.assert_not_called()

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t6_msgprint_not_called_grace_days_zero(self, mock_msgprint):
        """T6: msgprint is NOT called: grace days 0."""
        doc = self._make_shift_type(
            enable_late_entry_marking=1,
            custom_late_entry_grace_days=0,
            late_entry_grace_period=15,
            custom_late_entry_grace_day_time_limit=15,
        )
        doc.validate()
        mock_msgprint.assert_not_called()

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t7_msgprint_not_called_late_marking_off(self, mock_msgprint):
        """T7: msgprint is NOT called: late marking off (grace days above 0, time limit 0, period 0)."""
        doc = self._make_shift_type(
            enable_late_entry_marking=0,
            custom_late_entry_grace_days=5,
            late_entry_grace_period=0,
            custom_late_entry_grace_day_time_limit=0,
        )
        doc.validate()
        mock_msgprint.assert_not_called()

    @patch("hrms_custom.overrides.shift_type.frappe.msgprint")
    def test_t8_validate_does_not_raise_or_mutate_fields(self, mock_msgprint):
        """T8: validate does not raise and does not change any field value in any case above."""
        cases = [
            {"enable_late_entry_marking": 1, "custom_late_entry_grace_days": 5, "late_entry_grace_period": 15, "custom_late_entry_grace_day_time_limit": 15},
            {"enable_late_entry_marking": 1, "custom_late_entry_grace_days": 5, "late_entry_grace_period": 15, "custom_late_entry_grace_day_time_limit": 0},
            {"enable_late_entry_marking": 1, "custom_late_entry_grace_days": 5, "late_entry_grace_period": 15, "custom_late_entry_grace_day_time_limit": None},
            {"enable_late_entry_marking": 1, "custom_late_entry_grace_days": 5, "late_entry_grace_period": 20, "custom_late_entry_grace_day_time_limit": 10},
            {"enable_late_entry_marking": 1, "custom_late_entry_grace_days": 5, "late_entry_grace_period": 15, "custom_late_entry_grace_day_time_limit": 30},
            {"enable_late_entry_marking": 1, "custom_late_entry_grace_days": 0, "late_entry_grace_period": 15, "custom_late_entry_grace_day_time_limit": 15},
            {"enable_late_entry_marking": 0, "custom_late_entry_grace_days": 5, "late_entry_grace_period": 0, "custom_late_entry_grace_day_time_limit": 0},
        ]
        for c in cases:
            doc = self._make_shift_type(**c)
            orig_marking = doc.enable_late_entry_marking
            orig_days = doc.custom_late_entry_grace_days
            orig_period = doc.late_entry_grace_period
            orig_limit = doc.custom_late_entry_grace_day_time_limit

            doc.validate()

            self.assertEqual(doc.enable_late_entry_marking, orig_marking)
            self.assertEqual(doc.custom_late_entry_grace_days, orig_days)
            self.assertEqual(doc.late_entry_grace_period, orig_period)
            self.assertEqual(doc.custom_late_entry_grace_day_time_limit, orig_limit)
