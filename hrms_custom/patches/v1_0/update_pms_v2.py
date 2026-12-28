from hrms_custom.patches.v1_0.setup_pms_module import execute as run_setup


def execute():
	"""Re-apply PMS custom fields, labels, cycle period backfill, and print format."""
	run_setup()
