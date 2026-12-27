# Folio Troubleshooting

Short answers to the problems most often seen on a new install.

## Tesseract is not found

- Folio looks for Tesseract in this order: the `tesseract_path` setting,
  `FOLIO_TESSERACT_CMD`, `tesseract` on PATH, then the two standard
  Windows install folders.
- Set `tesseract_path` in Settings, or set `FOLIO_TESSERACT_CMD` to the full
  path of `tesseract.exe`.
- Install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki with
  the English language data.

## The app will not start on Windows

- Run `python -m app.main selftest` from the build virtual environment. Every
  required line must print `PASS`.
- Check that the data folder exists and is writable. The default is
  `%LOCALAPPDATA%\Folio\Folio`.
- Set `FOLIO_DATA_DIR` to point at a different folder if needed.

## Headless or test runs on Linux

- Set `QT_QPA_PLATFORM=offscreen`.
- If Qt cannot find its libraries, set `LD_LIBRARY_PATH` to the folder that
  holds them.
- Tesseract on the build machine lives under `.apt/tess`; the test suite
  configures it automatically via `tests/fixtures/tesseract_env.py`.

## Restore is refused

- The target data folder must be empty.
- A damaged or changed zip is refused on purpose; the folder stays empty.
- Check every hash in the manifest with the backup tool before restoring.

## Gmail connection fails

- Put the Google client JSON in `<data root>\settings\google_client.json`, or
  set `FOLIO_GOOGLE_CLIENT_CONFIG`.
- Add your test account as a test user while the app is in "Testing".
- Tokens live in the OS keyring only; check the keyring if access is revoked.

## OCR reads nothing

- The Review Studio disables "use original" when the original page was never
  read; use "OCR on demand" or change the chosen variant.
- Archive refuses a page whose selected variant has no text.
- Clean the page or raise the scan quality and try again.

## Logs

- Logs are in the data folder under `logs`. They never contain document text,
  email bodies, PINs, secrets or tokens.
