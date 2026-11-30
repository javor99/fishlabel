import threading

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.errors import InvalidInput
from app.domain.models import Role
from app.infrastructure.security import ScryptHasher
from app.main import create_app
from app.services.auth_service import LoginThrottle

from .conftest import FakeTracker


class Clock:
    def __init__(self, t=1_000_000.0): self.t = t
    def __call__(self): return self.t


def make_app(tmp_path, **kw):
    static = tmp_path / "static"; (static / "js").mkdir(parents=True, exist_ok=True)
    (static / "login.html").write_text("<html>login</html>"); (static / "index.html").write_text("<html>app</html>")
    (static / "js" / "main.js").write_text("console.log('secret app code')")
    cfg = Settings(data_dir=tmp_path / "d", static_dir=static, auth_enabled=True, scrypt_n=16, login_max_failures=3, **kw)
    app = create_app(cfg, tracker=FakeTracker())
    a = app.state.container.auth_service
    a.create_user("Ivor", "ivor", Role.ADMIN); a.create_user("Anemo 1", "anemo1"); a.create_user("Anemo 2", "anemo2")
    return app


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def browser(app):                      # one TestClient == one browser with its own cookie jar
    return TestClient(app, follow_redirects=False)


def login(app, password):
    c = browser(app); r = c.post("/api/login", json={"password": password}); return c, r


# ------------------------------------------------------------------ everything is behind the login
def test_strangers_get_nothing_but_the_login_page(app):
    c = browser(app)
    assert c.get("/api/videos").status_code == 401 and c.get("/api/labels").status_code == 401
    assert c.get("/media/abc/video.mp4").status_code == 401 and c.get("/api/activity").status_code == 401
    assert c.get("/js/main.js").status_code == 401 and c.get("/style.css").status_code == 401           # not even the app's own code
    r = c.get("/", headers={"accept": "text/html"})
    assert r.status_code == 302 and r.headers["location"] == "/login"                                    # browsers are sent to sign in
    assert c.get("/login").status_code == 200 and "login" in c.get("/login").text
    assert c.get("/healthz").json() == {"ok": True}
    assert c.get("/docs").status_code in (404, 401) and c.get("/openapi.json").status_code in (404, 401)  # no API map either
    assert c.put("/api/videos/x/annotations", json=[]).status_code == 401 and c.post("/api/videos").status_code == 401
    assert c.get("/api/session").json() == {"authenticated": False, "auth": True}


def test_password_alone_signs_you_into_the_right_account(app):
    for pw, name, role in (("ivor", "Ivor", "admin"), ("anemo1", "Anemo 1", "member"), ("anemo2", "Anemo 2", "member")):
        c, r = login(app, pw)
        assert r.status_code == 200 and r.json()["user"]["name"] == name and r.json()["user"]["role"] == role
        assert c.get("/api/session").json()["user"] == {"id": r.json()["user"]["id"], "name": name, "role": role}
        assert c.get("/api/videos").status_code == 200 and c.get("/js/main.js").status_code == 200
        assert c.get("/login").headers["location"] == "/"                                                 # already in: skip the login page


def test_wrong_password_and_cookie_flags(app):
    c, r = login(app, "nope")
    assert r.status_code == 401 and "fl_session" not in r.cookies and c.get("/api/videos").status_code == 401
    _, ok = login(app, "ivor")
    cookie = ok.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie                   # Secure only behind HTTPS
    assert "password_hash" not in ok.text and "scrypt" not in ok.text


def test_secure_cookie_and_hsts_when_deployed_behind_https(tmp_path):
    app = make_app(tmp_path, cookie_secure=True)
    _, ok = login(app, "ivor")
    assert "secure" in ok.headers["set-cookie"].lower()
    assert "max-age=31536000" in ok.headers["strict-transport-security"]


def test_security_headers_on_every_response(app):
    for r in (browser(app).get("/login"), browser(app).get("/api/videos"), browser(app).get("/", headers={"accept": "text/html"})):
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
        assert "default-src 'self'" in r.headers["content-security-policy"] and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "strict-transport-security" not in browser(app).get("/login").headers


# ------------------------------------------------------------------ brute force
def test_lockout_after_repeated_wrong_passwords_even_for_the_right_one(app):
    clock = Clock(); app.state.container.auth_service.throttle.clock = clock
    for _ in range(3):
        assert login(app, "guess")[1].status_code == 401
    r = login(app, "ivor")[1]                                                                             # correct, but locked out
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0 and r.json()["retry_after"] > 0
    clock.t += 601
    assert login(app, "ivor")[1].status_code == 200                                                       # window passed


