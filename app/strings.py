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
    # Scan or Add Papers
    "scan_heading": "Scan or Add Papers",
    "scan_hint": "Drag files here, or choose Add Files. Folio can read PDF, JPG, PNG and TIFF files.",
    "scan_add_files": "Add Files",
    "scan_import_folder": "Import Scan Folder",
    "scan_cancel_job": "Cancel Job",
    "scan_back": "Back to Home",
    "scan_folder_label": "Scan folder: {path}",
    "scan_watching": "Folio is watching this folder for new files.",
    "scan_not_watching": "Watching is off. Use Add Files to add papers.",
    "scan_importing": "Adding papers. Please wait.",
    "scan_jobs_heading": "Jobs",
    "scan_jobs_empty": "No papers have been added yet.",
    "scan_file_dialog_title": "Choose papers to add",
    "scan_folder_dialog_title": "Choose a scan folder",
    "scan_file_filter": "Papers (*.pdf *.jpg *.jpeg *.png *.tif *.tiff)",
    "job_status_pending": "Waiting",
    "job_status_running": "Working",
    "job_status_done": "Finished",
    "job_status_failed": "Failed",
    "job_status_cancelled": "Cancelled",
    "duplicate_message": "This file is already in Folio. The first copy is document {document_id}.",
    "scan_see_pages": "See Pages",
    "read_done_message": "Cleaned and read. Choose See Pages to check the text.",
    # Sign in
    "signin_window_title": "Sign in to Folio",
    "signin_heading": "Sign in to Folio",
    "signin_hint": "Type your name and PIN, then choose Sign In.",
    "signin_name": "Your name",
    "signin_pin": "Your PIN",
    "signin_button": "Sign In",
    # Pages and text (Phase 2)
    "reading_heading": "Pages and text",
    "reading_page_label": "Page {page} of {total}",
    "reading_original_heading": "Original page",
    "reading_cleaned_heading": "Cleaned page",
    "reading_text_original": "Text from the original",
    "reading_text_cleaned": "Text from the cleaned page",
    "reading_confidence": "Confidence: {confidence}",
    "reading_no_text": "Folio found no text on this page.",
    "reading_selected": "Folio chose this text.",
    "reading_low_confidence": "The page is hard to read. Please check it before approving.",
    "reading_previous": "Previous Page",
    "reading_next": "Next Page",
    "reading_back": "Back to Scan",
    "reading_no_pages": "There are no pages to show for this document.",
    "reading_image_missing": "The page image is not there. Add the file again to read it.",
    # Phase 1 errors
    "error_file_missing": "Folio cannot find this file. Check that it is still in the folder and try again.",
    "error_folder_missing": "Folio cannot find this folder. Choose another folder and try again.",
    "error_unsupported_file": "Folio cannot open this kind of file. Use a PDF, JPG, PNG or TIFF file.",
    "error_pdf_unreadable": "We could not read this PDF. It may be damaged or protected with a password. Try scanning it again.",
    "error_image_unreadable": "We could not read this image. It may be damaged. Scan it again or use another file.",
    "error_copy_failed": "Folio could not copy this file into its store. Check the free disk space and try again.",
    "error_copy_mismatch": "The saved copy does not match the original file. Please add the file again.",
    "error_source_missing": "The file for this job is no longer there. Add it again from its folder.",
    "error_setup_not_done": "Setup is not finished yet. Please complete setup first.",
    # Phase 2 errors
    "error_ocr_unavailable": "Folio could not read the text because the reading tool (Tesseract) is not installed. Install Tesseract and try again.",
    "error_ocr_failed": "Folio could not read the text on this page. Try adding the file again.",
    "error_render_failed": "Folio could not prepare the page images. Try adding the file again.",
    "error_enhance_failed": "Folio could not clean this page. Try adding the file again.",
    "error_searchable_pdf_failed": "Folio could not build the searchable PDF. Try adding the file again.",
}


def t(key: str, **kwargs: object) -> str:
    """Return the user-facing text for key, with optional placeholders."""
    text = TEXT.get(key, key)
    if kwargs:
        return text.format(**kwargs)
    return text
