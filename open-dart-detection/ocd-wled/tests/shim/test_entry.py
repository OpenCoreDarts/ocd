"""The packaged entry: `python3 -m ocd_wled.shim`, and the unit that runs it.

Importing the package must not open SPI. The unit is what a board actually starts.
"""
import pathlib

PKG = pathlib.Path(__file__).resolve().parents[2]


def test_package_imports_without_opening_spi():
    from ocd_wled.shim import api
    assert api.app.title == "ocd-wled"
    assert callable(api.main)


def _trainer_tie_lines(unit: str) -> list[str]:
    """systemd edges that would start or stop this unit with the trainer.

    The pydeps directory is named ocd-core and is how the process imports
    fastapi. That path is not a unit dependency.
    """
    keys = ("After=", "Requires=", "Requisite=", "PartOf=", "WantedBy=", "Wants=", "BindsTo=", "Before=")
    hits = []
    for raw in unit.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "ocd-core" in line and any(key in line for key in keys):
            hits.append(line)
    return hits


def test_unit_runs_the_module_as_ocd_led():
    unit = (PKG / "packaging" / "ocd-wled-shim.service").read_text()
    assert "ExecStart=/usr/bin/python3 -m ocd_wled.shim" in unit
    assert "User=ocd-led" in unit
    assert "Group=ocd-led" in unit
    assert "EnvironmentFile=-/etc/ocd-wled-shim.conf" in unit
    assert "WorkingDirectory=/opt/ocd-wled" in unit
    assert "Environment=PYTHONPATH=/usr/lib/ocd-core/pydeps" in unit
    assert _trainer_tie_lines(unit) == []