def test_global_lockout_stops_a_distributed_guesser():
    t = LoginThrottle(max_failures=5, window=600, global_max=6, clock=Clock())
    for i in range(6):
        t.failure(f"10.0.0.{i}")
    from app.domain.errors import TooManyAttempts
    with pytest.raises(TooManyAttempts):
        t.check("10.9.9.9")                                                                               # a brand-new address is also refused


def test_success_clears_the_failure_count():
    t = LoginThrottle(max_failures=3, clock=Clock())
    t.failure("a"); t.failure("a"); t.success("a"); t.failure("a"); t.failure("a")
    t.check("a")                                                                                          # 2 < 3: not locked


# ------------------------------------------------------------------ sessions
def test_logout_and_expiry_and_sliding_sessions(app):
    a = app.state.container.auth_service; clock = Clock(); a.clock = clock
    c, _ = login(app, "ivor")
    assert c.get("/api/videos").status_code == 200
    clock.t += 3 * 86400; assert c.get("/api/videos").status_code == 200                                 # in use: stays valid
    clock.t += 15 * 86400; assert c.get("/api/videos").status_code == 401                                # idle > 14 days: expired
    c2, _ = login(app, "ivor"); c2.post("/api/logout")
    assert c2.get("/api/videos").status_code == 401                                                       # the server forgot it, not just the browser


def test_five_people_can_be_signed_in_at_once_even_on_three_accounts(app):
    clients = [login(app, pw)[0] for pw in ("ivor", "anemo1", "anemo1", "anemo2", "anemo2")]
    assert all(c.get("/api/videos").status_code == 200 for c in clients)
    clients[1].post("/api/logout")
    assert clients[1].get("/api/videos").status_code == 401 and clients[2].get("/api/videos").status_code == 200   # others unaffected


def test_parallel_logins_and_requests_do_not_error(app):
    errors, lock = [], threading.Lock()

    def work(pw):
        try:
            c, r = login(app, pw)
            assert r.status_code == 200
            for _ in range(5):
                assert c.get("/api/videos").status_code == 200 and c.get("/api/activity").status_code == 200
        except Exception as e:  # noqa: BLE001
            with lock: errors.append(repr(e))
    ts = [threading.Thread(target=work, args=(pw,)) for pw in ("ivor", "anemo1", "anemo2", "anemo1", "ivor")]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errors == []


# ------------------------------------------------------------------ roles
def test_only_admins_manage_accounts_and_species(app):
    member, _ = login(app, "anemo1"); admin, _ = login(app, "ivor")
    for call in (lambda c: c.get("/api/admin/users"), lambda c: c.post("/api/admin/users", json={"name": "x", "password": "abcd"}),
                 lambda c: c.get("/api/admin/overview"), lambda c: c.post("/api/labels/delete", json={"name": "Shark"}),
                 lambda c: c.post("/api/labels/rename", json={"old": "Shark", "new": "S"})):
        assert call(member).status_code == 403 and call(admin).status_code != 403
    names = [l["name"] for l in admin.get("/api/labels").json()]
    assert member.put("/api/labels", json=[{"name": n, "color": "#fff"} for n in names + ["Tuna"]]).status_code == 200     # may add
    assert member.put("/api/labels", json=[{"name": n, "color": "#fff"} for n in names[:-1]]).status_code == 403            # may not remove


def test_members_change_only_their_own_videos(app, sample_video):
    from .conftest import upload_and_wait   # noqa: F401  (conftest's helper expects a TestClient; do it by hand)
    a, _ = login(app, "anemo1"); b, _ = login(app, "anemo2"); admin, _ = login(app, "ivor")
    vid = a.post("/api/videos?name=mine.avi", content=sample_video.read_bytes()).json()["id"]
    assert b.patch(f"/api/videos/{vid}", json={"name": "stolen"}).status_code == 403
    assert b.delete(f"/api/videos/{vid}").status_code == 403
    assert a.patch(f"/api/videos/{vid}", json={"name": "renamed"}).status_code == 200
    assert admin.patch(f"/api/videos/{vid}", json={"name": "admin-renamed"}).status_code == 200
    assert a.delete(f"/api/videos/{vid}").status_code == 200


