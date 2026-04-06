from pathlib import Path
import os
import json
import asyncio
import csv
import nodriver as uc

TARGET_URL = "https://www.doordash.com/store/starbucks-hanover-24674958/19506747/?event_type=autocomplete&pickup=false"
PROFILE_DIR = Path("doordash_profile")
CHROME_PATH = os.environ.get("CHROME_PATH", "/usr/bin/google-chrome")
OUTPUT_CSV = Path("doordash_modifier_rows.csv")
CSV_FIELDS = [
    "category",
    "product_name",
    "section_name",
    "section_meta",
    "option_name",
    "option_price",
    "option_details",
    "control_type",
    "selected",
    "quantity",
    "raw_text",
]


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


def initialize_output_csv(path: Path = OUTPUT_CSV) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()


def append_modifier_rows(rows: list[dict], path: Path = OUTPUT_CSV) -> None:
    if not rows:
        return

    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})


def log_modifier_rows(rows: list[dict], title: str) -> None:
    if not rows:
        log(f"  No modifier rows extracted for: {title}")
        return

    log(f"  Extracted {len(rows)} modifier rows for: {title}")
    current_section = None

    for row in rows:
        section_name = row.get("section_name", "") or "[Unknown section]"
        section_meta = row.get("section_meta", "")

        if section_name != current_section:
            suffix = f" ({section_meta})" if section_meta else ""
            log(f"    Section: {section_name}{suffix}")
            current_section = section_name

        price = row.get("option_price", "") or "-"
        details = row.get("option_details", "")
        quantity = row.get("quantity", "")
        selected = row.get("selected", "")
        extra_bits = [f"price={price}", f"type={row.get('control_type', '') or '-'}", f"selected={selected}"]
        if quantity not in ("", None):
            extra_bits.append(f"qty={quantity}")
        if details:
            extra_bits.append(f"details={details}")

        log(f"      - {row.get('option_name', '[no option name]')} | " + " | ".join(extra_bits))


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


