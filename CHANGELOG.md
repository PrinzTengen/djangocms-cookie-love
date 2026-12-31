# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Works in plain Django projects: django CMS is now optional
- Support for Django 5.1 – 6.1, django CMS 4.1 – 5.1 and Python 3.13 / 3.14, tested in CI via tox
- Rejecting or revoking consent deletes the configured cookies (names may contain `*`)
- Accepted groups and cookies are stored on each consent record, so later changes do not affect the audit trail
- Default cookie groups for a new configuration
- `Idempotency-Key` header to repeat an API request without storing the consent twice
- `cookie_love_add_page_fields` command for adding django CMS to an existing project

### Changed

- django CMS is no longer installed automatically; use `pip install "djangocms-cookie-love[cms]"`
- Removed the `django-treebeard<5.1` pin
- `CookieLove.revokeConsent()` reloads the page
- Without `COOKIE_LOVE_IP_SALT`, IP addresses are hashed with a salt derived from `SECRET_KEY` instead of a
  public default. Hashes stored with the old default remain as they are
- If the configuration changed since the last consent, the next consent creates a new version (`1.0-auto1`)
- API rejects unknown cookies in `accepted_cookies` instead of ignoring them

### Fixed

- Consent could not be saved (403) on pages from a cache such as the django CMS page cache
- Consent status and middleware no longer lose accepted groups that were deleted later
- Overlapping requests could restore an older decision
- Migration `0005` could not be applied with django CMS 4.1
- `setup_example` crashed because consent version `1.0` already existed
- Test suite failed since versions are created automatically
- Deleting a CMS page deleted the cookie configuration that linked to it
- Banner did not link to privacy policy and imprint when a CMS page was selected
- Every consent was saved twice when the script was included twice
- Snapshot of version `1.0` did not contain the cookie groups
- German translations were not compiled and incomplete
- Bootstrap, Tailwind and custom banner templates referenced missing files
- API returned 500 for malformed input
- CSV export could contain spreadsheet formulas

## [0.1.1] - 2026-04-25

### Added

- `setup_example` management command for cross-platform example project setup (replaces bash-only `setup.sh`)
- Automatic `ConsentVersion 1.0` creation when a new `CookieConsentConfig` is saved

### Fixed

- Bootstrap 5.3.3 SRI integrity hash corrected in example base template

### Changed

- Expanded Theming section in README with full CSS custom properties reference, dark mode and corporate style examples, and template override instructions
- Admin Interface section in README now documents automatic version creation and when to create new versions manually

## [0.1.0] - 2026-04-25

### Added

- Initial project scaffolding
- Cookie consent data models (CookieConsentConfig, CookieGroup, ConsentVersion, UserConsent)
- Django CMS plugin and template tag
- Bootstrap 5 cookie banner with settings modal
- GDPR-compliant consent management with versioning
- Admin interface for configuration
- REST API for consent CRUD
- Middleware and context processor
- German and English translations
- Full test suite
