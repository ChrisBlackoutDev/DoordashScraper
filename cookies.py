import asyncio
import argparse
import os
from pathlib import Path
import nodriver as uc

LOGIN_URL = "https://www.doordash.com/consumer/login/"
VALIDATION_URL = "https://www.doordash.com/"
PROFILE_DIR = Path(os.environ.get("DOORDASH_PROFILE_DIR", "doordash_profile"))
CHROME_PATH = os.environ.get("CHROME_PATH", "/usr/bin/google-chrome")


def log(msg: str) -> None:
    print(msg, flush=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create or validate a reusable DoorDash Chrome session.")
    parser.add_argument(
        "--profile-dir",
        default=str(PROFILE_DIR),
        help="Chrome user-data directory. Defaults to DOORDASH_PROFILE_DIR or doordash_profile.",
    )
    parser.add_argument(
        "--chrome-path",
        default=CHROME_PATH,
        help="Chrome executable path. Defaults to CHROME_PATH or /usr/bin/google-chrome.",
    )
    return parser.parse_args(argv)


def configure_from_args(args: argparse.Namespace) -> None:
    global PROFILE_DIR, CHROME_PATH

    PROFILE_DIR = Path(args.profile_dir)
    CHROME_PATH = args.chrome_path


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

    for attempt in range(retries):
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


async def body_text(tab) -> str:
    try:
        return (await tab.get_content()).lower()
    except Exception:
        return ""


async def looks_logged_in(tab) -> bool:
    current_url = (getattr(tab, "url", "") or "").lower()
    html = await body_text(tab)

    if "identity.doordash.com" in current_url or "/consumer/login" in current_url:
        return False

    negative_markers = [
        "login with email",
        "log in with google",
        "continue with google",
        "sign in",
    ]
    if any(marker in html for marker in negative_markers):
        return False

    return "doordash.com" in current_url and len(html) > 1000


async def wait_for_enter(prompt: str = "") -> str:
    return await asyncio.to_thread(input, prompt)


async def try_load_saved_session(browser: uc.Browser):
    tab = await open_url(browser, VALIDATION_URL)
    await browser.wait(1.5)
    return await looks_logged_in(tab), tab


async def interactive_manual_login(browser: uc.Browser):
    tab = await open_url(browser, LOGIN_URL)
    log("DoorDash login page opened.")
    log("Log in manually in the browser window.")
    await wait_for_enter("Once logged in, press Enter to continue...")
    return tab


async def main():
    browser = await start_browser()

    try:
        logged_in, _ = await try_load_saved_session(browser)

        if logged_in:
            log("Saved login is valid.")
            log("Using existing session.")
        else:
            log("Saved login missing or expired.")
            await interactive_manual_login(browser)
            log("Done.")

        log("Session is ready. Exiting so the scraper can reuse the profile.")
        await browser.wait(2.0)

    except Exception as e:
        log(f"Error: {e}")
        raise
    finally:
        browser.stop()


if __name__ == "__main__":
    configure_from_args(parse_args())
    uc.loop().run_until_complete(main())
