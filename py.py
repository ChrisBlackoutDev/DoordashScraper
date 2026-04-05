from pathlib import Path
import os
import json
import asyncio
import nodriver as uc

TARGET_URL = "https://www.doordash.com/store/starbucks-hanover-24674958/19506747/?event_type=autocomplete&pickup=false"
PROFILE_DIR = Path("doordash_profile")
CHROME_PATH = os.environ.get("CHROME_PATH", "/usr/bin/google-chrome")


def log(msg: str) -> None:
    print(msg, flush=True)


def unwrap_js_value(value):
    if isinstance(value, dict):
        t = value.get("type")
        if t == "string":
            return value.get("value", "")
        if t == "number":
            return value.get("value", 0)
        if t == "boolean":
            return value.get("value", False)
    return value


def unwrap_js_list(values):
    if not isinstance(values, list):
        return []
    return [unwrap_js_value(v) for v in values]


async def browser_wait(tab, seconds: float):
    await tab.browser.wait(seconds)


async def start_browser() -> uc.Browser:
    PROFILE_DIR.mkdir(exist_ok=True)

    kwargs = {
        "headless": False,
        "user_data_dir": str(PROFILE_DIR),
        "browser_args": [
            "--window-size=1400,1000",
            "--start-maximized",
            "--no-first-run",
            "--no-default-browser-check",
        ],
    }

    if Path(CHROME_PATH).exists():
        kwargs["browser_executable_path"] = CHROME_PATH

    browser = await uc.start(**kwargs)
    await browser.wait(1.5)
    return browser


async def open_url(browser: uc.Browser, url: str, retries: int = 3):
    last_error = None

    for _ in range(retries):
        try:
            tab = await browser.get(url, new_tab=True)
            await browser.wait(1.5)
            await tab.bring_to_front()
            await tab.select("body", timeout=10)
            await browser.wait(0.5)

            current_url = (getattr(tab, "url", "") or "").lower()
            html = await tab.get_content()

            if current_url.startswith("http") and len(html) > 1000:
                return tab
        except Exception as e:
            last_error = e

        await browser.wait(1.5)

    raise last_error or RuntimeError(f"Failed to open {url}")


async def get_main_category_buttons(tab) -> list[str]:
    script = r"""
    (() => {
        const normalize = (s) =>
            (s || "")
                .replace(/\s+/g, " ")
                .replace(/\u00a0/g, " ")
                .trim();

        const skip = new Set([
            "featured items",
            "reviews",
            "most ordered",
            "trending",
            "save",
            "see more",
            "delivery",
            "pickup",
            "group order",
            "open menu",
            "dashpass info",
            "previous button of carousel",
            "next button of carousel",
            "previous",
            "next",
            "add item to cart"
        ]);

        const buttons = [...document.querySelectorAll("button[aria-label]")];
        const out = [];
        const seen = new Set();

        for (const btn of buttons) {
            const aria = normalize(btn.getAttribute("aria-label"));
            const text = normalize(btn.innerText || btn.textContent);

            if (!aria) continue;

            const ariaLower = aria.toLowerCase();
            const textLower = text.toLowerCase();

            if (!text || ariaLower !== textLower) continue;
            if (skip.has(ariaLower)) continue;
            if (seen.has(ariaLower)) continue;

            seen.add(ariaLower);
            out.push(aria);
        }

        return out;
    })();
    """
    result = await tab.evaluate(script)
    result = unwrap_js_list(result)
    return [x for x in result if isinstance(x, str) and x.strip()]


async def click_category_by_label(tab, label: str) -> bool:
    label_json = json.dumps(label)

    script = f"""
    (() => {{
        try {{
            const target = {label_json};

            const normalize = (s) =>
                (s || "")
                    .replace(/\\s+/g, " ")
                    .replace(/\\u00a0/g, " ")
                    .trim()
                    .toLowerCase();

            const wanted = normalize(target);

            const buttons = [...document.querySelectorAll("button[aria-label]")];
            const btn = buttons.find((b) => {{
                const aria = normalize(b.getAttribute("aria-label"));
                const text = normalize(b.innerText || b.textContent);
                return aria === wanted && text === wanted;
            }});

            if (!btn) return false;

            btn.dispatchEvent(new MouseEvent("mouseover", {{ bubbles: true, cancelable: true, view: window }}));
            btn.dispatchEvent(new MouseEvent("mousedown", {{ bubbles: true, cancelable: true, view: window }}));
            btn.click();
            btn.dispatchEvent(new MouseEvent("mouseup", {{ bubbles: true, cancelable: true, view: window }}));

            return true;
        }} catch (e) {{
            return false;
        }}
    }})();
    """

    result = unwrap_js_value(await tab.evaluate(script))
    return result is True


