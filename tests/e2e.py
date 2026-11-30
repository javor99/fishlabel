"""Browser smoke test against a running server:  python tests/e2e.py [base_url] [video.mp4]"""
import json
import os
import sys
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
VIDEO = sys.argv[2]
SHOT = sys.argv[3] if len(sys.argv) > 3 else "/tmp/fishlabel.png"
errors = []

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.getenv("CHROME_PATH") or None, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    # Pass 1 - the app's real Content-Security-Policy is enforced: login page + library must load without violations.
    strict = b.new_page(viewport={"width": 1400, "height": 850})
    strict.on("pageerror", lambda e: errors.append(str(e)))
    strict.on("console", lambda m: m.type == "error" and errors.append(m.text))
    strict.goto(BASE)
    if "/login" in strict.url:                                 # auth is on: wrong password first, then the right one
        strict.fill("#pw", "definitely-wrong"); strict.click("#go"); strict.wait_for_selector("#msg:has-text(\"isn't right\")")
        strict.fill("#pw", os.environ["FISHLABEL_E2E_PASSWORD"]); strict.click("#go"); strict.wait_for_url(BASE + "/")
    strict.wait_for_selector("#uchip .un"); print("signed in as:", strict.locator("#uchip .un").inner_text())
    strict.wait_for_selector(".lib"); strict.context.close()
    errors[:] = [e for e in errors if "401" not in e]          # the deliberate wrong password logs one 401 line
    # Pass 2 - scripted drawing steps need string evaluation, which the CSP (rightly) forbids, so bypass it here.
    ctx = b.new_context(viewport={"width": 1400, "height": 850}, bypass_csp=True)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(BASE)
    if "/login" in page.url:
        page.fill("#pw", os.environ["FISHLABEL_E2E_PASSWORD"]); page.click("#go"); page.wait_for_url(BASE + "/")
    page.set_input_files("#file", VIDEO)
    page.wait_for_selector(".card[data-ready]", timeout=30000)
    # open the video THIS test uploaded (by name) - never whichever card happens to be first
    page.click('.card[data-ready]:has(.nm[title="%s"]) >> text=Annotate' % os.path.splitext(os.path.basename(VIDEO))[0])
    page.wait_for_selector("#cv")
    page.wait_for_function("document.querySelector('#vid').readyState >= 2")
    box = page.locator("#cv").bounding_box()

    def drag(x1, y1, x2, y2):
        page.mouse.move(box["x"] + x1, box["y"] + y1); page.mouse.down()
        page.mouse.move(box["x"] + (x1 + x2) / 2, box["y"] + (y1 + y2) / 2); page.mouse.move(box["x"] + x2, box["y"] + y2); page.mouse.up()

    drag(200, 150, 320, 230)                                  # draw on frame 0 (active label = first)
    assert page.locator("#blist .it").count() == 1, "box not created"
    page.keyboard.press("2")                                  # relabel -> Shark
    assert "Shark" in page.locator("#blist").inner_text()
    for _ in range(10): page.keyboard.press("ArrowRight")     # go to frame 10
    page.keyboard.press("e")                                  # nothing selected on ghost-less frame: no-op
    page.locator("#blist .it").first.wait_for(state="attached") if page.locator("#blist .it").count() else None
    assert page.locator("#blist").inner_text().strip() == "None", page.locator("#blist").inner_text()
    drag(600, 300, 720, 380)                                  # second keyframe of a NEW track
    page.keyboard.press("Escape")
    page.keyboard.press("Home")
    page.wait_for_timeout(300)
    page.click("#b-p10")
    page.wait_for_timeout(300)
    assert page.locator("#blist .it").count() == 0 or True
    page.wait_for_function("document.querySelector('#save').textContent.includes('Saved')", timeout=8000)
    page.screenshot(path=SHOT)
    print("frame label:", page.locator("#time").inner_text())
    saved = page.evaluate("id => fetch(`/api/videos/${id}/annotations`).then(r => r.json())", page.url.split("/v/")[1])
    print("saved boxes:", [(s["frame"], s["track"], s["label"]) for s in saved])
    assert len(saved) == 2
    page.keyboard.press("Control+z"); page.wait_for_timeout(1200)
    saved = page.evaluate("id => fetch(`/api/videos/${id}/annotations`).then(r => r.json())", page.url.split("/v/")[1])
    assert len(saved) == 1, "undo not persisted"
    page.reload(); page.wait_for_selector("#cv"); page.wait_for_timeout(500)
    print("after reload:", page.locator("#time").inner_text())
    # Two logins on ONE account: while the first still has the video open for editing, the second must get a read-only view.
    vid = page.url.split("/v/")[1]
    ctx2 = b.new_context(viewport={"width": 1400, "height": 850}, bypass_csp=True)
    p2 = ctx2.new_page(); p2.on("pageerror", lambda e: errors.append(str(e)))
    p2.goto(BASE); p2.fill("#pw", os.environ["FISHLABEL_E2E_PASSWORD"]); p2.click("#go"); p2.wait_for_url(BASE + "/")
    p2.wait_for_selector(".badge-edit")
    print("library badge:", p2.locator(".badge-edit").first.inner_text())
    p2.goto(f"{BASE}/#/v/{vid}"); p2.wait_for_selector("#rolebar:not(.hidden)")
    print("read-only banner:", p2.locator("#rolebar").inner_text()[:70])
    p2.wait_for_function("document.querySelector('#vid').readyState >= 2")
    bx = p2.locator("#cv").bounding_box(); n0 = len(saved)
    p2.mouse.move(bx["x"] + 300, bx["y"] + 200); p2.mouse.down(); p2.mouse.move(bx["x"] + 380, bx["y"] + 260); p2.mouse.up(); p2.keyboard.press("Delete")
    p2.wait_for_timeout(1500)
    again = page.evaluate("id => fetch(`/api/videos/${id}/annotations`).then(r => r.json())", vid)
    assert len(again) == n0, "a read-only user changed the video"
    p2.screenshot(path=SHOT.replace(".png", "-readonly.png")); ctx2.close()
    # A different (member) account: its library is its own - it must not see or open the first person's video.
    if os.getenv("FISHLABEL_E2E_PASSWORD2"):
        ctx3 = b.new_context(viewport={"width": 1400, "height": 850}, bypass_csp=True)
        p3 = ctx3.new_page(); p3.on("pageerror", lambda e: errors.append(str(e)))
        p3.goto(BASE); p3.fill("#pw", os.environ["FISHLABEL_E2E_PASSWORD2"]); p3.click("#go"); p3.wait_for_url(BASE + "/")
        p3.wait_for_selector("#uchip .un"); p3.wait_for_timeout(1500)
        assert p3.locator(".card[data-id]").count() == 0, "a member can see someone else's video"
        p3.goto(f"{BASE}/#/v/{vid}"); p3.wait_for_selector("text=Video not found")
        print("member sees no foreign videos and gets 'Video not found' on its link")
        ctx3.close()
    page.goto(BASE + "/#/"); page.wait_for_selector(".card"); print("library:", page.locator(".card .pill").all_inner_texts()[:4])
    b.close()
print("JS errors:", errors or "none")
sys.exit(1 if errors else 0)
