"""All user-facing text lives here.

Wording can be made simpler later and translated. Plain words only:
Save, Folder, Reading the text.

This module is plain data with no UI imports, so services and security code
can use the same words as the screens. ``app/ui/strings.py`` re-exports it.
"""

from __future__ import annotations

TEXT: dict[str, str] = {
    "app_title": "Folio",
    # Home screen
    "home_heading": "What would you like to do?",
    "home_scan": "Scan or Add Papers",
    "home_find": "Find a Document",
    "home_letters": "Letters and Forms",
    "home_ask": "Ask for Help",
    "home_recent_heading": "Recent activity",
    "home_recent_empty": "Nothing has happened yet.",
    # Placeholder screens
    "placeholder_back": "Back to Home",
    "placeholder_scan_title": "Scan or Add Papers",
    "placeholder_find_title": "Find a Document",
    "placeholder_letters_title": "Letters and Forms",
    "placeholder_ask_title": "Ask for Help",
    "placeholder_body": "This part is not ready yet. It comes in a later phase.",
    # First-run setup
    "setup_window_title": "Welcome to Folio",
    "setup_step_1": "Step 1 of 2",
    "setup_step_2": "Step 2 of 2",
    "setup_welcome": "Welcome to Folio",
    "setup_intro": "We will set up Folio in two short steps.",
    "setup_language": "Language: English",
    "setup_text_size": "Text size",
    "setup_text_size_preview": "This is how big the text will be.",
    "setup_supervisor_name": "Your name",
    "setup_supervisor_pin": "Choose a supervisor PIN",
    "setup_supervisor_pin_hint": "Use 4 to 8 digits. You will need it to approve documents.",
    "setup_confirm_pin": "Type the PIN again",
    "setup_archive_folder": "Archive folder",
    "setup_archive_folder_hint": "Approved documents are saved here.",
    "setup_incoming_folder": "Scan folder",
    "setup_incoming_folder_hint": "Put scanned files in this folder and Folio picks them up.",
    "setup_browse": "Choose Folder",
    "setup_next": "Next",
    "setup_back": "Back",
    "setup_finish": "Finish Setup",
    # Settings / users
    "settings_title": "Settings",
    "error_title": "Something needs your attention",
    "ok": "OK",
    # Errors and messages
    "error_name_required": "Please type a name.",
    "error_pin_format": "The PIN must be 4 to 8 digits.",
    "error_pin_mismatch": "The two PINs do not match. Please type them again.",
    "error_pin_incorrect": "That PIN is not correct. Please try again.",
    "error_pin_incorrect_left": "That PIN is not correct. You have {left} {tries} left.",
    "error_try_one": "try",
    "error_try_many": "tries",
    "error_account_locked": "Too many wrong PINs. This account is locked for {minutes} minutes.",
    "error_supervisor_required": "You need a supervisor to do this.",
    "error_user_exists": "A user already exists. Only a supervisor can add more users.",
    "error_user_name_taken": "There is already a user with this name. Please choose another name.",
    "error_user_not_found": "Folio could not find that user.",
    "error_not_found": "Folio could not find that record.",
    "error_job_failed": "This job could not finish. Please try again.",
    "error_job_already_finished": "This job has already finished. It cannot be cancelled.",
    "error_folder_unusable": "Folio cannot use this folder. Please choose another folder.",
    "error_setup_done": "Setup is already complete. Please sign in.",
    "error_role_invalid": "Please choose either Operator or Supervisor.",
    "setup_first_supervisor_hint": "This is the first supervisor account for this computer.",
}


def t(key: str, **kwargs: object) -> str:
    """Return the user-facing text for key, with optional placeholders."""
    text = TEXT.get(key, key)
    if kwargs:
        return text.format(**kwargs)
    return text