async def reset_menu_scroll_to_top(tab) -> None:
    script = r"""
    (() => {
        let best = null;

        for (const el of document.querySelectorAll("*")) {
            const style = getComputedStyle(el);
            const overflowY = style.overflowY;
            const isScrollable = overflowY === "auto" || overflowY === "scroll";
            const hasRoom = el.scrollHeight > el.clientHeight + 50;
            if (!isScrollable || !hasRoom) continue;

            const titleCount = el.querySelectorAll('h3[data-telemetry-id="storeMenuItem.title"]').length;
            if (titleCount === 0) continue;

            if (!best || titleCount > best.titleCount || (titleCount === best.titleCount && el.clientHeight > best.el.clientHeight)) {
                best = { el, titleCount };
            }
        }

        if (best) {
            best.el.scrollTop = 0;
            return true;
        }

        return false;
    })();
    """
    await tab.evaluate(script)
    await browser_wait(tab, 0.5)


async def collect_items_in_current_category(tab, max_rounds: int = 30) -> list[dict]:
    items_by_title = {}
    last_count = -1
    stable_rounds = 0

    for _ in range(max_rounds):
        script = r"""
        (() => {
            const normalize = (s) =>
                (s || "")
                    .replace(/\s+/g, " ")
                    .replace(/\u00a0/g, " ")
                    .trim();

            const items = [...document.querySelectorAll('[data-testid="MenuItem"]')].map(node => {
                const titleNode = node.querySelector('h3[data-telemetry-id="storeMenuItem.title"]');
                const title = normalize(titleNode ? titleNode.textContent : "");
                return { title };
            }).filter(x => x.title);

            let best = null;

            for (const el of document.querySelectorAll("*")) {
                const style = getComputedStyle(el);
                const overflowY = style.overflowY;
                const isScrollable = overflowY === "auto" || overflowY === "scroll";
                const hasRoom = el.scrollHeight > el.clientHeight + 50;
                if (!isScrollable || !hasRoom) continue;

                const itemCount = el.querySelectorAll('[data-testid="MenuItem"]').length;
                if (itemCount === 0) continue;

                if (!best || itemCount > best.itemCount || (itemCount === best.itemCount && el.clientHeight > best.el.clientHeight)) {
                    best = { el, itemCount };
                }
            }

            let atEnd = true;

            if (best) {
                const scroller = best.el;
                const before = scroller.scrollTop;
                const step = Math.max(500, Math.floor(scroller.clientHeight * 0.9));
                scroller.scrollTop = Math.min(scroller.scrollTop + step, scroller.scrollHeight);

                atEnd = (
                    scroller.scrollTop === before ||
                    scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 5
                );
            }

            return JSON.stringify({
                items,
                at_end: atEnd
            });
        })();
        """

        raw = await tab.evaluate(script)
        raw = unwrap_js_value(raw)

        if not isinstance(raw, str) or not raw:
            break

        try:
            data = json.loads(raw)
        except Exception:
            break

        items = data.get("items", [])
        at_end = bool(data.get("at_end"))

        for item in items:
            if isinstance(item, dict):
                title = item.get("title", "")
                if isinstance(title, str) and title.strip():
                    items_by_title[title.strip()] = {"title": title.strip()}

        count = len(items_by_title)

        if count == last_count:
            stable_rounds += 1
        else:
            stable_rounds = 0

        last_count = count

        if at_end or stable_rounds >= 2:
            break

        await browser_wait(tab, 0.8)

    return list(items_by_title.values())