def test_admin_can_manage_accounts_with_safety_rules(app):
    admin, _ = login(app, "ivor")
    me = admin.get("/api/session").json()["user"]["id"]
    new = admin.post("/api/admin/users", json={"name": "Anemo 3", "password": "anemo3"}).json()
    assert new["role"] == "member" and "password" not in str(new) and login(app, "anemo3")[1].status_code == 200
    assert admin.post("/api/admin/users", json={"name": "Dupe", "password": "anemo1"}).status_code == 422        # passwords must be unique
    assert admin.post("/api/admin/users", json={"name": "anemo 1", "password": "zzzz1"}).status_code == 422       # names too (any case)
    assert admin.post("/api/admin/users", json={"name": "Short", "password": "abc"}).status_code == 422           # min length
    victim, _ = login(app, "anemo3")
    admin.patch(f"/api/admin/users/{new['id']}", json={"password": "newpass3"})
    assert victim.get("/api/videos").status_code == 401                                                            # password change signs them out
    assert login(app, "anemo3")[1].status_code == 401 and login(app, "newpass3")[1].status_code == 200
    admin.patch(f"/api/admin/users/{new['id']}", json={"active": False})
    assert login(app, "newpass3")[1].status_code == 401                                                            # disabled accounts can't sign in
    assert admin.delete(f"/api/admin/users/{me}").status_code == 403                                              # not yourself
    assert admin.patch(f"/api/admin/users/{me}", json={"role": "member"}).status_code == 403                       # nor the last admin
    assert admin.delete(f"/api/admin/users/{new['id']}").status_code == 200
    assert [u["name"] for u in admin.get("/api/admin/users").json()] == ["Ivor", "Anemo 1", "Anemo 2"]


def test_users_change_their_own_password(app):
    c, _ = login(app, "anemo1")
    assert c.post("/api/session/password", json={"current": "wrong", "new": "fresh1"}).status_code == 401
    assert c.post("/api/session/password", json={"current": "anemo1", "new": "anemo2"}).status_code == 422        # taken by another account
    assert c.post("/api/session/password", json={"current": "anemo1", "new": "fresh1"}).status_code == 200
    assert login(app, "anemo1")[1].status_code == 401 and login(app, "fresh1")[1].status_code == 200


# ------------------------------------------------------------------ cross-site requests
def test_cross_site_changes_are_blocked(app):
    c, _ = login(app, "ivor")
    assert c.post("/api/labels", json=[], headers={"origin": "https://evil.example"}).status_code == 403
    assert c.put("/api/labels", json=[{"name": "Fish", "color": "#fff"}], headers={"origin": "https://evil.example"}).status_code == 403
    assert c.put("/api/labels", json=[{"name": "Fish", "color": "#fff"}], headers={"origin": "http://testserver"}).status_code == 200   # same site
    assert c.get("/api/labels", headers={"origin": "https://evil.example"}).status_code == 200                      # reads are not state changes


def test_allowed_origins_can_be_configured(tmp_path):
    app = make_app(tmp_path, allowed_origins=("https://labels.example.org",))
    c, _ = login(app, "ivor")
    assert c.put("/api/labels", json=[{"name": "Fish", "color": "#fff"}], headers={"origin": "https://labels.example.org"}).status_code == 200


# ------------------------------------------------------------------ building blocks
def test_scrypt_hashes_are_salted_and_verify_correctly():
    h = ScryptHasher(n=16); a, b = h.hash("same"), h.hash("same")
    assert a != b and h.verify("same", a) and h.verify("same", b) and not h.verify("other", a) and "same" not in a


def test_first_start_creates_an_admin_from_the_environment(tmp_path):
    static = tmp_path / "s"; static.mkdir(); (static / "login.html").write_text("x")
    cfg = Settings(data_dir=tmp_path / "d", static_dir=static, scrypt_n=16, bootstrap_admin_password="first-pass")
    with TestClient(create_app(cfg, tracker=FakeTracker())) as c:
        u = c.post("/api/login", json={"password": "first-pass"}).json()["user"]
        assert u["name"] == "Admin" and u["role"] == "admin"


def test_account_cli(tmp_path, monkeypatch, capsys):
    from app import manage
    monkeypatch.setenv("FISHLABEL_DATA", str(tmp_path / "d")); monkeypatch.setenv("PW", "cli-pass")
    assert manage.main(["create-user", "Cli User", "--role", "admin", "--password-env", "PW"]) == 0
    assert manage.main(["list"]) == 0 and "Cli User" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="already an account"):
        manage.main(["create-user", "cli user", "--password-env", "PW"])
    monkeypatch.setenv("PW2", "second-pass")
    assert manage.main(["create-user", "Second", "--password-env", "PW2"]) == 0
    assert manage.main(["deactivate", "Second"]) == 0
    capsys.readouterr(); manage.main(["list"])
    assert "DISABLED" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="at least one active admin"):
        manage.main(["deactivate", "Cli User"])
