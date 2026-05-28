# DoorDash Menu Scraper

Scrapes a DoorDash store menu and extracts modifier options such as sizes, add-ons, customizations, prices, and control types into CSV and SQLite outputs. It uses [nodriver](https://github.com/ultrafunkamsterdam/nodriver) to drive a local Chrome session.

---

## How it works

The scraper navigates the store page category by category. For each item it:

1. Clicks the item card to open the modifier modal
2. Selects a required option if one is blocking extraction
3. Pulls every modifier row (radio buttons, checkboxes, steppers) with its section name, price, and control type
4. Closes the modal and moves on

Results are written incrementally to both `doordash_modifier_rows.csv` and `doordash_modifier_rows.sqlite3`.

---

## Files

| File | Description |
|---|---|
| `scraper.py` | Main scraper |
| `python.py` | Compatibility wrapper for the old entry point |
| `login.py` | Opens the DoorDash login page and keeps the browser alive for manual login |
| `cookies.py` | Tries to reuse a saved session; falls back to interactive login if expired, then exits |
| `requirements.txt` | Python dependencies |

---

## Setup

**Requirements:** Python 3.11+, Google Chrome

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

If Chrome isn't at `/usr/bin/google-chrome`, point the scripts to it:

```bash
export CHROME_PATH=/path/to/chrome
```

You can also copy `.env.example` into your shell or process manager and adjust paths there.

---

## Usage

**Step 1 - Log in once to save your session:**

```bash
python cookies.py
```

A Chrome window will open. Log in manually, then press Enter in the terminal. Your session is saved to `doordash_profile/` and reused on future runs.

**Step 2 - Run a smoke test:**

```bash
python scraper.py \
  --target-url "https://www.doordash.com/store/example-store/example-id/" \
  --max-categories 1 \
  --max-items-per-category 1
```

The smoke test should open Chrome, detect menu categories, open one item, extract modifier rows, save output files, and close the modal.

**Step 3 - Run the full scraper:**

```bash
python scraper.py --target-url "https://www.doordash.com/store/example-store/example-id/"
```

The old command still works through the compatibility wrapper:

```bash
python python.py --target-url "https://www.doordash.com/store/example-store/example-id/"
```

Useful options:

```bash
python scraper.py --help
python cookies.py --help
python login.py --help
```

---

## Output

**CSV** (`doordash_modifier_rows.csv`) and **SQLite** (`doordash_modifier_rows.sqlite3`) both use the same schema:

| Column | Description |
|---|---|
| `category` | Menu category (e.g. "Hot Coffees") |
| `product_name` | Item name |
| `section_name` | Modifier group (e.g. "Size", "Milk") |
| `section_meta` | Subtitle text on the modifier group |
| `option_name` | The modifier option |
| `option_price` | Upcharge if any (e.g. `+$0.80`) |
| `option_details` | Extra label text on the option |
| `control_type` | `radio`, `checkbox`, or `stepper` |
| `quantity` | Current quantity for stepper controls |
| `raw_text` | Raw text scraped from the element |

Generated outputs, saved browser profiles, virtual environments, and local HTML captures are intentionally ignored by Git.

---

## Limitations

The scraper captures the modifier state DoorDash renders after opening an item and selecting one required option when needed. It does not exhaustively explore every conditional option tree that may appear after choosing every possible size or customization.

---

## Configuration

Command-line options override environment variables.

| Setting | Environment variable | Default |
|---|---|---|
| DoorDash store URL | `DOORDASH_TARGET_URL` | Sample Starbucks URL |
| Chrome profile directory | `DOORDASH_PROFILE_DIR` | `doordash_profile` |
| Chrome executable | `CHROME_PATH` | `/usr/bin/google-chrome` |
| CSV output path | `DOORDASH_OUTPUT_CSV` | `doordash_modifier_rows.csv` |
| SQLite output path | `DOORDASH_OUTPUT_DB` | `doordash_modifier_rows.sqlite3` |

---

## Publishing Notes

Do not commit `doordash_profile/`, generated output files, saved HTML, or `venv/`. The browser profile can contain cookies and account data.

This scraper interacts with a third-party site. Use it only where you have permission and make sure your use complies with the site's terms and applicable law.