async def open_item_by_title(tab, title: str, retries: int = 3) -> bool:
    title_json = json.dumps(title)

    for _ in range(retries):
        script = f"""
        (() => {{
            try {{
                const normalize = (s) =>
                    (s || "")
                        .replace(/\\s+/g, " ")
                        .replace(/\\u00a0/g, " ")
                        .trim()
                        .toLowerCase();

                const wanted = normalize({title_json});
                const items = [...document.querySelectorAll('[data-testid="MenuItem"]')];

                const item = items.find(node => {{
                    const titleNode = node.querySelector('h3[data-telemetry-id="storeMenuItem.title"]');
                    const titleText = normalize(titleNode ? titleNode.textContent : "");
                    return titleText === wanted;
                }});

                if (!item) {{
                    return JSON.stringify({{ clicked: false, opened: false, reason: "item_not_found" }});
                }}

                // Prefer the large clickable surface inside the item card:
                // an element with aria-label describing the item, but not the quick-add button.
                let target = [...item.querySelectorAll('[aria-label]')].find(el => {{
                    const aria = normalize(el.getAttribute('aria-label'));
                    return aria && aria !== "add item to cart";
                }});

                if (!target) {{
                    target = item;
                }}

                target.dispatchEvent(new MouseEvent("mouseover", {{ bubbles: true, cancelable: true, view: window }}));
                target.dispatchEvent(new MouseEvent("mousedown", {{ bubbles: true, cancelable: true, view: window }}));
                target.click();
                target.dispatchEvent(new MouseEvent("mouseup", {{ bubbles: true, cancelable: true, view: window }}));

                const closeButtons = [...document.querySelectorAll('button[aria-label]')].filter(btn => {{
                    const aria = normalize(btn.getAttribute("aria-label"));
                    return aria.startsWith("close ");
                }});

                const opened = closeButtons.length > 0;

                return JSON.stringify({{
                    clicked: true,
                    opened,
                    reason: opened ? "opened" : "clicked_but_no_modal"
                }});
            }} catch (e) {{
                return JSON.stringify({{
                    clicked: false,
                    opened: false,
                    reason: "exception:" + String(e)
                }});
            }}
        }})();
        """

        raw = await tab.evaluate(script)
        raw = unwrap_js_value(raw)

        if isinstance(raw, str) and raw:
            try:
                data = json.loads(raw)
            except Exception:
                data = {}
        else:
            data = {}

        if data.get("opened") is True:
            return True

        await browser_wait(tab, 0.7)

    return False


async def close_open_item_modal(tab, title: str, retries: int = 10) -> bool:
    title_json = json.dumps(title)

    for _ in range(retries):
        script = f"""
        (() => {{
            try {{
                const normalize = (s) =>
                    (s || "")
                        .replace(/\\s+/g, " ")
                        .replace(/\\u00a0/g, " ")
                        .trim()
                        .toLowerCase();

                const target = normalize("Close " + {title_json});
                const buttons = [...document.querySelectorAll('button[aria-label]')];

                let btn = buttons.find(b => normalize(b.getAttribute("aria-label")) === target);

                if (!btn) {{
                    btn = buttons.find(b => normalize(b.getAttribute("aria-label")).startsWith("close "));
                }}

                if (!btn) return false;

                btn.dispatchEvent(new MouseEvent("mouseover", {{ bubbles: true, cancelable: true, view: window }}));
                btn.dispatchEvent(new MouseEvent("mousedown", {{ bubbles: true, cancelable: true, view: window }}));
                btn.click();
                btn.dispatchEvent(new MouseEvent("mouseup", {{ bubbles: true, cancelable: true, view: window }}));

                return true;
            }} catch (e) {{
                return false;
            }}
        }})();
        """

        result = unwrap_js_value(await tab.evaluate(script))

        if result is True:
            await browser_wait(tab, 0.8)
            return True

        await browser_wait(tab, 0.4)

    return False


async def main():
    browser = await start_browser()

    try:
        tab = await open_url(browser, TARGET_URL)
        await browser.wait(2.0)

        categories = await get_main_category_buttons(tab)

        log("Filtered main categories:")
        for category in categories:
            log(f"  - {category}")

        if not categories:
            log("No categories detected.")
            return

        for category in categories:
            log("")
            log(f"Category: {category}")

            if not await click_category_by_label(tab, category):
                log(f"Failed to open category: {category}")
                continue

            await browser.wait(1.2)
            await reset_menu_scroll_to_top(tab)

            items = await collect_items_in_current_category(tab)
            titles = [item["title"] for item in items if item.get("title")]

            log(f"Found {len(titles)} items in {category}")

            for title in titles:
                opened = await open_item_by_title(tab, title)

                if not opened:
                    log(f"  Failed to open item: {title}")
                    continue

                await browser.wait(0.8)

                closed = await close_open_item_modal(tab, title)
                if closed:
                    log(f"  Opened and closed: {title}")
                else:
                    log(f"  Opened but could not close: {title}")
                    break

                await browser.wait(0.6)

        log("")
        log("Done.")
        await browser.wait(3.0)

    finally:
        browser.stop()


if __name__ == "__main__":
    uc.loop().run_until_complete(main())
