"""Exercise donor metadata, audit, pagination and circulation in a real browser."""

import argparse
import os
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from .app import app, query
from .build import connect, demo_password


def verify(directory, channel):
    directory.mkdir(parents=True, exist_ok=True)
    server = make_server("127.0.0.1", 0, app)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"

    def login(page, role):
        page.goto(url)
        page.get_by_label("Account").fill(f"koha_final_{role}")
        page.get_by_label("Password").fill(demo_password(role))
        page.get_by_role("button", name="Sign in").click()
        page.get_by_role("heading", name="Audit trail" if role == "auditor" else "Daily activity").wait_for()

    def offer(page):
        page.get_by_role("button", name="Donation desk").click()
        page.get_by_role("button", name="Open workflow").click()

    try:
        with sync_playwright() as playwright, connect(os.environ.get("KOHA_ADMIN_USER", "root"),
                                                    os.environ.get("KOHA_ADMIN_PASSWORD", "")) as admin:
            browser = playwright.chromium.launch(channel=channel)
            page = browser.new_page(viewport={"width": 1360, "height": 900})
            query(admin, "UPDATE TransitionField SET Label='Copies offered for review' WHERE FromState='NEW' AND FieldCode='quantity'")
            try:
                login(page, "donor")
                offer(page)
                expect(page.get_by_label("Copies offered for review")).to_have_attribute("max", "100")
            finally:
                query(admin, "UPDATE TransitionField SET Label='Offered copies' WHERE FromState='NEW' AND FieldCode='quantity'")
            page.get_by_label("Receiving library ID").fill("1")
            page.get_by_label("Book title ID").fill("5")
            page.get_by_label("Copies offered for review").fill("3")
            page.get_by_role("button", name="Submit donation").click()
            page.get_by_text("Saved donation", exact=False).wait_for()
            donation = page.locator("#workflow-search input").input_value()
            login(page, "director")
            with page.expect_response(lambda response: "/api/checkouts?" in response.url and "offset=12" in response.url) as capture:
                page.get_by_role("button", name="Next", exact=True).click()
            assert capture.value.ok and len(capture.value.json()["rows"]) <= 12
            expect(page.get_by_text("Page 2", exact=True)).to_be_visible()
            page.screenshot(path=directory / "dashboard.png", full_page=True)
            page.get_by_role("button", name="Donation desk").click()
            page.locator("#workflow-search input").fill(donation)
            page.get_by_role("button", name="Open workflow").click()
            partial = page.get_by_role("form", name="Accept some")
            expect(partial.get_by_label("Copies to accept")).to_have_attribute("max", "2")
            partial.get_by_label("Copies to accept").fill("2")
            partial.get_by_label("Decision reason").select_option("SPACE")
            partial.get_by_role("button", name="Accept some").click()
            page.get_by_text("Saved donation", exact=False).wait_for()
            page.get_by_role("button", name="Audit trail").click()
            page.locator("#audit-search input").fill(donation)
            page.get_by_role("button", name="Find history").click()
            expect(page.get_by_text("PARTIALLY_ACCEPTED", exact=True)).to_be_visible()
            page.screenshot(path=directory / "audit.png", full_page=True)
            login(page, "patron")
            page.get_by_role("button", name="Circulation").click()
            button = page.get_by_role("button", name="Check out copy 4", exact=True)
            button.click()
            page.get_by_text("Checkout saved as loan", exact=False).wait_for()
            loan = page.locator("#notice").inner_text().split()[-1].rstrip(".")
            page.screenshot(path=directory / "circulation.png", full_page=True)
            page.get_by_role("button", name=f"Return loan {loan}", exact=True).click()
            page.get_by_text("Return saved for loan", exact=False).wait_for()
            page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(path=directory / "mobile.png", full_page=True)
            login(page, "auditor")
            page.get_by_role("button", name="Review failed attempts").click()
            expect(page.get_by_role("columnheader", name="Error Number")).to_be_visible()
            browser.close()
    finally:
        server.shutdown()
        thread.join()
    return [
        "PASS T04 metadata-only label change rendered in the browser; generated partial form saved 2 of 3 and its audit history loaded.",
        "PASS T05 browser requested offset 12 and received at most 12 rows; patron checked out and returned a copy.",
        "PASS T03 independent auditor could open the paged failed-attempts grid.",
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path(".build-work/browser"))
    parser.add_argument("--channel", default=os.environ.get("KOHA_BROWSER_CHANNEL"))
    args = parser.parse_args()
    output = "\n".join(verify(args.artifacts, args.channel)) + "\n"
    (args.artifacts / "browser.txt").write_text(output, encoding="utf-8")
    print(output, end="")
