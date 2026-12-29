# Translating LlamaPkg (`gettext` i18n)

LlamaPkg uses standard Python [`gettext`](https://docs.python.org/3/library/gettext.html) catalogs (`.pot` / `.po` / `.mo`) with **zero external runtime dependencies** — LlamaPkg includes a built-in pure-Python `.po` → `.mo` compiler (`llamapkg.i18n.compile_po_file`).

## Supported Locale Codes

| Code | Language |
| :--- | :--- |
| `en` | English (default) |
| `es` | Español (Spanish) |
| `pt_BR` | Português do Brasil (Brazilian Portuguese) |
| `fr` | Français (French) |
| `de` | Deutsch (German) |
| `pl` | Polski (Polish) |
| `ko` | 한국어 (Korean) |
| `ja` | 日本語 (Japanese) |

## Contributing a New Translation

1. Copy [`locales/llamapkg.pot`](llamapkg.pot) to `locales/<code >/LC_MESSAGES/llamapkg.po` (for example, `locales/pt_BR/LC_MESSAGES/llamapkg.po`).
2. Fill in `"Language: <code>\n"` in the header and translate each `msgstr "..."` line (with tools like Poedit, Weblate, or any UTF-8 text editor).
3. Test your translation locally:
   ```bash
   LLAMAPKG_LANG=es llamapkg gui
   ```
   Or set it persistently in **Settings → Language** or via:
   ```bash
   llamapkg config set ui.language es
   ```
4. Open a pull request with your updated `.po` file (compiled `.mo` files do not need to be committed — LlamaPkg compiles them automatically on demand or during packaging).
