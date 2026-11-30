import threading

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.errors import InvalidInput
from app.domain.models import Role
from app.infrastructure.security import ScryptHasher
from app.main import create_app
from app.services.auth_service import LoginThrottle

from . import passwords as P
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
    a.create_user("Ivor", P.IVOR, Role.ADMIN); a.create_user("Anemo 1", P.A1); a.create_user("Anemo 2", P.A2)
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
    """Without logging in you can reach only the login page and the health check.
    How: Asks for APIs, media, JavaScript, CSS, docs and write calls without a cookie (all 401), the home page (redirect to /login), and the session endpoint.
    """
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
    """Each password signs you into its own account with the right role.
    How: Logs in with three passwords, checks the user name and role, then API and static access, and that /login redirects once signed in.
    """
    for pw, name, role in ((P.IVOR, "Ivor", "admin"), (P.A1, "Anemo 1", "member"), (P.A2, "Anemo 2", "member")):
        c, r = login(app, pw)
        assert r.status_code == 200 and r.json()["user"]["name"] == name and r.json()["user"]["role"] == role
        assert c.get("/api/session").json()["user"] == {"id": r.json()["user"]["id"], "name": name, "role": role}
        assert c.get("/api/videos").status_code == 200 and c.get("/js/main.js").status_code == 200
        assert c.get("/login").headers["location"] == "/"                                                 # already in: skip the login page


def test_wrong_password_and_cookie_flags(app):
    """A wrong password gives no session, and the cookie has safe flags.
    How: Checks 401 and no cookie; then checks HttpOnly and SameSite=Lax, no Secure over plain HTTP, and no hash text in the reply.
    """
    c, r = login(app, "nope")
    assert r.status_code == 401 and "fl_session" not in r.cookies and c.get("/api/videos").status_code == 401
    _, ok = login(app, P.IVOR)
    cookie = ok.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie                   # Secure only behind HTTPS
    assert "password_hash" not in ok.text and "scrypt" not in ok.text


def test_secure_cookie_and_hsts_when_deployed_behind_https(tmp_path):
    """Behind HTTPS the cookie is Secure and HSTS is sent.
    How: Builds the app with cookie_secure=True and checks the Set-Cookie and Strict-Transport-Security headers.
    """
    app = make_app(tmp_path, cookie_secure=True)
    _, ok = login(app, P.IVOR)
    assert "secure" in ok.headers["set-cookie"].lower()
    assert "max-age=31536000" in ok.headers["strict-transport-security"]


def test_security_headers_on_every_response(app):
    """Every response carries the browser security headers.
    How: Checks nosniff, frame denial and the Content-Security-Policy on a page, an API call and a redirect, and that HSTS is absent by default.
    """
    for r in (browser(app).get("/login"), browser(app).get("/api/videos"), browser(app).get("/", headers={"accept": "text/html"})):
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
        assert "default-src 'self'" in r.headers["content-security-policy"] and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "strict-transport-security" not in browser(app).get("/login").headers


# ------------------------------------------------------------------ brute force
def test_lockout_after_repeated_wrong_passwords_even_for_the_right_one(app):
    """After too many wrong passwords the client is locked out for a while, even with the right password.
    How: Uses a fake clock. Three failures, then the right password gets 429 with Retry-After. After 601 s it works again.
    """
    clock = Clock(); app.state.container.auth_service.throttle.clock = clock
    for _ in range(3):
        assert login(app, "guess")[1].status_code == 401
    r = login(app, P.IVOR)[1]                                                                             # correct, but locked out
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0 and r.json()["retry_after"] > 0
    clock.t += 601
    assert login(app, P.IVOR)[1].status_code == 200                                                       # window passed


def test_global_lockout_stops_a_distributed_guesser():
    """Many failures from different addresses lock everyone out.
    How: Records 6 failures from 6 IPs on a throttle and checks a new address is refused.
    """
    t = LoginThrottle(max_failures=5, window=600, global_max=6, clock=Clock())
    for i in range(6):
        t.failure(f"10.0.0.{i}")
    from app.domain.errors import TooManyAttempts
    with pytest.raises(TooManyAttempts):
        t.check("10.9.9.9")                                                                               # a brand-new address is also refused


def test_success_clears_the_failure_count():
    """A successful login resets the failure counter.
    How: Two failures, a success and two more failures must not lock the client (limit 3).
    """
    t = LoginThrottle(max_failures=3, clock=Clock())
    t.failure("a"); t.failure("a"); t.success("a"); t.failure("a"); t.failure("a")
    t.check("a")                                                                                          # 2 < 3: not locked


# ------------------------------------------------------------------ sessions
def test_logout_and_expiry_and_sliding_sessions(app):
    """Sessions expire after being idle for 14 days, are extended by use, and logout is enforced on the server.
    How: Moves a fake clock: use after 3 days keeps it valid, idle for 15 days expires it. After logout the old cookie is rejected.
    """
    a = app.state.container.auth_service; clock = Clock(); a.clock = clock
    c, _ = login(app, P.IVOR)
    assert c.get("/api/videos").status_code == 200
    clock.t += 3 * 86400; assert c.get("/api/videos").status_code == 200                                 # in use: stays valid
    clock.t += 15 * 86400; assert c.get("/api/videos").status_code == 401                                # idle > 14 days: expired
    c2, _ = login(app, P.IVOR); c2.post("/api/logout")
    assert c2.get("/api/videos").status_code == 401                                                       # the server forgot it, not just the browser


