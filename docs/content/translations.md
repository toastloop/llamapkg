# Translations & Localization (`gettext` i18n)

LlamaPkg is built with standard Python [`gettext`](https://docs.python.org/3/library/gettext.html) internationalization and a zero-dependency pure-Python `.po` → `.mo` compiler (`llamapkg.i18n.compile_po_file`). Community translations are warmly welcome—you do **not** need to know Python or install GNU `gettext` tools to contribute!

## Language & Translation Status

> **Current catalog scope:** The starter template ([`locales/llamapkg.pot`](https://github.com/toastloop/llamapkg/blob/main/locales/llamapkg.pot)) currently covers **21 core UI strings** (navigation tabs, primary buttons, and key dialogs). Full UI string extraction across Qt6, GTK4, TUI, and CLI is on the [Roadmap](roadmap.md) so translators can localize the entire app.

### Built-In Target Locales (Selectable in Settings → Language)

| Language | Native Name | Locale Code | Status | Progress | Catalog File |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **English** | English | `en` | Source Language | 100% (Source) | [`locales/llamapkg.pot`](https://github.com/toastloop/llamapkg/blob/main/locales/llamapkg.pot) |
| **Spanish** | Español | `es` | Starter Available | 100% (21 / 21) | [`locales/es/LC_MESSAGES/llamapkg.po`](https://github.com/toastloop/llamapkg/blob/main/locales/es/LC_MESSAGES/llamapkg.po) |
| **Portuguese (Brazil)** | Português do Brasil | `pt_BR` | Help Wanted | 0% (0 / 21) | `locales/pt_BR/LC_MESSAGES/llamapkg.po` |
| **French** | Français | `fr` | Help Wanted | 0% (0 / 21) | `locales/fr/LC_MESSAGES/llamapkg.po` |
| **German** | Deutsch | `de` | Help Wanted | 0% (0 / 21) | `locales/de/LC_MESSAGES/llamapkg.po` |
| **Polish** | Polski | `pl` | Help Wanted | 0% (0 / 21) | `locales/pl/LC_MESSAGES/llamapkg.po` |
| **Korean** | 한국어 | `ko` | Help Wanted | 0% (0 / 21) | `locales/ko/LC_MESSAGES/llamapkg.po` |
| **Japanese** | 日本語 | `ja` | Help Wanted | 0% (0 / 21) | `locales/ja/LC_MESSAGES/llamapkg.po` |

### Additional Community Languages (Easy to Add!)

The Sims 4 has a huge global community—contributions for any of these (or any other ISO 639-1 / BCP-47 locale) are welcome too:

| Language | Native Name | Locale Code | Status |
| :--- | :--- | :--- | :--- |
| **Italian** | Italiano | `it` | Community Requested |
| **Dutch** | Nederlands | `nl` | Community Requested |
| **Russian** | Русский | `ru` | Community Requested |
| **Chinese (Simplified)** | 简体中文 | `zh_CN` | Community Requested |
| **Chinese (Traditional)** | 繁體中文 | `zh_TW` | Community Requested |
| **Swedish** | Svenska | `sv` | Community Requested |
| **Turkish** | Türkçe | `tr` | Community Requested |
| **Czech** | Čeština | `cs` | Community Requested |
| **Ukrainian** | Українська | `uk` | Community Requested |
| **Portuguese (Portugal)** | Português | `pt_PT` | Community Requested |

> Want to add a language not yet in the Settings dropdown? Just include its locale code in `SUPPORTED_LOCALES` in [`src/llamapkg/i18n.py`](https://github.com/toastloop/llamapkg/blob/main/src/llamapkg/i18n.py) and `VALID_UI_LANGUAGES` in [`src/llamapkg/config.py`](https://github.com/toastloop/llamapkg/blob/main/src/llamapkg/config.py) (or mention it in your Pull Request and a maintainer will wire it up for you!).

---

## How to Contribute a Translation

### Step 1: Copy the Template

Fork and clone the repository (or use GitHub's web editor), then copy the master template to your language directory:

```bash
mkdir -p locales/<code>/LC_MESSAGES
cp locales/llamapkg.pot locales/<code>/LC_MESSAGES/llamapkg.po
```

For example, for Brazilian Portuguese (`pt_BR`):

```bash
mkdir -p locales/pt_BR/LC_MESSAGES
cp locales/llamapkg.pot locales/pt_BR/LC_MESSAGES/llamapkg.po
```

### Step 2: Translate the `.po` File

You can edit `.po` files with a dedicated visual editor like **[Poedit](https://poedit.net/)**, **Lokalize**, or **GTranslator**, or simply open the file in any UTF-8 text editor.

1. Keep the REUSE SPDX license header at the top (you may add your own name or GitHub handle to `SPDX-FileCopyrightText`!):

   ```po
   # SPDX-FileCopyrightText: 2026 toastloop
   # SPDX-FileCopyrightText: 2026 <your-name-or-handle>
   # SPDX-License-Identifier: MIT
   ```

2. Add `"Language: <code>\n"` to the metadata header.
3. Fill in each `msgstr "..."` below its corresponding `msgid "..."`:

   ```po
   msgid "Play Sims 4"
   msgstr "Jogar The Sims 4"
   ```

### Step 3: Translation Guidelines

- **Keep formatting placeholders intact:** Never translate or rename placeholders such as `{slug}`, `{name}`, `{count}`, or `%s` if present in a string.
- **Keep Sims 4 technical terms natural:** Terms like `Mods`, `Tray`, `CAS`, `CC`, `DBPF`, `.package`, `.ts4script`, and `LastException` are widely recognized across Sims 4 communities—keep them as-is or add a local clarification (e.g., `Bandeja (Tray)`).
- **Keep button labels concise:** Short, natural phrasing helps prevent buttons and tabs from wrapping or overflowing on smaller screens like the Steam Deck (`1280×800`).
- **UTF-8 encoding only:** Always save `.po` files as UTF-8 without BOM.

### Step 4: Test Locally

LlamaPkg automatically compiles your `.po` file into a `.mo` binary on demand using its built-in pure-Python compiler—no `msgfmt` installation required!

```bash
# Quick test with the environment override
LLAMAPKG_LANG=pt_BR PYTHONPATH=src python3 -m llamapkg gui

# Or verify catalog loading in Python
PYTHONPATH=src python3 -c '
from llamapkg.i18n import set_locale, _
print("Active locale:", set_locale("pt_BR"))
print("Translated:", _("Play Sims 4"))
'
```

You can also switch languages persistently inside LlamaPkg via **Settings → Language (i18n)** or:

```bash
llamapkg config set ui.language pt_BR
```

### Step 5: Open a Pull Request

1. Commit only your `.po` file (compiled `.mo` files are git-ignored automatically).
2. Update the status row for your language in [`docs/content/translations.md`](https://github.com/toastloop/llamapkg/blob/main/docs/content/translations.md).
3. Open a Pull Request on [GitHub](https://github.com/toastloop/llamapkg/pulls)! CI automatically checks REUSE licensing compliance, Python lint, and unit tests.

> **Don't use Git?** You can also paste your translated `.po` file into a [GitHub Issue](https://github.com/toastloop/llamapkg/issues/new/choose) or [Discussion](https://github.com/toastloop/llamapkg/discussions) and we will gladly commit it with full contributor credit!
