"""Exercise the tracker UI with synthetic data and no live requests."""

import os
import re
import shutil
import subprocess
from html import escape
from pathlib import Path

import pytest

_INDEX_HTML = Path(__file__).resolve().parents[2] / "tools" / "tracker" / "index.html"


def _run(names: str, scenario: str) -> None:
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    html = _INDEX_HTML.read_text(encoding="utf-8")
    functions = []
    for name in names.split():
        match = re.search(rf"^(?:async )?function {name}\(.*?^\}}", html, re.MULTILINE | re.DOTALL)
        assert match, f"{name}() not found in index.html"
        functions.append(match.group())
    subprocess.run(
        ["node", "--input-type=module"],
        input="import assert from 'node:assert/strict';\n" + "\n".join(functions) + "\n" + scenario,
        env={**os.environ, "TZ": "Europe/Paris"},
        text=True,
        check=True,
        timeout=15,
    )


def _run_browser(tmp_path: Path, html: str) -> None:
    chrome = (
        shutil.which("google-chrome")
        or shutil.which("chromium")
        or shutil.which("Google Chrome", path="/Applications/Google Chrome.app/Contents/MacOS")
    )
    if not chrome:
        pytest.skip("Chrome or Chromium is required for browser checks")

    page = tmp_path / "tracker.html"
    page.write_text(html, encoding="utf-8")
    result = subprocess.run(
        [
            chrome,
            "--headless",
            "--disable-background-networking",
            "--no-first-run",
            f"--user-data-dir={tmp_path / 'profile'}",
            "--dump-dom",
            page.as_uri(),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    assert "<body>ok</body>" in result.stdout, result.stdout[-500:]


def test_header_queue_and_history_fit_at_double_text_size(tmp_path: Path):
    # Render the real markup at several widths without starting the app or loading data.
    markup = _INDEX_HTML.read_text(encoding="utf-8").split("<script>", 1)[0]
    _run_browser(
        tmp_path,
        '<!doctype html><meta charset="utf-8">'
        f'<iframe srcdoc="{escape(markup)}" height="812"></iframe>'
        """
        <script>
        window.onload = () => {
          const frame = document.querySelector("iframe"), doc = frame.contentDocument;
          doc.documentElement.style.fontSize = "200%";
          doc.querySelector("#workspace").hidden = false;
          doc.querySelector("#load-status").hidden = true;
          doc.querySelector("#balances-toggle").hidden = false;
          doc.querySelector("#compact-available").textContent = "12 345 €";
          const title = doc.createRange();
          title.selectNodeContents(doc.querySelector(".brand"));
          const controls = doc.querySelectorAll("#refresh, #balances-toggle, nav a");
          const widths = [320, 375, 768, 1024, 1280];
          for (const width of widths) {
            frame.width = width;
            const brand = title.getBoundingClientRect();
            if (!brand.width || brand.right > doc.querySelector("#refresh").getBoundingClientRect().left) {
              document.body.textContent = "Title overlaps refresh at " + width;
              return;
            }
            for (const el of controls) {
              const rect = el.getBoundingClientRect();
              if (!rect.width || rect.left < 0 || rect.right > width || el.scrollWidth > el.clientWidth + 1) {
                document.body.textContent = (el.id || el.dataset.tab) + " does not fit at " + width;
                return;
              }
            }
            const queue = doc.querySelector("#queue").getBoundingClientRect();
            const empty = doc.querySelector("#q-empty");
            const message = empty.querySelector("div").getBoundingClientRect();
            const sync = doc.querySelector("#sync").getBoundingClientRect();
            if (queue.right > width || message.right > queue.right || sync.right > queue.right ||
                !message.width || !sync.width || doc.documentElement.scrollWidth > width) {
              document.body.textContent = "Empty queue overflows at " + width;
              return;
            }
            const table = doc.querySelector("#q-table");
            empty.hidden = true;
            table.hidden = false;
            doc.querySelector("#q-body").innerHTML =
              '<tr><td>2026-03-10</td><td>Кава</td><td><span>−12.50 EUR</span></td>' +
              '<td><div class="actions"><button class="btn"></button><button class="btn"></button></div></td></tr>';
            if (table.getBoundingClientRect().right > queue.right || doc.documentElement.scrollWidth > width) {
              document.body.textContent = "Queued entry overflows at " + width;
              return;
            }
            table.hidden = true;
            empty.hidden = false;
          }
          doc.querySelector("#tab-add").hidden = true;
          doc.querySelector("#tab-history").hidden = false;
          doc.querySelector("#h-toggle").setAttribute("aria-expanded", "true");
          doc.querySelector("#h-body").innerHTML =
            '<tr><td>2026-03-10</td><td>Кав’ярня на розі</td><td><span class="pill">Кафе та ресторани</span></td>' +
            '<td>Кава</td><td>Основна картка · EUR</td><td class="r num">−12 345,67 EUR</td></tr>';
          for (const width of [...widths, 1473, 1920]) {
            frame.width = width;
            const description = doc.querySelector("#h-body td:nth-child(2)").getBoundingClientRect();
            const amount = doc.querySelector("#h-body td:last-child").getBoundingClientRect();
            if (doc.documentElement.scrollWidth > width || amount.right > width || !amount.width ||
                description.width < 200 || (description.right > amount.left && description.bottom > amount.top)) {
              document.body.textContent = "History row is clipped or cramped at " + width;
              return;
            }
          }
          document.body.textContent = "ok";
        };
        </script>
        """,
    )


def _run_tracker(tmp_path: Path, scenario: str) -> None:
    markup = _INDEX_HTML.read_text(encoding="utf-8")
    setup = """
    <script>
    const data = {
      accounts: {
        card: {display_name: "Картка", currency: "EUR"}, cash: {display_name: "Готівка", currency: "EUR"},
        uah: {display_name: "Гривні", currency: "UAH"}, usd: {display_name: "Долари", currency: "USD"}
      },
      categories: {
        dining: {mode: "consumption", display_name: "Кафе"},
        internal_transfer: {mode: "movement", display_name: "Внутрішній переказ"},
        cash_withdrawal: {mode: "movement", display_name: "Зняття готівки"}
      },
      transactions: [{mode: "consumption", category: "dining", category_display: "Кафе", description: "Кава",
                      date: "2026-03-10", source_account: "card", currency: "EUR", signed_amount_minor: -1250}],
      balances: [], recon: [], buckets: {}
    };
    const requests = [];
    window.fetch = async url => {
      requests.push(url);
      return {ok: true, json: async () => data};
    };
    window.onload = async () => {
      const check = (condition, message) => { if (!condition) throw new Error(message); };
      try {
        // Run scenario here.
        document.body.textContent = "ok";
      } catch (error) {
        document.body.textContent = error.message;
      }
    };
    </script>
    """
    setup = setup.replace("// Run scenario here.", scenario)
    _run_browser(tmp_path, markup.replace("<script>", setup + "<script>", 1))


def test_movement_queue_and_history_navigation(tmp_path: Path):
    _run_tracker(
        tmp_path,
        """
        document.querySelector('[data-kind="movement"]').click();
        const category = $("f-category");
        check(!category.checkValidity() && !category.querySelector('[value="internal_transfer"]'),
              "New movements require an explicit single-account category");
        document.querySelector('[data-kind="transfer"]').click();
        check(category.disabled && !$("w-transfer").hidden && $("f-from").value !== $("f-to").value,
              "Transfer needs two accounts");

        const row = {kind: "tx", update_id: 1000000000001, date: "2026-03-10", account: "card",
                     direction: "out", amount: "12.50", category: "internal_transfer"};
        localStorage.setItem(PENDING_KEY, JSON.stringify([row]));
        readQueue();
        $("q-body").querySelector("[data-correct]").click();
        check(category.value === row.category, "Existing queued category was lost");
        $("cancel-edit").click();
        check(!$("pending-link").offsetWidth, "Queue link duplicated on Add");
        for (const tab of ["overview", "subs", "history"]) {
          location.hash = tab;
          check($("pending-link").offsetWidth && $("pending-status").textContent.includes("1"), tab);
        }
        $("pending-link").click();
        check(document.activeElement === $("queue") && requests.join() === "/api/data", "Queue link sent data");
        localStorage.removeItem(PENDING_KEY);
        readQueue();
        location.hash = historyUrl("2026-03", "dining");
        check($("pending-link").hidden, "Empty queue link");
        $("h-toggle").click();
        $("h-q").value = "Кава";
        $("h-amount").value = "12,50";
        $("h-amount").dispatchEvent(new Event("input", {bubbles: true}));
        const saved = history.state;
        check(location.hash === "#history", "Search terms leaked into the URL");
        location.hash = "subs";
        location.hash = "history";
        check(!$("h-q").value && !$("h-from").value, "Fresh search still filtered");
        // A browser traversal can restore a different search with the same hash.
        history.replaceState(saved, "", "#history");
        window.dispatchEvent(new PopStateEvent("popstate", {state: saved}));
        check($("h-q").value === "Кава" && $("h-amount").value === "12,50" && $("h-category").value === "dining"
              && $("h-from").value === "2026-03-01" && $("h-to").value === "2026-03-31"
              && $("h-toggle").getAttribute("aria-expanded") === "true" && $("h-body").children.length === 1,
              "Restoring the query lost its chart filters");
        """,
    )


def test_transfer_clears_received_amount_only_when_currencies_change(tmp_path: Path):
    _run_tracker(
        tmp_path,
        """
        const input = (id, value) => {
          $(id).value = value;
          $(id).dispatchEvent(new Event("input", {bubbles: true}));
        };
        document.querySelector('[data-kind="transfer"]').click();
        const received = $("f-to-amount");
        input("f-from-amount", "100");
        check(received.readOnly && received.value === "100", "Same currency did not mirror the amount");
        input("f-to", "uah");
        check(!received.readOnly && !received.value, "Copied EUR amount carried over into UAH");
        $("entry").requestSubmit();
        check($("entry-error").textContent && !PENDING.length, "Empty received amount accepted");
        input("f-to-amount", "4500");
        input("f-from", "cash");
        input("f-from-amount", "101");
        await refresh();
        check(received.value === "4500", "Same currency pair lost the entered amount");
        editEntry({kind: "transfer", update_id: 1, date: "2026-03-10", from_account: "usd",
                   to_account: "card", from_amount: "10", to_amount: "9"});
        check(received.value === "9", "Editing erased the queued amount");
        $("cancel-edit").click();
        check(received.value === "4500", "Cancel erased the previous draft");
        input("f-from", "usd");
        check(!received.value, "Changing the source currency kept an old amount");
        input("f-to-amount", "4100");
        input("f-to", "card");
        check(!received.value, "Manual amount carried over into another currency");
        input("f-from", "cash");
        check(received.readOnly && received.value === "101", "Same currency mirroring did not resume");
        """,
    )


def test_subscription_save_ignores_duplicate_submits_and_keeps_failed_draft(tmp_path: Path):
    _run_tracker(
        tmp_path,
        """
        location.hash = "subs";
        const form = $("sub-form"), button = form.querySelector("[type=submit]");
        $("s-name").value = "Кіно";
        $("s-amount").value = "12,50";
        let finish, saves = 0;
        window.fetch = () => {
          saves++;
          return new Promise(resolve => { finish = resolve; });
        };
        const save = form.onsubmit(new Event("submit"));
        button.click();
        form.requestSubmit();
        check(saves === 1 && button.matches(":disabled") && $("s-name").matches(":disabled"),
              "Another submit or edit was possible during save");
        finish({ok: false, json: async () => ({error: "Спробуй ще раз"})});
        await save;
        check(!button.matches(":disabled") && $("sub-error").textContent && $("s-name").value === "Кіно"
              && $("s-amount").value === "12,50", "Failed save lost the draft or blocked retry");
        const retry = form.onsubmit(new Event("submit"));
        finish({ok: true, json: async () => ({subscriptions: []})});
        await retry;
        check(saves === 2 && !button.matches(":disabled") && !$("s-name").value && !$("sub-error").textContent,
              "Successful retry did not reset the form");
        """,
    )


def test_sync_indicator_separates_new_entries_from_current_request(tmp_path: Path):
    _run_tracker(
        tmp_path,
        r"""
        const status = id => $(id).textContent.replace(/\s+/g, " ");
        const row = {kind: "tx", account: "card", category: "dining", direction: "out", amount: "12"};
        PENDING = [1, 2].map(update_id => ({...row, update_id}));
        batch = new Set([1, 2]);
        renderQueue();
        check(status("pending-status") === "Надсилання · 2", "Missing batch count");
        PENDING.push({...row, update_id: 3});
        renderQueue();
        check(status("q-count") === "3" && $("q-body").querySelectorAll(".reason").length === 2,
              "Queue total or sending rows changed");
        for (const id of ["q-hint", "pending-status"]) {
          check(status(id) === "Надсилання · 2 (+1 у черзі)", id + " counted the new row as sent");
        }
        batch = null;
        PENDING[0]._status = "unconfirmed";
        renderQueue();
        check(status("pending-status") === "Без підтвердження · 1 (+2 у черзі)"
              && $("pending-link").classList.contains("warn"), "Unsent entries counted as unconfirmed");
        PENDING[0]._status = "error";
        renderQueue();
        check(status("pending-status") === "Перевір записи · 1 (+2 у черзі)", "Unsent entries counted as errors");
        PENDING = PENDING.slice(2);
        renderQueue();
        check(status("pending-status") === "Не надіслано · 1" && !$("sync").disabled, "Remaining row missing");
        """,
    )


def test_sync_keeps_new_and_rejected_rows_even_if_refresh_fails():
    _run(
        "sync withSyncLock updateQueue loadPending settleQueue",
        """
        const PENDING_KEY = "queue", navigator = {};
        const nodes = {}, $ = id => nodes[id] ??= {};
        let batch = null, editing = null, requests = 0, visible = [];
        let PENDING = [1, 2, 3].map(update_id => ({update_id}));
        let stored = JSON.stringify(PENDING);
        const localStorage = {getItem: () => stored, setItem: (_, value) => stored = value};
        const renderQueue = () => { visible = PENDING.map(e => e.update_id); };
        const refresh = () => {}; // No subsequent read to repair stale rows.
        async function fetch(url, {body}) {
          requests++;
          assert.equal(url, "/api/sync");
          assert.deepEqual(JSON.parse(body).entries, [{update_id:1}, {update_id:2}, {update_id:3}]);
          await updateQueue(rows => [...rows, {update_id:4}]);
          await sync();
          return {ok:true, json:async () => ({results:[
            {update_id:1,status:"written"}, {update_id:2,status:"error",detail:"rejected"},
            {update_id:3,status:"duplicate"}, {update_id:4,status:"written"}
          ]})};
        }
        await sync();
        assert.equal(requests, 1);
        assert.deepEqual(visible, [2, 4]);
        assert.deepEqual(JSON.parse(stored), [{update_id:2,_status:"error",_detail:"rejected"}, {update_id:4}]);
        assert.equal(batch, null);
        """,
    )


def test_unconfirmed_sync_retries_the_original_id_without_ui_fields():
    _run(
        "sync withSyncLock updateQueue loadPending settleQueue",
        """
        const PENDING_KEY = "queue", navigator = {}, nodes = {}, $ = id => nodes[id] ??= {};
        let batch = null, editing = null, requests = 0, PENDING = [{update_id:42, amount:"1.25"}];
        let stored = JSON.stringify(PENDING);
        const localStorage = {getItem: () => stored, setItem: (_, value) => stored = value};
        const renderQueue = () => {}, refresh = () => {};
        const sent = [];
        async function fetch(_, {body}) {
          sent.push(JSON.parse(body).entries);
          if (++requests === 1) throw new Error("offline");
          const results = requests === 2 ? [] : [{update_id:42, status:"duplicate"}];
          return {ok:true, json:async () => ({results})};
        }
        for (let i=0; i<2; i++) {
          await sync();
          PENDING = loadPending();
          assert.equal(PENDING[0]._status, "unconfirmed");
        }
        await sync();
        assert.deepEqual(sent, Array(3).fill([{update_id:42, amount:"1.25"}]));
        assert.deepEqual(loadPending(), []);
        """,
    )


def test_another_tab_cannot_drop_a_row_while_sync_is_in_flight():
    _run(
        "removeEntries withSyncLock",
        """
        const nodes = {}, $ = id => nodes[id] ??= {};
        const batch = null, editing = null, PENDING_KEY = "queue";
        const confirm = () => true, renderQueue = () => {};
        const navigator = {locks:{request: (key, options, take) => {
          assert.equal(key, "queue:sync");
          assert.equal(options.ifAvailable, true);
          return take(null);
        }}};
        const updateQueue = () => assert.fail("Cannot discard an in-flight row");
        await removeEntries([{update_id:42, _status:"unconfirmed"}]);
        assert.match($("sync-status").textContent, /іншій вкладці/);
        """,
    )


def test_entry_amount_rejects_malformed_or_excess_precision():
    _run(
        "moneyValue",
        """
        const places = cur => cur === "BTC" ? 8 : 2;
        assert.equal(moneyValue(" 12,50 ", "EUR"), "12.50");
        assert.equal(moneyValue("0.00000001", "BTC"), "0.00000001");
        for (const value of ["0", "-1", "1.2.3", "12abc", "0.001", "4,123", ""]) {
          assert.equal(moneyValue(value, "EUR"), null);
        }
        """,
    )


def test_backdated_entry_resets_only_after_success_unless_kept():
    _run(
        "updateDate enqueue",
        """
        const nodes = {}, $ = id => nodes[id] ??= {value:""};
        let today = "2026-03-10", calendarYear = "2026", autoDate = false, editing = null, saved = false;
        const localDate = () => today, KIND = "expense", batch = null;
        const newUpdateId = () => 1, curOf = () => "EUR", moneyValue = s => s;
        const renderQueue = () => {}, matchMedia = () => ({matches:false});
        $("jump-queue").offsetWidth = 100;
        let reveals = 0;
        $("sync").scrollIntoView = () => { reveals++; };
        let entries = [];
        async function updateQueue(change) {
          if (saved) entries = change(entries);
          return saved;
        }
        async function add() {
          $("f-amount").value = "12.50";
          await enqueue({preventDefault() {}});
        }
        $("f-date").value = "2026-03-03";
        await add();
        assert.equal($("f-date").value, "2026-03-03");
        assert.equal($("date-options").hidden, false);
        assert.ok($("entry-action").textContent.includes("03.03.2026"));
        assert.equal(reveals, 0);
        saved = true;
        await add();
        assert.equal(entries[0].date, "2026-03-03");
        assert.equal(reveals, 1);
        assert.equal($("f-date").value, today);
        assert.equal($("date-options").hidden, true);

        $("jump-queue").offsetWidth = 0;
        autoDate = false;
        $("f-date").value = "2026-03-05";
        $("keep-date").checked = true;
        await add();
        await add();
        assert.equal(reveals, 1);
        assert.deepEqual(entries.slice(1).map(e => e.date), ["2026-03-05", "2026-03-05"]);
        editing = {entry:entries[0]};
        $("f-date").value = today;
        updateDate();
        assert.equal($("keep-date-label").hidden, true);
        assert.equal($("keep-date").checked, true);
        editing = null;
        $("f-date").value = today;
        updateDate();
        assert.equal($("keep-date").checked, false);
        today = "2026-03-11";
        await add();
        assert.equal(entries.at(-1).date, today);
        """,
    )


def test_search_all_clears_the_scope_but_preserves_the_query_and_page_size():
    _run(
        "resetHistory",
        """
        const nodes = {}, $ = id => nodes[id] ??= {};
        const filterKeys = ["q", "category", "account", "mode", "from", "to", "amount"];
        let shown = 300;
        for (const key of filterKeys) $("h-" + key).value = "old";
        $("h-limit").value = "100";
        $("h-q").value = "Аптека";
        let query;
        const renderHistory = () => { query = $("h-q").value; };
        resetHistory("", "", $("h-q").value);
        assert.equal(query, "Аптека");
        assert.equal(shown, 0);
        assert.equal($("h-limit").value, "100");
        for (const key of filterKeys.slice(1)) assert.equal($("h-" + key).value, "");
        resetHistory();
        assert.equal(query, "");
        """,
    )


def test_history_filters_the_entire_ledger_and_keeps_native_currency_precision():
    _run(
        "filterHistory searchAmount",
        """
        const factor = currency => currency === "BTC" ? 100000000 : 100;
        const row = {mode:"consumption",source_account:"old",date:"2026-03-01",timestamp:"2026-03-01",
                     currency:"EUR",signed_amount_minor:-1250,description:"Кава",category:"dining"};
        const rows = [...Array(1100).fill({...row, date:"2026-04-01", timestamp:"2026-04-01"}), row,
                      {...row,category:"travel"}, {...row,currency:"BTC",signed_amount_minor:-1}];
        const filter = change => filterHistory(rows, {q:"", amount:"", account:"old", mode:"consumption",
                                                  category:"dining", from:"2026-03-01", to:"2026-03-31", ...change});
        assert.deepEqual(filter({q:"12,50"}), [row]);
        assert.deepEqual(filter({q:"01.03.2026", amount:"12.50"}), [row]);
        assert.equal(filter({q:"2026-03-01"}).length, 2);
        assert.equal(filter({q:"кава", amount:"0,00000001"})[0].currency, "BTC");
        assert.deepEqual(filter({account:"other"}), []);
        assert.deepEqual(filter({amount:"12.5x"}), []);
        """,
    )


def test_local_calendar_and_category_links_cover_leap_days():
    _run(
        "localDate resetHistory historyUrl",
        """
        assert.equal(localDate(new Date("2026-01-31T23:30:00Z")), "2026-02-01");
        assert.equal(localDate(new Date("2026-06-30T22:30:00Z")), "2026-07-01");
        const nodes = {}, $ = id => nodes[id] ??= {}, renderHistory = () => {};
        const filterKeys = ["from", "to", "category", "amount", "mode"];
        let shown = 100;
        $("h-amount").value = "99";
        const params = new URLSearchParams(historyUrl("2024-02", "dining").split("?")[1]);
        resetHistory(params.get("period"), params.get("category"));
        assert.equal($("h-from").value, "2024-02-01");
        assert.equal($("h-to").value, "2024-02-29");
        assert.equal($("h-category").value, "dining");
        assert.equal($("h-mode").value, "consumption");
        assert.equal($("h-amount").value, "");
        assert.equal(shown, 0);
        resetHistory("2027");
        assert.equal($("h-from").value, "2027-01-01");
        assert.equal($("h-to").value, "2027-12-31");
        assert.equal($("h-category").value, "");
        """,
    )