def test_five_people_can_be_signed_in_at_once_even_on_three_accounts(app):
    """Several people can share accounts at the same time without affecting each other.
    How: Five browsers log in on three accounts; one logs out and the others must keep working.
    """
    clients = [login(app, pw)[0] for pw in (P.IVOR, P.A1, P.A1, P.A2, P.A2)]
    assert all(c.get("/api/videos").status_code == 200 for c in clients)
    clients[1].post("/api/logout")
    assert clients[1].get("/api/videos").status_code == 401 and clients[2].get("/api/videos").status_code == 200   # others unaffected


def test_parallel_logins_and_requests_do_not_error(app):
    """Parallel logins and requests cause no server errors.
    How: Runs five threads that log in and repeatedly call the API, and collects any error.
    """
    errors, lock = [], threading.Lock()

    def work(pw):
        try:
            c, r = login(app, pw)
            assert r.status_code == 200
            for _ in range(5):
                assert c.get("/api/videos").status_code == 200 and c.get("/api/activity").status_code == 200
        except Exception as e:  # noqa: BLE001
            with lock: errors.append(repr(e))
    ts = [threading.Thread(target=work, args=(pw,)) for pw in (P.IVOR, P.A1, P.A2, P.A1, P.IVOR)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errors == []


# ------------------------------------------------------------------ roles
def test_only_admins_manage_accounts(app):
    """Account management and the activity overview are admin-only; species are not.
    How: Calls three admin endpoints as a member (403) and as an admin (not 403). Species endpoints (add, remove, rename, delete) work for a member.
    """
    member, _ = login(app, P.A1); admin, _ = login(app, P.IVOR)
    for call in (lambda c: c.get("/api/admin/users"), lambda c: c.post("/api/admin/users", json={"name": "x", "password": "abcd"}),
                 lambda c: c.get("/api/admin/overview")):
        assert call(member).status_code == 403 and call(admin).status_code != 403
    names = [l["name"] for l in member.get("/api/labels").json()]
    assert member.put("/api/labels", json=[{"name": n, "color": "#fff"} for n in names + ["Tuna"]]).status_code == 200      # add
    assert member.put("/api/labels", json=[{"name": n, "color": "#fff"} for n in names[:-1]]).status_code == 200             # remove
    assert member.post("/api/labels/rename", json={"old": "Shark", "new": "Hammerhead"}).status_code == 200
    assert member.post("/api/labels/delete", json={"name": "Ray"}).status_code == 200


def test_members_change_only_their_own_videos(app, sample_video):
    """A member can rename or delete only their own videos; admins can change any.
    How: One member uploads a video. A second member cannot even see it, so rename and delete get 404 (not 403, which would confirm it exists), while the owner and an admin succeed.
    """
    from .conftest import upload_and_wait   # noqa: F401  (conftest's helper expects a TestClient; do it by hand)
    a, _ = login(app, P.A1); b, _ = login(app, P.A2); admin, _ = login(app, P.IVOR)
    vid = a.post("/api/videos?name=mine.avi", content=sample_video.read_bytes()).json()["id"]
    assert b.patch(f"/api/videos/{vid}", json={"name": "stolen"}).status_code == 404
    assert b.delete(f"/api/videos/{vid}").status_code == 404
    assert a.patch(f"/api/videos/{vid}", json={"name": "renamed"}).status_code == 200
    assert admin.patch(f"/api/videos/{vid}", json={"name": "admin-renamed"}).status_code == 200
    assert a.delete(f"/api/videos/{vid}").status_code == 200


def test_admin_can_manage_accounts_with_safety_rules(app):
    """Admins can create, edit and delete accounts, but the rules protect against mistakes.
    How: Checks duplicate passwords and names, a minimum length, a password change that signs the user out, disabling an account, and no deleting yourself or demoting the last admin.
    """
    admin, _ = login(app, P.IVOR)
    me = admin.get("/api/session").json()["user"]["id"]
    new = admin.post("/api/admin/users", json={"name": "Anemo 3", "password": P.A3}).json()
    assert new["role"] == "member" and "password" not in str(new) and login(app, P.A3)[1].status_code == 200
    assert admin.post("/api/admin/users", json={"name": "Dupe", "password": P.A1}).status_code == 422        # passwords must be unique
    assert admin.post("/api/admin/users", json={"name": "anemo 1", "password": P.OTHER}).status_code == 422       # names too (any case)
    assert admin.post("/api/admin/users", json={"name": "Short", "password": "abc"}).status_code == 422           # min length
    victim, _ = login(app, P.A3)
    admin.patch(f"/api/admin/users/{new['id']}", json={"password": P.NEW3})
    assert victim.get("/api/videos").status_code == 401                                                            # password change signs them out
    assert login(app, P.A3)[1].status_code == 401 and login(app, P.NEW3)[1].status_code == 200
    admin.patch(f"/api/admin/users/{new['id']}", json={"active": False})
    assert login(app, P.NEW3)[1].status_code == 401                                                            # disabled accounts can't sign in
    assert admin.delete(f"/api/admin/users/{me}").status_code == 403                                              # not yourself
    assert admin.patch(f"/api/admin/users/{me}", json={"role": "member"}).status_code == 403                       # nor the last admin
    assert admin.delete(f"/api/admin/users/{new['id']}").status_code == 200
    assert [u["name"] for u in admin.get("/api/admin/users").json()] == ["Ivor", "Anemo 1", "Anemo 2"]


def test_users_change_their_own_password(app):
    """A user can change their own password, if they know the current one and the new one is free.
    How: Tries a wrong current password (401), a password already used (422) and a valid change, then logs in with old and new.
    """
    c, _ = login(app, P.A1)
    assert c.post("/api/session/password", json={"current": "wrong", "new": P.FRESH}).status_code == 401
    assert c.post("/api/session/password", json={"current": P.A1, "new": P.A2}).status_code == 422        # taken by another account
    assert c.post("/api/session/password", json={"current": P.A1, "new": P.FRESH}).status_code == 200
    assert login(app, P.A1)[1].status_code == 401 and login(app, P.FRESH)[1].status_code == 200


# ------------------------------------------------------------------ cross-site requests
def test_cross_site_changes_are_blocked(app):
    """Changing requests from another website's origin are refused.
    How: Sends POST and PUT with an evil Origin header (403), the same-site origin (200) and a GET from the evil origin (allowed).
    """
    c, _ = login(app, P.IVOR)
    assert c.post("/api/labels", json=[], headers={"origin": "https://evil.example"}).status_code == 403
    assert c.put("/api/labels", json=[{"name": "Fish", "color": "#fff"}], headers={"origin": "https://evil.example"}).status_code == 403
    assert c.put("/api/labels", json=[{"name": "Fish", "color": "#fff"}], headers={"origin": "http://testserver"}).status_code == 200   # same site
    assert c.get("/api/labels", headers={"origin": "https://evil.example"}).status_code == 200                      # reads are not state changes


def test_allowed_origins_can_be_configured(tmp_path):
    """Extra trusted origins can be set in the config.
    How: Builds the app with allowed_origins and checks a PUT from that origin succeeds.
    """
    app = make_app(tmp_path, allowed_origins=("https://labels.example.org",))
    c, _ = login(app, P.IVOR)
    assert c.put("/api/labels", json=[{"name": "Fish", "color": "#fff"}], headers={"origin": "https://labels.example.org"}).status_code == 200


# ------------------------------------------------------------------ building blocks
def test_scrypt_hashes_are_salted_and_verify_correctly():
    """Password hashes are salted, verify the right password and reject wrong ones.
    How: Hashes the same password twice (different results), verifies both and checks the plain text is not in the hash.
    """
    h = ScryptHasher(n=16); a, b = h.hash("same"), h.hash("same")
    assert a != b and h.verify("same", a) and h.verify("same", b) and not h.verify("other", a) and "same" not in a


def test_first_start_creates_an_admin_from_the_environment(tmp_path):
    """On first start, an admin account is created from the bootstrap password setting.
    How: Starts the app with bootstrap_admin_password and logs in with it.
    """
    static = tmp_path / "s"; static.mkdir(); (static / "login.html").write_text("x")
    cfg = Settings(data_dir=tmp_path / "d", static_dir=static, scrypt_n=16, bootstrap_admin_password=P.FIRST)
    with TestClient(create_app(cfg, tracker=FakeTracker())) as c:
        u = c.post("/api/login", json={"password": P.FIRST}).json()["user"]
        assert u["name"] == "Admin" and u["role"] == "admin"


def test_account_cli(tmp_path, monkeypatch, capsys):
    """The command line account tool (create, list, deactivate) works and protects the last admin.
    How: Calls manage.main with a password taken from an env var. Checks create, list, a duplicate name, deactivate (shows DISABLED) and refusing to disable the only admin.
    """
    from app import manage
    monkeypatch.setenv("FISHLABEL_DATA", str(tmp_path / "d")); monkeypatch.setenv("PW", P.CLI)
    assert manage.main(["create-user", "Cli User", "--role", "admin", "--password-env", "PW"]) == 0
    assert manage.main(["list"]) == 0 and "Cli User" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="already an account"):
        manage.main(["create-user", "cli user", "--password-env", "PW"])
    monkeypatch.setenv("PW2", P.SECOND)
    assert manage.main(["create-user", "Second", "--password-env", "PW2"]) == 0
    assert manage.main(["deactivate", "Second"]) == 0
    capsys.readouterr(); manage.main(["list"])
    assert "DISABLED" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="at least one active admin"):
        manage.main(["deactivate", "Cli User"])
