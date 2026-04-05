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
    if isinstance(value, dict) and value.get("type") == "string":
        return value.get("value", "")
    return value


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
    if not isinstance(result, list):
        return []

    cleaned = []
    for item in result:
        item = unwrap_js_value(item)
        if isinstance(item, str) and item.strip():
            cleaned.append(item.strip())

    return cleaned


async def click_category_by_label(tab, label: str) -> bool:
    label = unwrap_js_value(label)
    if not isinstance(label, str) or not label.strip():
        return False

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

            if (!btn) {{
                return false;
            }}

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

    result = await tab.evaluate(script)
    result = unwrap_js_value(result)

    return bool(result is True)


async def main():
    browser = await start_browser()
    try:
        tab = await open_url(browser, TARGET_URL)
        await browser.wait(2.0)

        categories = await get_main_category_buttons(tab)

        log("Filtered main categories to click:")
        for category in categories:
            log(f"  - {category}")

        if not categories:
            log("No categories detected.")
            return

        log("")
        log("Clicking categories sequentially...")

        for category in categories:
            ok = await click_category_by_label(tab, category)
            if ok:
                log(f"Clicked: {category}")
            else:
                log(f"Failed:  {category}")

            await browser.wait(1.0)

        log("")
        log("Done.")
        await browser.wait(3.0)

    finally:
        browser.stop()


if __name__ == "__main__":
    uc.loop().run_until_complete(main())
