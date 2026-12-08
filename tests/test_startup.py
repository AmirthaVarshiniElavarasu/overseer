"""Starting the web app on a brand-new database must still create the sign-in accounts."""
from overseer import webapp
from overseer.auth import get_user


def test_accounts_are_created_on_a_fresh_database(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERSEER_DB", str(tmp_path / "fresh.db"))    # no tables yet
    webapp.prepare_database()
    assert {get_user(u)["role"] for u in ("admin", "manager", "junior")} == {
        "admin", "manager", "junior"}
    webapp.prepare_database()                                         # safe to repeat


def test_real_inboxes_are_used_only_when_real_email_is_on(tmp_path, monkeypatch):
    import json
    from overseer import planner
    local = tmp_path / "vendors.local.json"
    local.write_text(json.dumps({"_all_team": "x", "TEST-VENDOR-A": {"email": "team@example.org"}}))
    monkeypatch.setattr(planner, "_LOCAL_FILE", local)
    monkeypatch.setattr(planner, "_VENDOR_DB", {})
    monkeypatch.delenv("OVERSEER_SMTP_HOST", raising=False)
    assert planner.recipient_for("TEST-VENDOR-A") == "contact@vendor-a.invalid"
    monkeypatch.setattr(planner, "_VENDOR_DB", {})
    monkeypatch.setenv("OVERSEER_SMTP_HOST", "smtp.example.org")
    assert planner.recipient_for("TEST-VENDOR-A") == "team@example.org"
    assert planner._load_vendor_db()["TEST-VENDOR-A"]["name"]       # names still from vendors.json
