"""Letters engine: template store and filler (Phase 5).

Engines hold file and format work only. They never import UI code and never
show messages; the LetterService in ``app/services/letter_service.py`` checks
permissions, writes audit rows and returns plain data.
"""