async def select_first_required_modal_option(tab, title: str, retries: int = 3) -> dict:
    title_json = json.dumps(title)
    last_result = {
        "success": False,
        "reason": "not_attempted",
        "candidate_text": "",
        "marker_text": "",
        "before_selected": None,
        "after_selected": None,
    }

    for attempt in range(1, retries + 1):
        click_script = f"""
        (() => {{
            try {{
                const normalize = (s) =>
                    (s || "")
                        .replace(/\\s+/g, " ")
                        .replace(/\\u00a0/g, " ")
                        .trim();

                const normalizeLower = (s) => normalize(s).toLowerCase();

                const isVisible = (el) => {{
                    if (!el || !(el instanceof Element)) return false;
                    if (el.hidden) return false;

                    const style = getComputedStyle(el);
                    if (
                        style.display === "none" ||
                        style.visibility === "hidden" ||
                        style.opacity === "0" ||
                        style.pointerEvents === "none"
                    ) {{
                        return false;
                    }}

                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                }};

                const isDisabled = (el) => {{
                    if (!el || !(el instanceof Element)) return true;
                    if (el.matches(":disabled")) return true;

                    let node = el;
                    while (node && node !== document.body) {{
                        if (
                            node.getAttribute &&
                            (
                                node.getAttribute("aria-disabled") === "true" ||
                                node.getAttribute("disabled") === "" ||
                                node.hasAttribute("disabled")
                            )
                        ) {{
                            return true;
                        }}
                        node = node.parentElement;
                    }}

                    return false;
                }};

                const getText = (el) => normalize(
                    (el && (el.innerText || el.textContent || el.getAttribute?.("aria-label"))) || ""
                );

                const isSelected = (el) => {{
                    if (!el || !(el instanceof Element)) return false;

                    if (el.matches('[role="radio"]')) {{
                        return el.getAttribute("aria-checked") === "true";
                    }}

                    if (el.matches('input[type="radio"]')) {{
                        return el.checked;
                    }}

                    if (el.getAttribute("aria-checked") === "true") {{
                        return true;
                    }}

                    if (el.querySelector('[role="radio"][aria-checked="true"]')) {{
                        return true;
                    }}

                    if (el.querySelector('input[type="radio"]:checked')) {{
                        return true;
                    }}

                    return false;
                }};

                const clickLikeUser = (el) => {{
                    el.dispatchEvent(new MouseEvent("mouseover", {{ bubbles: true, cancelable: true, view: window }}));
                    el.dispatchEvent(new MouseEvent("mousedown", {{ bubbles: true, cancelable: true, view: window }}));
                    el.click();
                    el.dispatchEvent(new MouseEvent("mouseup", {{ bubbles: true, cancelable: true, view: window }}));
                }};

                const closeWanted = normalizeLower("Close " + {title_json});
                const closeButtons = [...document.querySelectorAll('button[aria-label]')].filter((btn) => {{
                    const aria = normalizeLower(btn.getAttribute("aria-label"));
                    return aria.startsWith("close ");
                }});

                let closeBtn = closeButtons.find(
                    (btn) => normalizeLower(btn.getAttribute("aria-label")) === closeWanted
                );

                if (!closeBtn) {{
                    closeBtn = closeButtons[0];
                }}

                if (!closeBtn) {{
                    return JSON.stringify({{
                        success: false,
                        reason: "close_button_not_found",
                        before_selected: null,
                        after_selected: null,
                    }});
                }}

                const controlSelector = '[role="radio"], input[type="radio"]';

                const findModalRoot = () => {{
                    const dialogMatch = closeBtn.closest('[role="dialog"], [aria-modal="true"]');
                    if (dialogMatch) return {{ node: dialogMatch, source: "dialog_selector" }};

                    let node = closeBtn.parentElement;
                    while (node && node !== document.body) {{
                        const rect = node.getBoundingClientRect();
                        const area = rect.width * rect.height;
                        const controlCount = node.querySelectorAll(controlSelector).length;
                        if (controlCount > 0 && area >= 80000) {{
                            return {{ node, source: "close_button_ancestor_with_controls" }};
                        }}
                        node = node.parentElement;
                    }}

                    node = closeBtn.parentElement;
                    while (node && node !== document.body) {{
                        if (node.querySelector(controlSelector)) {{
                            return {{ node, source: "close_button_nearest_ancestor_with_controls" }};
                        }}
                        node = node.parentElement;
                    }}

                    return {{ node: closeBtn.parentElement, source: "close_button_parent_fallback" }};
                }};

                const modalInfo = findModalRoot();
                const modal = modalInfo.node;

                if (!modal) {{
                    return JSON.stringify({{
                        success: false,
                        reason: "modal_root_not_found",
                        before_selected: null,
                        after_selected: null,
                    }});
                }}

                const findSectionRootForMarker = (marker) => {{
                    let node = marker;
                    while (node && node !== modal) {{
                        const controlCount = node.querySelectorAll(controlSelector).length;
                        if (controlCount > 0) {{
                            return node;
                        }}
                        node = node.parentElement;
                    }}
                    return null;
                }};

                const requiredMarkers = [...modal.querySelectorAll("*")].filter((el) => {{
                    if (!isVisible(el)) return false;
                    const text = normalizeLower(el.innerText || el.textContent);
                    return text.includes("required") && text.includes("select 1");
                }}).sort((a, b) => getText(a).length - getText(b).length);

                let section = null;
                let sectionReason = "";
                let markerText = "";

                for (const marker of requiredMarkers) {{
                    const sectionRoot = findSectionRootForMarker(marker);
                    if (sectionRoot) {{
                        section = sectionRoot;
                        sectionReason = "first_required_marker_section";
                        markerText = getText(marker);
                        break;
                    }}
                }}

                if (!section) {{
                    section = modal;
                    sectionReason = "modal_fallback_no_required_marker";
                }}

                const findAssociatedLabel = (control) => {{
                    if (!control || !(control instanceof Element)) return null;

                    const wrappedLabel = control.closest("label");
                    if (wrappedLabel && isVisible(wrappedLabel) && !isDisabled(wrappedLabel)) {{
                        return wrappedLabel;
                    }}

                    if (control.matches('input[type="radio"]')) {{
                        const labels = [...section.querySelectorAll("label[for]")];
                        const linked = labels.find((label) => label.getAttribute("for") === control.id);
                        if (linked && isVisible(linked) && !isDisabled(linked)) {{
                            return linked;
                        }}
                    }}

                    return null;
                }};

                const resolveClickTarget = (control) => {{
                    if (!control) return null;
                    const associatedLabel = findAssociatedLabel(control);
                    if (associatedLabel) {{
                        return associatedLabel;
                    }}
                    if (control.matches('[role="radio"]') && isVisible(control) && !isDisabled(control)) {{
                        return control;
                    }}

                    let node = control.parentElement;
                    while (node && node !== section && node !== modal) {{
                        if (isVisible(node) && !isDisabled(node)) {{
                            const rect = node.getBoundingClientRect();
                            const text = getText(node);
                            if (rect.width >= 40 && rect.height >= 18 && text) {{
                                return node;
                            }}
                        }}
                        node = node.parentElement;
                    }}

                    if (control.parentElement && isVisible(control.parentElement) && !isDisabled(control.parentElement)) {{
                        return control.parentElement;
                    }}

                    return null;
                }};

                const seen = new Set();
                const candidates = [];

                for (const control of section.querySelectorAll(controlSelector)) {{
                    const target = resolveClickTarget(control);
                    if (!target) continue;

                    const key = target;
                    if (seen.has(key)) continue;
                    seen.add(key);

                    const text = getText(target);
                    if (!text) continue;

                    const selected = isSelected(target) || isSelected(control);
                    candidates.push({{
                        control,
                        target,
                        text,
                        selected,
                        tag: target.tagName.toLowerCase(),
                    }});
                }}

                if (!candidates.length) {{
                    return JSON.stringify({{
                        success: false,
                        reason: "no_visible_option_candidates_in_modal_section",
                        marker_text: markerText,
                        modal_source: modalInfo.source,
                        section_source: sectionReason,
                        before_selected: null,
                        after_selected: null,
                    }});
                }}

                const candidateIndex = candidates.findIndex((x) => !x.selected);
                const candidate = candidateIndex >= 0 ? candidates[candidateIndex] : candidates[0];
                const beforeSelected = isSelected(candidate.target) || isSelected(candidate.control);

                candidate.target.scrollIntoView({{
                    block: "nearest",
                    inline: "nearest",
                }});

                clickLikeUser(candidate.target);

                return JSON.stringify({{
                    success: false,
                    reason: beforeSelected
                        ? "candidate_was_already_selected_before_click"
                        : "clicked_candidate_waiting_for_verification",
                    candidate_text: candidate.text,
                    marker_text: markerText,
                    modal_source: modalInfo.source,
                    section_source: sectionReason,
                    click_target_tag: candidate.tag,
                    before_selected: beforeSelected,
                    after_selected: null,
                    candidate_index: candidateIndex >= 0 ? candidateIndex : 0,
                    candidate_count: candidates.length,
                }});
            }} catch (e) {{
                return JSON.stringify({{
                    success: false,
                    before_selected: null,
                    after_selected: null,
                    reason: "exception:" + String(e),
                }});
            }}
        }})();
        """

        raw = await tab.evaluate(click_script)
        raw = unwrap_js_value(raw)

        if isinstance(raw, str) and raw:
            try:
                data = json.loads(raw)
            except Exception:
                data = {
                    "success": False,
                    "reason": "invalid_json_from_selection_script",
                    "before_selected": None,
                    "after_selected": None,
                }
        else:
            data = {
                "success": False,
                "reason": "empty_selection_script_result",
                "before_selected": None,
                "after_selected": None,
            }

        data["attempt"] = attempt

        if data.get("reason", "").startswith("exception:") or data.get("reason") == "empty_selection_script_result":
            last_result = data
            await browser_wait(tab, 0.4)
            continue

        if data.get("reason") == "candidate_was_already_selected_before_click":
            data["after_selected"] = True
            last_result = data
            return data

        await browser_wait(tab, 0.4)

        verify_script = f"""
        (() => {{
            try {{
                const normalize = (s) =>
                    (s || "")
                        .replace(/\\s+/g, " ")
                        .replace(/\\u00a0/g, " ")
                        .trim();

                const normalizeLower = (s) => normalize(s).toLowerCase();

                const isVisible = (el) => {{
                    if (!el || !(el instanceof Element)) return false;
                    if (el.hidden) return false;

                    const style = getComputedStyle(el);
                    if (
                        style.display === "none" ||
                        style.visibility === "hidden" ||
                        style.opacity === "0"
                    ) {{
                        return false;
                    }}

                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                }};

                const isDisabled = (el) => {{
                    if (!el || !(el instanceof Element)) return true;
                    if (el.matches(":disabled")) return true;

                    let node = el;
                    while (node && node !== document.body) {{
                        if (
                            node.getAttribute &&
                            (
                                node.getAttribute("aria-disabled") === "true" ||
                                node.hasAttribute("disabled")
                            )
                        ) {{
                            return true;
                        }}
                        node = node.parentElement;
                    }}

                    return false;
                }};

                const getText = (el) => normalize(
                    (el && (el.innerText || el.textContent || el.getAttribute?.("aria-label"))) || ""
                );

                const isSelected = (el) => {{
                    if (!el || !(el instanceof Element)) return false;

                    if (el.matches('[role="radio"]')) {{
                        return el.getAttribute("aria-checked") === "true";
                    }}

                    if (el.matches('input[type="radio"]')) {{
                        return el.checked;
                    }}

                    if (el.getAttribute("aria-checked") === "true") return true;
                    if (el.querySelector('[role="radio"][aria-checked="true"]')) return true;
                    if (el.querySelector('input[type="radio"]:checked')) return true;
                    return false;
                }};

                const closeWanted = normalizeLower("Close " + {title_json});
                const closeButtons = [...document.querySelectorAll('button[aria-label]')].filter((btn) => {{
                    const aria = normalizeLower(btn.getAttribute("aria-label"));
                    return aria.startsWith("close ");
                }});

                let closeBtn = closeButtons.find(
                    (btn) => normalizeLower(btn.getAttribute("aria-label")) === closeWanted
                );

                if (!closeBtn) {{
                    closeBtn = closeButtons[0];
                }}

                if (!closeBtn) {{
                    return JSON.stringify({{
                        success: false,
                        reason: "verify_close_button_not_found",
                        candidate_text: {json.dumps(data.get("candidate_text", ""))},
                        marker_text: {json.dumps(data.get("marker_text", ""))},
                        before_selected: {json.dumps(data.get("before_selected"))},
                        after_selected: null,
                    }});
                }}

                const controlSelector = '[role="radio"], input[type="radio"]';

                const findModalRoot = () => {{
                    const dialogMatch = closeBtn.closest('[role="dialog"], [aria-modal="true"]');
                    if (dialogMatch) return dialogMatch;

                    let node = closeBtn.parentElement;
                    while (node && node !== document.body) {{
                        if (node.querySelector(controlSelector)) return node;
                        node = node.parentElement;
                    }}

                    return closeBtn.parentElement;
                }};

                const modal = findModalRoot();

                if (!modal) {{
                    return JSON.stringify({{
                        success: false,
                        reason: "verify_modal_root_not_found",
                        candidate_text: {json.dumps(data.get("candidate_text", ""))},
                        marker_text: {json.dumps(data.get("marker_text", ""))},
                        before_selected: {json.dumps(data.get("before_selected"))},
                        after_selected: null,
                    }});
                }}

                const requiredMarkers = [...modal.querySelectorAll("*")].filter((el) => {{
                    if (!isVisible(el)) return false;
                    const text = normalizeLower(el.innerText || el.textContent);
                    return text.includes("required") && text.includes("select 1");
                }}).sort((a, b) => getText(a).length - getText(b).length);

                let section = modal;
                for (const marker of requiredMarkers) {{
                    let node = marker;
                    while (node && node !== modal) {{
                        if (node.querySelector(controlSelector)) {{
                            section = node;
                            break;
                        }}
                        node = node.parentElement;
                    }}
                    if (section !== modal) break;
                }}

                const findAssociatedLabel = (control) => {{
                    if (!control || !(control instanceof Element)) return null;

                    const wrappedLabel = control.closest("label");
                    if (wrappedLabel && isVisible(wrappedLabel) && !isDisabled(wrappedLabel)) {{
                        return wrappedLabel;
                    }}

                    if (control.matches('input[type="radio"]')) {{
                        const labels = [...section.querySelectorAll("label[for]")];
                        const linked = labels.find((label) => label.getAttribute("for") === control.id);
                        if (linked && isVisible(linked) && !isDisabled(linked)) {{
                            return linked;
                        }}
                    }}

                    return null;
                }};

                const resolveClickTarget = (control) => {{
                    if (!control) return null;
                    const associatedLabel = findAssociatedLabel(control);
                    if (associatedLabel) {{
                        return associatedLabel;
                    }}
                    if (control.matches('[role="radio"]') && isVisible(control) && !isDisabled(control)) {{
                        return control;
                    }}

                    let node = control.parentElement;
                    while (node && node !== section && node !== modal) {{
                        if (isVisible(node) && !isDisabled(node)) {{
                            const rect = node.getBoundingClientRect();
                            const text = getText(node);
                            if (rect.width >= 40 && rect.height >= 18 && text) {{
                                return node;
                            }}
                        }}
                        node = node.parentElement;
                    }}

                    if (control.parentElement && isVisible(control.parentElement) && !isDisabled(control.parentElement)) {{
                        return control.parentElement;
                    }}

                    return null;
                }};

                const seen = new Set();
                const candidates = [];

                for (const control of section.querySelectorAll(controlSelector)) {{
                    const target = resolveClickTarget(control);
                    if (!target) continue;
                    if (seen.has(target)) continue;
                    seen.add(target);

                    const text = getText(target);
                    if (!text) continue;

                    candidates.push({{
                        control,
                        target,
                        text,
                    }});
                }}

                const idx = {json.dumps(data.get("candidate_index"))};
                const candidate = Number.isInteger(idx) && idx >= 0 && idx < candidates.length
                    ? candidates[idx]
                    : candidates.find((x) => x.text === {json.dumps(data.get("candidate_text", ""))});

                if (!candidate) {{
                    return JSON.stringify({{
                        success: false,
                        reason: "verification_candidate_not_found",
                        candidate_text: {json.dumps(data.get("candidate_text", ""))},
                        marker_text: {json.dumps(data.get("marker_text", ""))},
                        before_selected: {json.dumps(data.get("before_selected"))},
                        after_selected: null,
                    }});
                }}

                const beforeSelected = {json.dumps(data.get("before_selected"))};
                const afterSelected = isSelected(candidate.target) || isSelected(candidate.control);
                const changed = beforeSelected !== afterSelected;

                return JSON.stringify({{
                    success: changed && afterSelected,
                    reason: changed && afterSelected
                        ? "clicked_first_visible_unselected_option_in_required_section"
                        : "selection_state_did_not_change_after_click",
                    candidate_text: {json.dumps(data.get("candidate_text", ""))},
                    marker_text: {json.dumps(data.get("marker_text", ""))},
                    before_selected: beforeSelected,
                    after_selected: afterSelected,
                }});
            }} catch (e) {{
                return JSON.stringify({{
                    success: false,
                    reason: "verify_exception:" + String(e),
                    candidate_text: {json.dumps(data.get("candidate_text", ""))},
                    marker_text: {json.dumps(data.get("marker_text", ""))},
                    before_selected: {json.dumps(data.get("before_selected"))},
                    after_selected: null,
                }});
            }}
        }})();
        """

        verify_raw = await tab.evaluate(verify_script)
        verify_raw = unwrap_js_value(verify_raw)

        if isinstance(verify_raw, str) and verify_raw:
            try:
                verified = json.loads(verify_raw)
            except Exception:
                verified = {
                    "success": False,
                    "reason": "invalid_json_from_verify_script",
                    "candidate_text": data.get("candidate_text", ""),
                    "marker_text": data.get("marker_text", ""),
                    "before_selected": data.get("before_selected"),
                    "after_selected": None,
                }
        else:
            verified = {
                "success": False,
                "reason": "empty_verify_script_result",
                "candidate_text": data.get("candidate_text", ""),
                "marker_text": data.get("marker_text", ""),
                "before_selected": data.get("before_selected"),
                "after_selected": None,
            }

        verified["attempt"] = attempt
        last_result = verified

        if verified.get("success") is True:
            return verified

    return last_result


