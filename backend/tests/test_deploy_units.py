from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def service_settings(name: str) -> dict[str, str]:
    lines = (DEPLOY / name).read_text().splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    return {key.strip(): value.strip() for key, value in pairs}


# Regression (PP-1455): the site ran as root, so any bug in the app was a root shell.
def test_site_runs_as_its_own_user_without_capabilities() -> None:
    unit = service_settings("alta-bankruptcy.service")
    wanted = {"User": "alta", "CapabilityBoundingSet": "", "NoNewPrivileges": "yes"}
    assert {key: unit.get(key) for key in wanted} == wanted


def test_site_cannot_see_home_or_write_the_system() -> None:
    unit = service_settings("alta-bankruptcy.service")
    assert (unit.get("ProtectHome"), unit.get("ProtectSystem")) == ("yes", "strict")


def test_archive_check_cannot_see_home() -> None:
    assert service_settings("alta-aod-check.service").get("ProtectHome") == "yes"