async def extract_modifier_rows_from_open_modal(tab, title: str, category: str) -> list[dict]:
    title_json = json.dumps(title)
    category_json = json.dumps(category)

    script = f"""
    (() => {{
        try {{
            const normalize = (s) =>
                (s || "")
                    .replace(/\\s+/g, " ")
                    .replace(/\\u00a0/g, " ")
                    .trim();

            const normalizeLower = (s) => normalize(s).toLowerCase();

            const getLines = (el) => {{
                const text = (el && (el.innerText || el.textContent || "")) || "";
                return text
                    .split(/\\n+/)
                    .map((line) => normalize(line))
                    .filter(Boolean);
            }};

            const getText = (el) => normalize(
                (el && (el.innerText || el.textContent || el.getAttribute?.("aria-label"))) || ""
            );

            const isVisible = (el) => {{
                if (!el || !(el instanceof Element)) return false;
                if (el.hidden) return false;

                const style = getComputedStyle(el);
                if (
                    style.display === "none" ||
                    style.visibility === "hidden" ||
                    style.opacity === "0"
                ) {{
                    return false;
                }}

                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};

            const getOptionPrice = (text) => {{
                const match = normalize(text).match(/\\+?\\$\\d+(?:\\.\\d{{2}})?(?:\\s+each\\s+after\\s+\\d+)?/i);
                return match ? match[0] : "";
            }};

            const findModalRoot = () => {{
                const closeWanted = normalizeLower("Close " + {title_json});
                const closeButtons = [...document.querySelectorAll('button[aria-label]')].filter((btn) => {{
                    const aria = normalizeLower(btn.getAttribute("aria-label"));
                    return aria.startsWith("close ");
                }});

                let closeBtn = closeButtons.find(
                    (btn) => normalizeLower(btn.getAttribute("aria-label")) === closeWanted
                );

                if (!closeBtn) closeBtn = closeButtons[0];
                if (!closeBtn) return null;

                const dialogMatch = closeBtn.closest('[role="dialog"], [aria-modal="true"]');
                if (dialogMatch) return dialogMatch;

                let node = closeBtn.parentElement;
                while (node && node !== document.body) {{
                    if (node.querySelector('input, label[for], h3, button')) return node;
                    node = node.parentElement;
                }}

                return closeBtn.parentElement;
            }};

            const modal = findModalRoot();
            if (!modal) {{
                return JSON.stringify({{
                    success: false,
                    reason: "modifier_modal_not_found",
                    rows: [],
                }});
            }}

            const headers = [];

            const requiredMarkers = [...modal.querySelectorAll("*")].filter((el) => {{
                if (!isVisible(el)) return false;
                const text = normalizeLower(el.innerText || el.textContent);
                return text.includes("required") && text.includes("select");
            }}).sort((a, b) => getText(a).length - getText(b).length);

            if (requiredMarkers.length) {{
                const marker = requiredMarkers[0];
                let sectionRoot = null;
                let node = marker;
                while (node && node !== modal) {{
                    if (node.querySelector('input[type="radio"], [role="radio"]')) {{
                        sectionRoot = node;
                        break;
                    }}
                    node = node.parentElement;
                }}

                headers.push({{
                    name: "Size",
                    meta: getText(marker),
                    el: marker,
                    root: sectionRoot || marker.parentElement || modal,
                }});
            }}

            for (const h3 of modal.querySelectorAll("h3")) {{
                if (!isVisible(h3)) continue;

                const name = getText(h3);
                if (!name) continue;
                if (normalizeLower(name) === "size") continue;

                const headerContainer =
                    h3.closest('[class*="accordion-item-header-content"]') ||
                    h3.closest("[data-scroll-selector]") ||
                    h3.parentElement;

                const metaLines = getLines(headerContainer).filter((line) => line !== name);
                const meta = metaLines.join(" | ");

                headers.push({{
                    name,
                    meta,
                    el: h3,
                    root: headerContainer || h3.parentElement || modal,
                }});
            }}

            headers.sort((a, b) => {{
                if (a.el === b.el) return 0;
                const relation = a.el.compareDocumentPosition(b.el);
                if (relation & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
                if (relation & Node.DOCUMENT_POSITION_PRECEDING) return 1;
                return 0;
            }});

            const getNearestSection = (rowEl, controlType) => {{
                let chosen = null;
                for (const header of headers) {{
                    const relation = header.el.compareDocumentPosition(rowEl);
                    if (relation & Node.DOCUMENT_POSITION_FOLLOWING || header.el === rowEl) {{
                        chosen = header;
                    }}
                }}

                if (chosen) return chosen;

                return {{
                    name: controlType === "radio" ? "Size" : "Ungrouped",
                    meta: "",
                    el: modal,
                    root: modal,
                }};
            }};

            const cleanOptionLines = (lines, section) => {{
                return lines.filter((line) => {{
                    const lower = normalizeLower(line);
                    if (!line) return false;
                    if (line === section.name) return false;
                    if (section.meta && line === section.meta) return false;
                    if (lower === "(optional)" || lower === "optional") return false;
                    if (lower === "(required)" || lower === "required") return false;
                    if (lower.startsWith("select ")) return false;
                    if (lower === "includes customization") return false;
                    if (lower === "your recommended options") return false;
                    if (/^#\\d+/.test(line)) return false;
                    if (/^ordered recently/i.test(line)) return false;
                    if (/^\\+?\\$\\d/.test(line)) return false;
                    if (line === "•") return false;
                    return true;
                }});
            }};

            const rows = [];
            const seen = new Set();

            const addRow = (rowEl, controlType, selected = false, quantity = "") => {{
                if (!rowEl || !isVisible(rowEl)) return;

                const section = getNearestSection(rowEl, controlType);
                const lines = getLines(rowEl);
                if (!lines.length) return;

                const optionLines = cleanOptionLines(lines, section);
                const optionName = optionLines[0] || lines[0] || "";
                if (!optionName) return;

                const price = getOptionPrice(lines.join(" "));
                const detailLines = lines.filter((line) => (
                    line !== optionName &&
                    line !== price &&
                    line !== section.name &&
                    line !== section.meta
                ));
                const optionDetails = detailLines
                    .filter((line) => {{
                        const lower = normalizeLower(line);
                        return (
                            lower !== "(optional)" &&
                            lower !== "optional" &&
                            lower !== "(required)" &&
                            lower !== "required" &&
                            !lower.startsWith("select ") &&
                            lower !== "•"
                        );
                    }})
                    .join(" | ");

                const key = [
                    section.name,
                    optionName,
                    price,
                    controlType,
                ].join("||");
                if (seen.has(key)) return;
                seen.add(key);

                rows.push({{
                    category: {category_json},
                    product_name: {title_json},
                    section_name: section.name,
                    section_meta: section.meta,
                    option_name: optionName,
                    option_price: price,
                    option_details: optionDetails,
                    control_type: controlType,
                    selected: Boolean(selected),
                    quantity: quantity === null || quantity === undefined ? "" : String(quantity),
                    raw_text: lines.join(" | "),
                }});
            }};

            for (const label of modal.querySelectorAll("label[for]")) {{
                if (!isVisible(label)) continue;
                const targetId = label.getAttribute("for");
                if (!targetId) continue;

                const escaped = window.CSS && CSS.escape ? CSS.escape(targetId) : targetId.replace(/"/g, '\\"');
                const control = modal.querySelector(`#${{escaped}}`);
                if (!control) continue;

                const type = normalizeLower(control.getAttribute("type") || control.getAttribute("role") || "input");
                if (type !== "radio" && type !== "checkbox") continue;

                addRow(label, type, !!control.checked);
            }}

            for (const numberInput of modal.querySelectorAll('input[type="number"]')) {{
                if (!isVisible(numberInput)) continue;

                let row = numberInput.parentElement;
                while (row && row !== modal) {{
                    const text = getText(row);
                    const buttonCount = row.querySelectorAll("button").length;
                    const hasHeader = !!row.querySelector("h3");
                    if (text && buttonCount >= 2 && !hasHeader) break;
                    row = row.parentElement;
                }}

                if (!row || row === modal) continue;

                const quantity = normalize(numberInput.value || "");
                const numericQuantity = Number(quantity || "0");
                addRow(row, "stepper", numericQuantity > 0, quantity);
            }}

            return JSON.stringify({{
                success: true,
                reason: "modifier_rows_extracted",
                rows,
            }});
        }} catch (e) {{
            return JSON.stringify({{
                success: false,
                reason: "modifier_extract_exception:" + String(e),
                rows: [],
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
            data = {
                "success": False,
                "reason": "invalid_json_from_modifier_extract",
                "rows": [],
            }
    else:
        data = {
            "success": False,
            "reason": "empty_modifier_extract_result",
            "rows": [],
        }

    if data.get("success") is not True:
        log(f"  Modifier extraction failed: {title} (reason={data.get('reason')})")
        return []

    rows = data.get("rows", [])
    if not isinstance(rows, list):
        return []

    clean_rows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        clean_rows.append(
            {
                "category": str(row.get("category", category) or category),
                "product_name": str(row.get("product_name", title) or title),
                "section_name": str(row.get("section_name", "") or ""),
                "section_meta": str(row.get("section_meta", "") or ""),
                "option_name": str(row.get("option_name", "") or ""),
                "option_price": str(row.get("option_price", "") or ""),
                "option_details": str(row.get("option_details", "") or ""),
                "control_type": str(row.get("control_type", "") or ""),
                "selected": str(row.get("selected", "")),
                "quantity": str(row.get("quantity", "") or ""),
                "raw_text": str(row.get("raw_text", "") or ""),
            }
        )

    return clean_rows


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
        initialize_output_csv()
        log(f"Writing modifier rows to: {OUTPUT_CSV}")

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

                selection = await select_first_required_modal_option(tab, title)
                if selection.get("success"):
                    log(
                        "  Selected modal option: "
                        f"{selection.get('candidate_text', '[no text]')} "
                        f"(reason={selection.get('reason')}, "
                        f"state={selection.get('before_selected')}->{selection.get('after_selected')})"
                    )
                else:
                    log(
                        "  Failed to select modal option: "
                        f"{title} "
                        f"(reason={selection.get('reason')}, "
                        f"candidate={selection.get('candidate_text', '')!r}, "
                        f"marker={selection.get('marker_text', '')!r}, "
                        f"state={selection.get('before_selected')}->{selection.get('after_selected')}, "
                        f"attempt={selection.get('attempt')})"
                    )

                await browser.wait(0.4)

                modifier_rows = await extract_modifier_rows_from_open_modal(tab, title, category)
                log_modifier_rows(modifier_rows, title)
                append_modifier_rows(modifier_rows)

                closed = await close_open_item_modal(tab, title)
                if closed:
                    log(f"  Closed: {title}")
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
